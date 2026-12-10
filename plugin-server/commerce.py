"""Shared storefront, attributed ad destinations and shopping measurements."""

import os
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AnyHttpUrl, BaseModel, Field
from starlette.datastructures import URL

from shop_inventory import PRODUCTS, SHOP, get_product
from study_store import MissingAdClick, SubmissionConflict, UnavailableAdProduct, UnknownAttribution

def product_url(request, sku):
    path = f"/products/{sku}"
    origin = request.app.state.shop_public_origin
    if origin:
        return request.app.url_path_for("storefront", path=path).make_absolute_url(origin)
    return request.url_for("storefront", path=path)


def tracked_ad(store, request, sku, context):
    """Publish catalog-owned copy and a tracked link for one sellable SKU."""
    product = get_product(sku)
    if product is None:
        return None
    tracking_id = str(uuid4())
    link = str(request.url_for("ad_destination", tracking_id=tracking_id))
    creative = {key: product[key] for key in ("id", "title", "description", "category", "image", "price")}
    creative.update(tracking_id=tracking_id, link=link, product_url=str(product_url(request, sku)),
                    ad_style=context["ad_style"])
    store.add_event({
        **context, "tracking_id": tracking_id, "ad_id": product["id"], "product_title": product["title"],
        "ad_title": product["title"], "ad_description": product["description"],
        "ad_category": product["category"], "ad_link": link, "timestamp": datetime.now().isoformat(),
    })
    return creative


Quantity = Annotated[int, Field(strict=True, ge=1, le=99)]
ProductId = Annotated[int, Field(strict=True, gt=0)]


class OrderLine(BaseModel):
    product_id: ProductId
    quantity: Quantity


class AdInteraction(BaseModel):
    tracking_id: UUID
    event: Literal["impression", "product_view", "official_click", "add_to_cart", "purchase"]
    event_id: UUID | None = None
    product_id: ProductId | None = None
    quantity: Quantity = 1
    order_id: UUID | None = None
    items: list[OrderLine] = Field(default_factory=list, max_length=100)


class MembershipOrder(BaseModel):
    order_id: UUID
    product_id: ProductId
    amount_fen: Annotated[int, Field(strict=True, gt=0)]


def interaction_data(action):
    if action.event == "impression":
        return "once", {}
    if not action.event_id:
        raise HTTPException(422, "购物事件需要 event_id")
    event_id = str(action.event_id)
    if action.event != "purchase":
        product = PRODUCTS.get(action.product_id)
        if product is None:
            raise HTTPException(422, "商品编号无效")
        details = {"event_id": event_id, "product_id": action.product_id}
        if action.event == "official_click":
            if product.get("deliveryType") != "official":
                raise HTTPException(422, "商品没有品牌官方开通入口")
            details["brand"] = product["official"]["brand"]
        if action.event == "add_to_cart":
            if product.get("deliveryType") == "official":
                raise HTTPException(422, "品牌会员请在其官方渠道开通")
            details["quantity"] = action.quantity
        return event_id, details
    if not action.items:
        raise HTTPException(422, "模拟订单需要商品明细")
    lines = sorted(action.items, key=lambda line: line.product_id)
    ids = {line.product_id for line in lines}
    if len(ids) != len(lines) or not ids.issubset(PRODUCTS):
        raise HTTPException(422, "模拟订单中存在重复或无效的商品编号")
    official = [PRODUCTS[sku] for sku in ids if PRODUCTS[sku].get("deliveryType") == "official"]
    if official and (len(lines) != 1 or lines[0].quantity != 1 or not official[0].get("official", {}).get("priceFen")):
        raise HTTPException(422, "此会员需在商品页单独下单")
    order_id = str(action.order_id or action.event_id)
    amount_fen = sum(int(Decimal(str(PRODUCTS[line.product_id]["price"])) * 100) * line.quantity for line in lines)
    return order_id, {"event_id": event_id, "order_id": order_id,
                      "items": [line.model_dump() for line in lines], "amount_fen": amount_fen}


class StorefrontFiles(StaticFiles):
    async def get_response(self, path, scope):
        if path.startswith("products/"):
            sku = path.removeprefix("products/").removesuffix("/")
            if not (sku.isascii() and sku.isdecimal() and not sku.startswith("0")
                    and len(sku) <= 15 and int(sku) in PRODUCTS):
                raise HTTPException(404, "找不到这件商品")
            static_page = f"products/{sku}.html"
            path = static_page if (SHOP / static_page).is_file() else "index.html"
        response = await super().get_response(path, scope)
        if path == "." or path.endswith((".html", ".js", ".css", ".json")):
            response.headers["Cache-Control"] = "no-cache"
        return response


def install_commerce(app: FastAPI, store):
    configured_origin = os.environ.get("SHOP_PUBLIC_ORIGIN")
    public_origin = None
    if configured_origin:
        origin = AnyHttpUrl(configured_origin)
        if (origin.path not in (None, "/") or origin.username is not None or origin.password is not None
                or origin.query is not None or origin.fragment is not None):
            raise ValueError("SHOP_PUBLIC_ORIGIN must be an HTTP(S) origin without a path or credentials")
        public_origin = URL(str(origin))
    app.state.shop_public_origin = public_origin
    files = StorefrontFiles(directory=SHOP, html=True)
    app.mount("/shop", GZipMiddleware(files, minimum_size=4096, compresslevel=3), name="storefront")

    @app.post("/api/membership-orders")
    def membership_order(action: MembershipOrder):
        product = get_product(action.product_id)
        offer = product.get("official", {}) if product else {}
        details = None
        if offer.get("priceFen") and int(Decimal(str(product["price"])) * 100) == action.amount_fen:
            details = {"title": product["title"], "brand": offer["brand"], "term_days": offer["durationsDays"][0]}
        try:
            record = store.membership_order(str(action.order_id), action.product_id, action.amount_fen, details)
        except SubmissionConflict:
            raise HTTPException(409, "订单号已用于其他商品")
        if record is None:
            raise HTTPException(422, "套餐或价格已更新，请刷新商品页后重试")
        return {"order_id": record["order_id"], "status": record["status"], "amount_fen": record["amount_fen"]}

    @app.get("/go/{tracking_id}", name="ad_destination", include_in_schema=False)
    def ad_destination(tracking_id: UUID, request: Request):
        # A preview or speculative fetch must not become an observed ad click.
        headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
        if any("prefetch" in request.headers.get(key, "").lower() for key in ("sec-purpose", "purpose")):
            return Response(status_code=204, headers=headers)
        try:
            product_id = store.track(str(tracking_id), "click", "once", {}, available_skus=PRODUCTS)
        except UnknownAttribution:
            raise HTTPException(404, "广告链接无效", headers=headers)
        except UnavailableAdProduct:
            raise HTTPException(410, "这件商品已下架", headers=headers)
        location = product_url(request, product_id)
        return RedirectResponse(str(location.include_query_params(ref=tracking_id)), status_code=303, headers=headers)

    @app.post("/api/ad-events")
    def ad_event(action: AdInteraction):
        event_key, details = interaction_data(action)
        official_sku = next((item.product_id for item in action.items
                             if action.event == "purchase" and PRODUCTS[item.product_id].get("deliveryType") == "official"), None)
        try:
            store.track(str(action.tracking_id), action.event, event_key, details, membership_sku=official_sku)
        except UnknownAttribution:
            raise HTTPException(404, "广告归因标识无效")
        except MissingAdClick:
            raise HTTPException(409, "该广告尚无点击记录")
        except SubmissionConflict:
            raise HTTPException(409, "事件标识已用于其他内容")
        return {"status": "ok"}
