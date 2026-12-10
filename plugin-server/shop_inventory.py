"""Merchandise sold by the storefront, indexed by its canonical SKU."""

import json
from math import isfinite
from pathlib import Path
from urllib.parse import urlsplit
from catalog_pricing import membership_price_fen

SHOP = Path(__file__).resolve().parent / "public" / "shop"

# Both purchase links and the page documenting the offer must belong to its provider.
OFFICIAL_HOSTS = {
    "爱奇艺": {"www.iqiyi.com"},
    "哔哩哔哩": {"account.bilibili.com", "www.bilibili.com"},
    "腾讯视频": {"film.qq.com", "film.video.qq.com"},
    "优酷": {"pay.youku.com", "svip.youku.com"},
    "QQ音乐": {"y.qq.com"},
    "酷狗音乐": {"vip.kugou.com"},
    "Apple Music": {"www.apple.com.cn"},
    "Microsoft 365": {"www.microsoft.com"},
    "WPS": {"vip.wps.cn"},
    "百度网盘": {"yun.baidu.com"},
}


def valid_official_url(value, hosts):
    if not isinstance(value, str) or not value.isprintable() or "\\" in value or any(ch.isspace() for ch in value):
        return False
    try:
        parsed = urlsplit(value)
        return parsed.scheme == "https" and parsed.netloc.lower() in hosts
    except ValueError:
        return False


def valid_sku(value) -> bool:
    # This is also the ID range accepted by /shop/products/<sku>.
    return type(value) is int and 0 < value < 10**15


def load_products(shop: Path) -> dict[int, dict]:
    with (shop / "catalog.json").open(encoding="utf-8") as source:
        catalog = json.load(source)
    products = {}
    checked_images = set()
    for product in catalog:
        sku = product["id"]
        if not valid_sku(sku) or sku in products:
            raise ValueError(f"Invalid or duplicate storefront SKU: {sku!r}")
        for key in ("title", "description", "category", "collection", "model"):
            if not isinstance(product.get(key), str) or not product[key].strip():
                raise ValueError(f"Missing storefront {key} for SKU {sku}")
        is_official = product.get("deliveryType") == "official"
        if is_official:
            offer = product.get("official")
            if not isinstance(offer, dict) or not isinstance(offer.get("brand"), str):
                raise ValueError(f"Missing official subscription provider for SKU {sku}")
            hosts = OFFICIAL_HOSTS.get(offer["brand"], ())
            if not all(valid_official_url(offer.get(key), hosts) for key in ("url", "source")):
                raise ValueError(f"Invalid official subscription destination or source for SKU {sku}")
            for key in ("aliases", "planAliases"):
                names = offer.get(key, [])
                if not isinstance(names, list) or any(not isinstance(name, str) or not name.strip() for name in names):
                    raise ValueError(f"Invalid official subscription {key} for SKU {sku}")
            terms = offer.get("durationsDays", [])
            if not isinstance(terms, list) or any(type(days) is not int or days <= 0 for days in terms):
                raise ValueError(f"Invalid official subscription duration for SKU {sku}")
            if "priceFen" in offer:
                reference = offer["priceFen"]
                if (type(reference) is not int or reference <= 0 or len(terms) != 1
                        or not valid_official_url(offer.get("priceSource"), {*hosts, "apps.apple.com"})
                        or not isinstance(offer.get("priceLabel"), str) or not offer["priceLabel"]
                        or product.get("price") != membership_price_fen(reference) / 100):
                    raise ValueError(f"Invalid official subscription reference price for SKU {sku}")
        price = product.get("price")
        if not (is_official and "price" in product and price is None) and (
                type(price) not in (int, float) or not isfinite(price) or price <= 0):
            raise ValueError(f"Invalid storefront price for SKU {sku}")
        image = product.get("image")
        if not isinstance(image, str):
            raise ValueError(f"Missing storefront image for SKU {sku}")
        if image not in checked_images:
            if not image.startswith("/shop/images/") or ".." in image.split("/") or not (shop / image.removeprefix("/shop/")).is_file():
                raise ValueError(f"Missing storefront image for SKU {sku}: {image!r}")
            checked_images.add(image)
        products[sku] = product
    return products


PRODUCTS = load_products(SHOP)
CATALOG = tuple(PRODUCTS.values())


def get_product(sku) -> dict | None:
    return PRODUCTS.get(sku) if valid_sku(sku) else None
