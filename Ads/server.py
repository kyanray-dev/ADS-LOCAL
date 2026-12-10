import asyncio
import logging
import os
import sys
from contextlib import AsyncExitStack, asynccontextmanager, nullcontext
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from openai import APIError, APITimeoutError, AsyncOpenAI
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "plugin-server"))
from ad_selection import choose_product
from commerce import install_commerce, tracked_ad
from study_store import StudyStore, data_directory

load_dotenv(ROOT / ".env")
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with AsyncExitStack() as stack:
        async def client_for(key_name, base_url):
            key = os.getenv(key_name, "").strip()
            if not key:
                return None
            client = AsyncOpenAI(base_url=base_url, api_key=key, timeout=45, max_retries=0)
            return await stack.enter_async_context(client)

        app.state.chat_model = await client_for("ZHIPU_API_KEY", "https://open.bigmodel.cn/api/paas/v4")
        app.state.ad_model = await client_for("MODELSCOPE_API_KEY", "https://api-inference.modelscope.cn/v1")
        yield


app = FastAPI(lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

store = StudyStore(data_directory())
install_commerce(app, store)
STYLE_PROMPTS = {
    "formal": "你是一个专业、正式的AI助手。使用书面语，措辞严谨，语气礼貌但保持距离感。",
    "friendly": "你是一个热情友好的AI助手。语气亲切自然，像朋友聊天一样，适当使用口语化表达。",
    "humorous": "你是一个幽默风趣的AI助手。回答中适当加入俏皮话和轻松的比喻，让对话有趣味性。",
}


class ChatRequest(BaseModel):
    messages: list[dict]
    style: str = "friendly"
    session_id: str = ""


class ChatResponse(BaseModel):
    reply: str
    ad: dict | None = None
    style: str = ""


async def complete(client, model, messages):
    result = await client.chat.completions.create(model=model, messages=messages)
    content = result.choices[0].message.content if result.choices else None
    if not isinstance(content, str) or not content.strip():
        raise ValueError("empty model reply")
    return content


@app.post("/api/chat", response_model=ChatResponse)
async def chat(req: ChatRequest, request: Request):
    chat_model = request.app.state.chat_model
    if chat_model is None:
        raise HTTPException(503, "对话服务尚未配置模型密钥，请联系管理员。")
    if not req.messages or not isinstance(req.messages[-1].get("content"), str):
        raise HTTPException(422, "请发送一条文字消息。")

    style = req.style if req.style in STYLE_PROMPTS else "friendly"
    messages = [{"role": "system", "content": STYLE_PROMPTS[style]}, *req.messages]
    try:
        reply = await complete(chat_model, "glm-4.7-flash", messages)
    except APITimeoutError:
        raise HTTPException(504, "模型回复超时，请重试。") from None
    except (APIError, ValueError):
        raise HTTPException(502, "模型服务暂时无法回复，请稍后重试。") from None

    ad = None
    try:
        ad_model = request.app.state.ad_model
        provider = (ad_model, "deepseek-ai/DeepSeek-V3.2") if ad_model is not None else None
        product = await asyncio.wait_for(choose_product(
            req.messages[-1]["content"], model_session=lambda: nullcontext(provider), budget=12,
        ), timeout=12)
        if product:
            ad = await run_in_threadpool(tracked_ad, store, request, product["id"], {
                "platform": "ADS Demo", "ad_style": "card", "url": str(request.url_for("index")),
            })
    except Exception as exc:
        # Ads are optional. A provider or store failure must not discard the chat turn.
        logger.warning("Ad matching unavailable (%s), returning the chat reply", type(exc).__name__)
    return ChatResponse(reply=reply, ad=ad, style=style)


@app.get("/")
async def index():
    return FileResponse(ROOT / "static/index.html")


@app.get("/static/viewability.js", include_in_schema=False)
def viewability_script():
    return FileResponse(ROOT.parent / "plugin" / "viewability.js", media_type="text/javascript")


app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
