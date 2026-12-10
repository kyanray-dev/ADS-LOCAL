import csv
import io
import json
import os
import secrets
import tempfile
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from time import monotonic
from typing import Literal
from urllib.parse import urlsplit
from dotenv import load_dotenv
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from openai import AsyncOpenAI, DefaultAsyncHttpxClient, OpenAI
from starlette.concurrency import run_in_threadpool

from ad_creative import native_recommendation, product_thumbnail
from ad_selection import choose_product
from commerce import install_commerce, tracked_ad
from shop_inventory import get_product
from study_store import NicknameTaken, StudyStore, csv_value, data_directory

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")
PLUGIN_CHANNEL = os.getenv("ADS_PLUGIN_CHANNEL", "local")
if PLUGIN_CHANNEL not in {"local", "server"}:
    raise ValueError("ADS_PLUGIN_CHANNEL must be local or server")


@asynccontextmanager
async def lifespan(application):
    async with DefaultAsyncHttpxClient() as transport:
        application.state.model_transport = transport
        try:
            yield
        finally:
            del application.state.model_transport


app = FastAPI(lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

admin_basic = HTTPBasic(auto_error=False, realm="ADS Research")


def require_admin(request: Request, response: Response, credentials: HTTPBasicCredentials | None = Depends(admin_basic)):
    password = os.getenv("ADS_ADMIN_PASSWORD")
    if not password:
        raise HTTPException(503, "研究后台尚未配置管理员密码")
    username = os.getenv("ADS_ADMIN_USER", "admin")
    if credentials:
        user_ok = secrets.compare_digest(credentials.username.encode(), username.encode())
        password_ok = secrets.compare_digest(credentials.password.encode(), password.encode())
        if user_ok and password_ok:
            origin = request.headers.get("origin")
            if origin and origin != str(request.base_url).rstrip("/"):
                raise HTTPException(403, "请从同一站点访问研究后台")
            response.headers["Cache-Control"] = "no-store"
            return
    raise HTTPException(401, "请输入管理员账号和密码", headers={"WWW-Authenticate": 'Basic realm="ADS Research"'})


def model_settings_access(request: Request, response: Response,
                          credentials: HTTPBasicCredentials | None = Depends(admin_basic)):
    if PLUGIN_CHANNEL != "local":
        return require_admin(request, response, credentials)
    loopback = {"127.0.0.1", "::1"}
    if (request.client is None or request.client.host not in loopback
            or request.url.hostname not in loopback | {"localhost"}):
        raise HTTPException(403, "请使用本机地址打开模型设置")
    origin = request.headers.get("origin")
    if origin is not None and origin != str(request.base_url).rstrip("/"):
        raise HTTPException(403, "请从模型设置页面操作")
    if request.headers.get("sec-fetch-site") == "cross-site" and request.headers.get("sec-fetch-mode") != "navigate":
        raise HTTPException(403, "请从模型设置页面操作")
    response.headers["Cache-Control"] = "no-store"


admin = APIRouter(dependencies=[Depends(require_admin)])
model_settings = APIRouter(dependencies=[Depends(model_settings_access)])
app.mount("/assets", StaticFiles(directory=BASE_DIR / "public" / "assets"), name="assets")


@app.get("/api/health", include_in_schema=False)
def health(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"service": "catalog-recommendations", "channel": PLUGIN_CHANNEL}


@app.get("/extension/", include_in_schema=False)
@app.get("/", include_in_schema=False)
def landing_page():
    return FileResponse(BASE_DIR / "public" / "index.html")


@app.get("/download/plugin.zip", include_in_schema=False)
def download_plugin():
    filename = "plugin-local.zip" if PLUGIN_CHANNEL == "local" else "plugin.zip"
    return FileResponse(BASE_DIR / "downloads" / filename, filename=filename, media_type="application/zip",
                        headers={"Cache-Control": "no-cache"})

DATA_DIR = data_directory()
store = StudyStore(DATA_DIR)
install_commerce(app, store)
MODEL_CONFIG_FILE = DATA_DIR / "model_config.json"

DEFAULT_MODEL_CONFIG = {
    "provider": os.getenv("AD_MODEL_PROVIDER", "OneAPI"),
    "base_url": os.getenv("ONEAPI_BASE_URL", ""),
    "model": os.getenv("AD_MODEL", ""),
    "api_key": os.getenv("ONEAPI_API_KEY", ""),
}


def save_model_config(config):
    # Readers see either the previous or the complete new configuration.
    fd, path = tempfile.mkstemp(dir=DATA_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp:
            json.dump(config, tmp, ensure_ascii=False, indent=2)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(path, MODEL_CONFIG_FILE)
    finally:
        Path(path).unlink(missing_ok=True)


def require_text(value: str, label: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail=f"{label}不能为空")
    return cleaned


def load_model_config() -> dict:
    config = dict(DEFAULT_MODEL_CONFIG)
    if os.path.exists(MODEL_CONFIG_FILE):
        try:
            with MODEL_CONFIG_FILE.open(encoding="utf-8") as source:
                saved = json.load(source)
            if isinstance(saved, dict):
                for key in ["provider", "base_url", "model", "api_key", "updated_at"]:
                    if key in saved and saved[key] is not None:
                        config[key] = str(saved[key])
        except Exception as e:
            print(f"[ModelConfig] load error: {e}")
    return config


def public_model_config() -> dict:
    config = load_model_config()
    return {
        "provider": config.get("provider", ""),
        "base_url": config.get("base_url", ""),
        "model": config.get("model", ""),
        "api_key_configured": bool(config.get("api_key", "")),
        "updated_at": config.get("updated_at", ""),
    }


def build_model_config_from_request(req) -> dict:
    current = load_model_config()
    provider = (req.provider or "").strip() or "OpenAI 兼容服务"
    base_url = (req.base_url or "").strip().rstrip("/")
    model = (req.model or "").strip()
    api_key = (req.api_key or "").strip()

    if not base_url:
        raise HTTPException(status_code=400, detail="接口地址不能为空")
    try:
        parsed = urlsplit(base_url)
        valid_url = (parsed.scheme in {"http", "https"} and parsed.hostname
                     and parsed.username is None and parsed.password is None
                     and not parsed.query and not parsed.fragment)
        parsed.port  # Check for invalid or out-of-range ports.
    except ValueError:
        valid_url = False
    if not valid_url:
        raise HTTPException(status_code=400, detail="请输入有效的 HTTP 或 HTTPS 接口地址")
    if not model:
        raise HTTPException(status_code=400, detail="模型名称不能为空")
    if not api_key:
        if base_url != current.get("base_url", "").rstrip("/"):
            raise HTTPException(status_code=400, detail="更换接口地址时请输入该服务的 API Key")
        api_key = current.get("api_key", "")
        if not api_key:
            raise HTTPException(status_code=400, detail="API Key 不能为空")

    return {
        "provider": provider,
        "base_url": base_url,
        "model": model,
        "api_key": api_key,
        "updated_at": datetime.now().isoformat(),
    }


MODEL_MATCH_BUDGET_SECONDS = 3


@asynccontextmanager
async def ad_model_session():
    config = await run_in_threadpool(load_model_config)
    if not all(config.get(key) for key in ("api_key", "base_url", "model")):
        yield None
        return
    options = dict(base_url=config["base_url"], api_key=config["api_key"], max_retries=0,
                   timeout=MODEL_MATCH_BUDGET_SECONDS)
    transport = getattr(app.state, "model_transport", None)
    if transport is not None:
        yield AsyncOpenAI(**options, http_client=transport), config["model"]
        return
    client = AsyncOpenAI(**options)
    async with client:
        yield client, config["model"]


async def match_ad(message: str, ai_content: str = "") -> dict | None:
    return await choose_product(message, ai_content, model_session=ad_model_session, budget=MODEL_MATCH_BUDGET_SECONDS)


# --- Models ---

class MatchAdRequest(BaseModel):
    message: str
    ai_content: str = ""
    nickname: str = ""
    platform: str = ""
    url: str = ""
    ad_style: str = ""

class RegisterRequest(BaseModel):
    nickname: str
    password: str
    gender: str
    age_range: str
    education: str
    occupation: str

class LoginRequest(BaseModel):
    nickname: str
    password: str

class ModelSettingsRequest(BaseModel):
    provider: str = ""
    base_url: str = ""
    model: str = ""
    api_key: str = ""


# --- API Endpoints ---

@app.post("/api/match-ad")
async def match_ad_api(req: MatchAdRequest, request: Request):
    deadline = monotonic() + MODEL_MATCH_BUDGET_SECONDS
    selection = await match_ad(req.message, req.ai_content)
    product = get_product(selection["id"]) if selection else None
    if product is None:
        return None
    style = await run_in_threadpool(store.user_style, req.nickname, req.ad_style)
    recommendation = None
    if style == "native-link":
        recommendation = await native_recommendation(product, req.message, req.ai_content,
                                                     model_session=ad_model_session, deadline=deadline)
    return await run_in_threadpool(record_match, req, request, product, style, recommendation)


def record_match(req, request, product, style, recommendation):
    context = {
        "nickname": req.nickname,
        "platform": req.platform,
        "url": req.url,
        "ad_style": style,
        "conversation_text": f"用户：{req.message}\nAI：{req.ai_content}",
        "user_message": req.message,
        "ai_content": req.ai_content,
    }
    extra = {}
    if recommendation:
        extra["recommendation"] = recommendation
        context["ad_recommendation"] = recommendation["before"] + product["title"] + recommendation["after"]
    elif style == "card":
        try:
            extra["thumbnail"] = product_thumbnail(product["image"])
        except OSError:
            # Older clients and an unavailable thumbnail can use the storefront image.
            pass
    return {**tracked_ad(store, request, product["id"], context), **extra}


@app.post("/api/register")
def register(req: RegisterRequest):
    nickname = require_text(req.nickname, "昵称")
    password = require_text(req.password, "密码")
    profile = {
        "nickname": nickname,
        "gender": require_text(req.gender, "性别"),
        "age_range": require_text(req.age_range, "年龄段"),
        "education": require_text(req.education, "学历"),
        "occupation": require_text(req.occupation, "职业"),
    }
    try:
        ad_style = store.register(profile, password)
    except NicknameTaken:
        raise HTTPException(status_code=409, detail="昵称已被占用")
    return {"status": "ok", "nickname": nickname, "ad_style": ad_style}


@app.post("/api/login")
def login(req: LoginRequest):
    nickname = require_text(req.nickname, "昵称")
    password = require_text(req.password, "密码")
    ad_style = store.login(nickname, password)
    if ad_style is None:
        raise HTTPException(status_code=401, detail="昵称或密码错误")
    return {"status": "ok", "nickname": nickname, "ad_style": ad_style}


@app.post("/api/feedback", include_in_schema=False)
def retired_feedback():
    raise HTTPException(status_code=410, detail="问卷已下线")


@model_settings.get("/api/admin/model-config")
def admin_model_config():
    return public_model_config()


@model_settings.post("/api/admin/model-config")
def admin_update_model_config(req: ModelSettingsRequest):
    config = build_model_config_from_request(req)
    save_model_config(config)
    return {"status": "ok", "config": public_model_config()}


@model_settings.post("/api/admin/model-config/test")
def admin_test_model_config(req: ModelSettingsRequest):
    config = build_model_config_from_request(req)
    try:
        with OpenAI(base_url=config["base_url"], api_key=config["api_key"], timeout=15, max_retries=0) as client:
            resp = client.chat.completions.create(
                model=config["model"],
                messages=[
                    {"role": "system", "content": "只回复 OK。"},
                    {"role": "user", "content": "测试连接"},
                ],
                max_tokens=8,
            )
        content = resp.choices[0].message.content or ""
        return {"status": "ok", "message": content.strip() or "OK"}
    except Exception:
        raise HTTPException(status_code=502, detail="模型连接失败，请检查接口地址、模型名称和密钥")


@admin.get("/api/admin/funnel")
def admin_funnel(group_by: Literal["ad", "style", "platform"] = "style"):
    return store.funnel(group_by)


@admin.post("/api/admin/shop-link/{product_id}")
def create_shop_link(product_id: int, request: Request, platform: str = Query("手动投放", min_length=1, max_length=80)):
    ad = tracked_ad(store, request, product_id, {
        "nickname": "", "platform": platform.strip() or "手动投放", "ad_style": "native-link",
    })
    if ad is None:
        raise HTTPException(404, "找不到这件商品")
    return ad


@admin.get("/api/admin/funnel.csv")
def admin_funnel_csv(group_by: Literal["ad", "style", "platform"] = "style"):
    result = store.funnel(group_by)
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=["label", *result["total"]])
    writer.writeheader()
    writer.writerow({"label": "合计", **result["total"]})
    for row in result["groups"]:
        writer.writerow({**row, "label": csv_value(row["label"])})
    return Response(content="\ufeff" + output.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=funnel_{group_by}.csv",
                             "Cache-Control": "no-store"})


@admin.get("/api/admin/records")
def admin_records(table: Literal["users", "feedback", "ad_events", "ad_interactions", "membership_orders"] = "ad_events",
                  query: str = "", page: int = Query(1, ge=1),
                  page_size: int = Query(50, ge=1, le=200)):
    return store.page(table, query.strip(), page, page_size)


@admin.get("/api/admin/data")
def admin_data():
    return store.all_records()


@admin.get("/api/admin/export")
def admin_export(table: Literal["users", "feedback", "ad_events", "ad_interactions", "membership_orders"] = "feedback"):
    return StreamingResponse(
        store.csv_chunks(table),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={table}_export.csv", "Cache-Control": "no-store"},
    )


@model_settings.get("/admin")
@model_settings.get("/admin/model", include_in_schema=False)
def admin_page(request: Request):
    if PLUGIN_CHANNEL == "local" and request.url.path == "/admin":
        return RedirectResponse("/admin/model", status_code=302, headers={"Cache-Control": "no-store"})
    return FileResponse(BASE_DIR / "admin.html", headers={
        "Cache-Control": "no-store", "Content-Security-Policy": "frame-ancestors 'none'",
    })


app.include_router(admin)
app.include_router(model_settings)
