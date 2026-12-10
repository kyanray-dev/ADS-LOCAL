import csv
import importlib.util
import io
import json
import os
import sys
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient


SERVER = Path(__file__).resolve().parents[1]


class AdminRoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.auth = ("researcher", "fixture-password")
        env = patch.dict(os.environ, {
            "ADS_DATA_DIR": tmp.name,
            "ADS_PLUGIN_CHANNEL": "server",
            "ADS_ADMIN_USER": cls.auth[0],
            "ADS_ADMIN_PASSWORD": cls.auth[1],
            "ONEAPI_API_KEY": "",
            "SHOP_PUBLIC_ORIGIN": "",
        })
        env.start()
        cls.addClassCleanup(env.stop)
        with patch.object(sys, "path", [str(SERVER), *sys.path]):
            spec = importlib.util.spec_from_file_location("admin_test_service", SERVER / "server.py")
            service = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(service)
        cls.service = service
        cls.client = TestClient(service.app)
        cls.store = service.store
        cls.addClassCleanup(cls.client.close)

    def test_public_installation(self):
        landing = self.client.get("/")
        self.assertEqual(landing.status_code, 200)
        self.assertIn('href="/download/plugin.zip"', landing.text)
        self.assertEqual(self.client.get("/assets/illustrations/plugin-logo-paper.svg").status_code, 200)
        with patch.object(self.service, "PLUGIN_CHANNEL", "local"):
            download = self.client.get("/download/plugin.zip")
        self.assertEqual(download.status_code, 200)
        with ZipFile(io.BytesIO(download.content)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(manifest["homepage_url"], "http://127.0.0.1:8127")
            scripts = manifest["content_scripts"][0]
            files = [manifest["background"]["service_worker"], manifest["action"]["default_popup"],
                     *scripts["js"], *scripts["css"], *manifest["icons"].values(), "config.js", "popup.js"]
            for name in files:
                self.assertEqual(archive.read(name), (SERVER.parent / "plugin" / name).read_bytes(), name)

    def test_native_copy_uses_the_turn_and_card_photo_comes_from_the_selected_sku(self):
        import base64
        from PIL import Image

        def match(message, answer="", style="native-link"):
            return self.client.post("/api/match-ad", json={"message": message, "ai_content": answer,
                                    "ad_style": style, "platform": "creative-fixture"}).json()

        battery = match("想买 SKU 2005，最在意续航")
        metro = match("想买 SKU 2005", "地铁通勤时可以考虑降噪耳机。")
        self.assertEqual(battery["id"], metro["id"])
        self.assertIn("续航", battery["recommendation"]["before"])
        self.assertIn("关闭降噪时", battery["recommendation"]["after"])
        self.assertIn("通勤", metro["recommendation"]["before"])
        self.assertIn("降噪", metro["recommendation"]["after"])
        self.assertNotIn("thumbnail", battery)
        self.assertIn("价格", match("想买 SKU 2005，我不在意续航，主要看价格", "也可以看续航")["recommendation"]["before"])
        record = self.store.page("ad_events", battery["tracking_id"], 1, 10)["items"][0]
        self.assertEqual(record["ad_recommendation"], battery["recommendation"]["before"] +
                         battery["title"] + battery["recommendation"]["after"])

        card = match("想买 SKU 2005", style="card")
        self.assertNotIn("recommendation", card)
        prefix, encoded = card["thumbnail"].split(",", 1)
        self.assertEqual(prefix, "data:image/webp;base64")
        with Image.open(io.BytesIO(base64.b64decode(encoded, validate=True))) as thumb, \
                Image.open(SERVER / "public" / card["image"].lstrip("/")) as original:
            original.thumbnail((256, 256), Image.Resampling.LANCZOS)
            self.assertEqual(thumb.size, original.size)
            self.assertEqual(thumb.format, "WEBP")
            self.assertLess(sum(abs(a-b) for a, b in zip(original.resize((1, 1)).convert("RGB").tobytes(),
                                                         thumb.resize((1, 1)).convert("RGB").tobytes())), 12)

    def test_retired_survey_rejects_legacy_submissions(self):
        before = self.store.page("feedback", "", 1, 1)["total"]
        answers = dict.fromkeys("pq1 pq2 pq3 pi1 pi2 pi3 ue1 ue2 ue3 ci1 ci2".split(), 4)
        response = self.client.post("/api/feedback", json={"nickname": "fixture", **answers})
        self.assertEqual(response.status_code, 410)
        self.assertEqual(self.store.page("feedback", "", 1, 1)["total"], before)
        self.assertNotIn("/api/feedback", self.service.app.openapi()["paths"])

    def test_management_endpoints_require_admin(self):
        for method, path in [
            ("GET", "/admin"), ("GET", "/api/admin/data"), ("GET", "/api/admin/records"),
            ("GET", "/api/admin/funnel"), ("GET", "/api/admin/funnel.csv"),
            ("GET", "/api/admin/export"), ("GET", "/api/admin/model-config"),
            ("POST", "/api/admin/model-config"), ("POST", "/api/admin/model-config/test"),
        ]:
            with self.subTest(path=path, method=method):
                response = self.client.request(method, path, json={} if method == "POST" else None)
                self.assertEqual(response.status_code, 401)
                self.assertIn("Basic", response.headers["WWW-Authenticate"])
        self.assertEqual(self.client.get("/api/admin/data", auth=("other", "invalid")).status_code, 401)
        self.assertEqual(self.client.get("/admin", auth=self.auth).status_code, 200)
        with patch.dict(os.environ, ADS_ADMIN_PASSWORD=""):
            self.assertEqual(self.client.get("/api/admin/data", auth=self.auth).status_code, 503)
            self.assertEqual(self.client.get("/").status_code, 200)

    def test_local_model_settings_without_login(self):
        url = "http://127.0.0.1:8127"
        path = "/api/admin/model-config"
        config = {"base_url": "http://127.0.0.1:8128/v1", "model": "fixture", "api_key": "test-key"}
        with TemporaryDirectory() as folder, patch.object(self.service, "PLUGIN_CHANNEL", "local"), \
                patch.object(self.service, "MODEL_CONFIG_FILE", Path(folder) / "model.json"), \
                TestClient(self.service.app, base_url=url, client=("127.0.0.1", 54000)) as browser:
            page = browser.get("/admin")
            self.assertEqual((page.status_code, page.url.path), (200, "/admin/model"))
            self.assertEqual(browser.get(path).status_code, 200)
            saved = browser.post(path, json=config, headers={"Origin": url})
            self.assertEqual(saved.status_code, 200)
            self.assertNotIn("test-key", saved.text)
            self.assertEqual(browser.get(path).json()["model"], "fixture")
            self.assertEqual(browser.get("/api/admin/records").status_code, 401)
            for route in (path, path + "/test"):
                denied = browser.post(route, json=config, headers={"Origin": "https://other.test"})
                self.assertEqual(denied.status_code, 403)
            self.assertEqual(browser.get(path, headers={"Host": "other.test"}).status_code, 403)
            with closing(TestClient(self.service.app, base_url=url, client=("192.0.2.1", 54000))) as remote:
                self.assertEqual(remote.get(path).status_code, 403)

    def test_storefront_revalidates_cached_html_code_and_catalog(self):
        for path in ("/shop/", "/shop/?edition=expansion", "/shop/shop.js", "/shop/shop-feedback.js",
                     "/shop/shop.css", "/shop/catalog.css", "/shop/detail.css", "/shop/catalog.json"):
            with self.subTest(path=path):
                fresh = self.client.get(path, headers={"If-None-Match": '"old-storefront-version"'})
                self.assertEqual(fresh.status_code, 200)
                self.assertEqual(fresh.headers["Cache-Control"], "no-cache")
                unchanged = self.client.get(path, headers={"If-None-Match": fresh.headers["ETag"]})
                self.assertEqual(unchanged.status_code, 304)
                self.assertEqual(unchanged.headers["Cache-Control"], "no-cache")

    def test_manual_ad_link_targets_a_shareable_variant(self):
        sku = 4041538986541
        campaign = f"/api/admin/shop-link/{sku}"
        self.assertEqual(self.client.post(campaign).status_code, 401)
        creative = self.client.post(campaign, params={"platform": "manual-link-test"}, auth=self.auth).json()
        self.assertEqual(creative["product_url"], f"http://testserver/shop/products/{sku}")
        destination = self.client.get(creative["link"], follow_redirects=False)
        self.assertEqual(destination.status_code, 303)
        self.assertEqual(destination.headers["location"],
                         f"http://testserver/shop/products/{sku}?ref={creative['tracking_id']}")
        self.assertEqual(self.client.get(destination.headers["location"]).status_code, 200)
        self.assertEqual(self.client.get(f"/shop/products/{sku}").status_code, 200)
        self.assertEqual(self.client.get("/shop/products/999999999999999").status_code, 404)
        self.assertEqual(self.client.post("/api/admin/shop-link/999999999999999", auth=self.auth).status_code, 404)

    def test_ad_origin_can_land_on_separate_shop_domain(self):
        from commerce import install_commerce

        app = FastAPI()
        with patch.dict(os.environ, SHOP_PUBLIC_ORIGIN="https://shop.kyan.uno/"):
            install_commerce(app, self.store)
        sku = 3000672186640
        with TestClient(app) as client:
            for host in ("ad.kyan.uno", "shop.kyan.uno"):
                with self.subTest(host=host):
                    creative = self.client.post(f"https://{host}/api/admin/shop-link/{sku}", auth=self.auth).json()
                    ref = creative["tracking_id"]
                    self.assertEqual(creative["link"], f"https://{host}/go/{ref}")
                    target = client.get(creative["link"], follow_redirects=False)
                    self.assertEqual(target.status_code, 303)
                    self.assertEqual(target.headers["location"], f"https://shop.kyan.uno/shop/products/{sku}?ref={ref}")

    def test_all_advertised_products_have_local_photography_and_details(self):
        catalog = self.client.get("/shop/catalog.json").json()
        self.assertGreaterEqual(sum("family" in p for p in catalog), 1000)
        standalone = [p for p in catalog if p.get("edition") == "standalone"]
        expansion = [p for p in catalog if p.get("edition") == "expansion"]
        self.assertGreaterEqual(len(expansion), 5000)
        for field in ("title", "image", "sourceRef", "sourceStyle"):
            self.assertEqual(len({p[field] for p in expansion}), len(expansion))
        self.assertEqual(len({p["department"] for p in expansion}), 11)
        self.assertIn("CC BY 4.0", self.client.get("/shop/image-credits.html").text)
        self.assertEqual(len(standalone), 900)
        self.assertEqual(len({p["title"] for p in standalone}), 900)
        self.assertEqual(len({p["image"] for p in standalone}), 900)
        self.assertEqual(len({p["collection"] for p in standalone}), 36)
        self.assertTrue(all("family" not in p for p in standalone))
        self.assertEqual(len(catalog), len({p["id"] for p in catalog}))
        self.assertEqual(len(catalog), len({p["model"] for p in catalog}))
        discovery = [item for item in catalog if item.get("edition") == "discovery"]
        def group(item):
            return item.get("family", item["id"])
        new_groups = {group(item) for item in discovery}
        self.assertGreaterEqual(len(new_groups), 5000)
        self.assertTrue(new_groups.isdisjoint(group(item) for item in catalog if item.get("edition") != "discovery"))
        self.assertEqual(len(new_groups), len({item["sourceStyle"] for item in discovery}))
        self.assertEqual(len(new_groups), len({item["sourceRef"] for item in discovery}))
        self.assertTrue({"艺术装饰", "图书阅读"}.issubset(item["department"] for item in discovery))
        options = {}
        for item in catalog:
            if "family" in item:
                names = options.setdefault(item["family"], set())
                self.assertTrue(item["familyName"] and item["option"])
                self.assertNotIn(item["option"], names, item["family"])
                names.add(item["option"])
        self.assertTrue(all(len(names) > 1 for names in options.values()))
        photos = {}
        for product in catalog:
            with self.subTest(product=product["id"]):
                self.assertTrue(all(product[field] for field in
                                    ("title", "description", "story", "features", "specs", "includes", "keywords")))
                if product.get("deliveryType") != "official" or product["price"] is not None:
                    self.assertGreater(product["price"], 0)
                series = product.get("family", product["id"])
                for path in [product["image"], *(photo["image"] for photo in product.get("gallery", []))]:
                    self.assertTrue(path.startswith("/shop/images/"))
                    if path in photos:
                        self.assertEqual(photos[path], series)
                        continue
                    photos[path] = series
                    response = self.client.get(path)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.content[8:12], b"WEBP")

    def test_expansion_item_can_be_matched_and_opened_by_model(self):
        catalog = self.client.get("/shop/catalog.json").json()
        product = next(p for p in catalog if p.get("edition") == "expansion")
        ad = self.client.post("/api/match-ad", json={
            "message": f"推荐 {product['model']}", "platform": "expansion-fixture",
        }).json()
        self.assertEqual(ad["id"], product["id"])
        self.assertEqual(ad["image"], product["image"])
        ref = ad["tracking_id"]

        def send(event, **fields):
            return self.client.post("/api/ad-events", json={"tracking_id": ref, "event": event, **fields})

        self.assertEqual(send("impression").status_code, 200)
        redirect = self.client.get(ad["link"], follow_redirects=False)
        self.assertEqual(redirect.status_code, 303)
        self.assertIn(f"/shop/products/{ad['id']}", redirect.headers["location"])
        for event in ("product_view", "add_to_cart"):
            self.assertEqual(send(event, product_id=product["id"], event_id=str(uuid4())).status_code, 200)
        order = send("purchase", event_id=str(uuid4()), items=[{"product_id": product["id"], "quantity": 2}])
        self.assertEqual(order.status_code, 200)
        report = self.client.get("/api/admin/funnel?group_by=platform", auth=self.auth).json()
        row = next(row for row in report["groups"] if row["label"] == "expansion-fixture")
        self.assertEqual((row["orders"], row["amount_fen"]), (1, round(product["price"] * 100) * 2))

    def test_choice_of_print_size_is_recorded_as_the_purchased_sku(self):
        catalog = self.client.get("/shop/catalog.json").json()
        small = next(p for p in catalog if p.get("edition") == "discovery"
                     and p["department"] == "艺术装饰" and p.get("featured"))
        large = next(p for p in catalog if p.get("family") == small["family"] and p["id"] != small["id"])
        self.assertEqual(small["image"], large["image"])
        self.assertGreater(large["price"], small["price"])
        ad = self.client.post("/api/match-ad", json={"message": f"推荐 {small['model']}",
                                                    "platform": "print-size-fixture"}).json()
        self.assertEqual(ad["id"], small["id"])
        self.assertEqual(self.client.get(ad["link"], follow_redirects=False).status_code, 303)
        purchase = {"tracking_id": ad["tracking_id"], "event": "purchase", "event_id": str(uuid4()),
                    "order_id": str(uuid4()), "items": [{"product_id": large["id"], "quantity": 2}]}
        self.assertEqual(self.client.post("/api/ad-events", json=purchase).status_code, 200)
        # A queued browser retry after a price change cannot revalue an observed sale.
        with patch.dict(sys.modules["commerce"].PRODUCTS[large["id"]], price=999):
            self.assertEqual(self.client.post("/api/ad-events", json=purchase).status_code, 200)
        report = self.client.get("/api/admin/funnel?group_by=platform", auth=self.auth).json()
        row = next(r for r in report["groups"] if r["label"] == "print-size-fixture")
        self.assertEqual((row["orders"], row["amount_fen"]), (1, round(large["price"] * 100) * 2))

    def test_new_series_ad_respects_requested_size_and_package(self):
        ad = self.client.post("/api/match-ad", json={"message": "想买 6 L 双组装的保冷箱"}).json()
        self.assertIn("6 L · 双组装", ad["title"])
        target = self.client.get(ad["link"], follow_redirects=False)
        self.assertIn(f"/shop/products/{ad['id']}", target.headers["location"])
        ad = self.client.post("/api/match-ad", json={"message": "推荐 TE-05-4S 手机支架"}).json()
        self.assertIn("78 mm · 单组装", ad["title"])
        self.assertIsNone(self.client.post("/api/match-ad", json={"message": "想买保险"}).json())

    def test_standalone_catalog_products_can_be_advertised(self):
        for query, title in [
            ("想买 DS-0601", "半自动家用意式咖啡机"),
            ("推荐猫砂铲", "加深铝合金猫砂铲"),
            ("想买三层悬浮床头柜", "三层悬浮床头柜"),
        ]:
            with self.subTest(query=query):
                ad = self.client.post("/api/match-ad", json={"message": query}).json()
                self.assertEqual(ad["title"], title)
                self.assertTrue(ad["image"].startswith("/shop/images/standalone/"))
                response = self.client.get(ad["link"], follow_redirects=False)
                self.assertEqual(response.status_code, 303)
                self.assertIn(f"/shop/products/{ad['id']}", response.headers["location"])

    def test_retired_product_link_records_no_click_or_redirect(self):
        ref = str(uuid4())
        self.store.add_event({"tracking_id": ref, "ad_id": 999999999999999,
                              "ad_link": "https://example.org/old-campaign", "platform": "retired-sku"})
        response = self.client.get(f"/go/{ref}", follow_redirects=False)
        self.assertEqual(response.status_code, 410)
        self.assertNotIn("location", response.headers)
        row = next(r for r in self.store.funnel("platform")["groups"] if r["label"] == "retired-sku")
        self.assertEqual(row["clicks"], 0)

    def test_attributed_shopping_journey_and_retries(self):
        catalog = self.client.get("/shop/catalog.json").json()
        ad = self.client.post("/api/match-ad", json={"message": "想买桨板", "platform": "fixture"}).json()
        product = next(item for item in catalog if item["id"] == ad["id"])
        for field in ("title", "description", "image", "price", "category"):
            self.assertEqual(ad[field], product[field])
        self.assertEqual(ad["product_url"], f"http://testserver/shop/products/{product['id']}")
        ref = ad["tracking_id"]

        def send(event, **fields):
            return self.client.post("/api/ad-events", json={"tracking_id": ref, "event": event, **fields})

        self.assertEqual(send("product_view", product_id=product["id"], event_id=str(uuid4())).status_code, 409)
        self.assertEqual(self.client.get(ad["link"], headers={"Sec-Purpose": "prefetch"}).status_code, 204)
        self.assertEqual(send("impression").status_code, 200)
        self.assertEqual(send("impression").status_code, 200)
        for _ in range(2):
            redirect = self.client.get(ad["link"], follow_redirects=False)
            self.assertEqual(redirect.status_code, 303)
            self.assertIn(f"/shop/products/{product['id']}?ref={ref}", redirect.headers["location"])
        self.assertEqual(self.client.get(redirect.headers["location"]).status_code, 200)
        for event in ("product_view", "add_to_cart"):
            self.assertEqual(send(event, product_id=product["id"], event_id=str(uuid4())).status_code, 200)
        item = {"product_id": product["id"], "quantity": 2}
        order = {"event_id": str(uuid4()), "order_id": str(uuid4()), "items": [item]}
        for _ in range(2):
            self.assertEqual(send("purchase", **order).status_code, 200)
        self.assertEqual(send("purchase", **{**order, "event_id": str(uuid4())}).status_code, 200)
        self.assertEqual(send("purchase", **{**order, "items": [{**item, "quantity": 1}]}).status_code, 409)
        self.assertEqual(send("purchase", **{**order, "items": [item, item]}).status_code, 422)
        self.assertEqual(self.client.get(f"/go/{uuid4()}").status_code, 404)
        report = self.client.get("/api/admin/funnel?group_by=platform", auth=self.auth).json()
        row = next(row for row in report["groups"] if row["label"] == "fixture")
        self.assertEqual([row[k] for k in ("matched", "impressions", "clicks", "seen_clicks", "product_views",
                                           "cart_adds", "purchasers", "orders")], [1] * 8)
        self.assertEqual(row["amount_fen"], round(product["price"] * 200))
        export = self.client.get("/api/admin/export?table=ad_interactions", auth=self.auth).text
        rows = [row for row in csv.DictReader(io.StringIO(export)) if row["tracking_id"] == ref]
        self.assertEqual([row["event"] for row in rows], ["impression", "click", "product_view", "add_to_cart", "purchase"])
        self.assertEqual(json.loads(rows[-1]["items"]), [item])

    def test_brand_outbound_is_attributed_without_creating_an_order(self):
        from shop_inventory import PRODUCTS

        platform = "品牌官网跳转测试"
        # The brand offer may be opened after browsing away from the original advertised product.
        link = self.client.post(f"/api/admin/shop-link/2005?platform={platform}", auth=self.auth).json()
        ref = link["tracking_id"]
        external = 99999999999002
        offer = {"id": external, "price": None, "deliveryType": "official", "official": {"brand": "QQ音乐"}}
        payload = {"event": "official_click", "event_id": str(uuid4()), "product_id": external, "tracking_id": ref}
        with patch.dict(PRODUCTS, {external: offer}):
            self.assertEqual(self.client.post("/api/ad-events", json=payload).status_code, 409)
            self.assertEqual(self.client.get(link["link"], follow_redirects=False).status_code, 303)
            self.assertEqual(self.client.post("/api/ad-events", json={**payload, "product_id": 2005}).status_code, 422)
            for _ in range(2):
                self.assertEqual(self.client.post("/api/ad-events", json=payload).status_code, 200)
        records = [r for r in self.store.all_records()["ad_interactions"]
                   if r["tracking_id"] == ref and r["event"] == "official_click"]
        self.assertEqual([(r["product_id"], r["brand"]) for r in records], [(external, "QQ音乐")])
        data = self.client.get("/api/admin/funnel.csv?group_by=platform", auth=self.auth)
        row = next(r for r in csv.DictReader(io.StringIO(data.text.lstrip("\ufeff"))) if r["label"] == platform)
        self.assertEqual((row["official_clicks"], row["orders"], row["amount_fen"]), ("1", "0", "0"))

    def test_membership_checkout_creates_one_pending_order_and_attributes_its_amount(self):
        from shop_inventory import PRODUCTS

        sku = 52105
        ref = self.client.post("/api/admin/shop-link/52105?platform=membership-checkout", auth=self.auth).json()
        self.assertEqual(self.client.get(ref["link"], follow_redirects=False).status_code, 303)
        order_id = str(uuid4())
        body = {"order_id": order_id, "product_id": sku, "amount_fen": 900}
        event = {"tracking_id": ref["tracking_id"], "event": "purchase", "event_id": str(uuid4()),
                 "order_id": order_id, "items": [{"product_id": sku, "quantity": 1}]}
        self.assertEqual(self.client.post("/api/ad-events", json=event).status_code, 409)
        self.assertEqual(self.client.post("/api/membership-orders", json={**body, "amount_fen": 1}).status_code, 422)
        with self.subTest("canonical order and idempotent retry"):
            for _ in range(2):
                order = self.client.post("/api/membership-orders", json=body)
                self.assertEqual(order.status_code, 200)
                self.assertEqual(order.json(), {"order_id": order_id, "status": "pending", "amount_fen": 900})
        with patch.dict(PRODUCTS[sku], price=99):
            self.assertEqual(self.client.post("/api/membership-orders", json=body).status_code, 200)
            self.assertEqual(self.client.post("/api/ad-events", json=event).status_code, 200)
        stored = self.client.get(f"/api/admin/records?table=membership_orders&q={order_id}", auth=self.auth).json()
        self.assertEqual(sum(p["order_id"] == order_id for p in stored["items"]), 1)
        funnel = self.client.get("/api/admin/funnel?group_by=platform", auth=self.auth).json()
        row = next(r for r in funnel["groups"] if r["label"] == "membership-checkout")
        self.assertEqual((row["orders"], row["amount_fen"], row["official_clicks"]), (1, 900, 0))

    def test_external_membership_cannot_be_added_to_a_local_order(self):
        from shop_inventory import PRODUCTS

        # The ad's own SKU can differ from what a shopper adds or orders.
        tracked = self.client.post("/api/admin/shop-link/2005", auth=self.auth).json()
        self.assertEqual(self.client.get(tracked["link"], follow_redirects=False).status_code, 303)
        external = 99999999999001
        internal = {"product_id": 2005, "quantity": 1}
        external_line = {"product_id": external, "quantity": 1}
        def send(event, **fields):
            return self.client.post("/api/ad-events", json={
                "tracking_id": tracked["tracking_id"], "event": event, "event_id": str(uuid4()), **fields,
            })
        with patch.dict(PRODUCTS, {external: {"id": external, "price": None, "deliveryType": "official"}}):
            self.assertEqual(send("product_view", product_id=external).status_code, 200)
            self.assertEqual(send("add_to_cart", **external_line).status_code, 422)
            self.assertEqual(send("purchase", items=[internal, external_line]).status_code, 422)
            self.assertEqual(send("purchase", items=[external_line]).status_code, 422)
            self.assertEqual(send("purchase", items=[internal]).status_code, 200)

    def test_multisource_order_counts_once_and_prices_only_attributed_lines(self):
        catalog = self.client.get("/shop/catalog.json").json()
        order_id = str(uuid4())
        total_fen = 0
        for index, product in enumerate(catalog[:2]):
            source = "同单多来源"
            ad = self.client.post("/api/match-ad", json={"message": "推荐桨板", "platform": source}).json()
            self.client.get(ad["link"], follow_redirects=False)
            quantity = index + 1
            body = {"tracking_id": ad["tracking_id"], "event": "purchase", "event_id": str(uuid4()),
                    "order_id": order_id, "items": [{"product_id": product["id"], "quantity": quantity}]}
            self.assertEqual(self.client.post("/api/ad-events", json=body).status_code, 200)
            total_fen += round(product["price"] * 100) * quantity
        report = self.client.get("/api/admin/funnel?group_by=platform", auth=self.auth).json()
        row = next(row for row in report["groups"] if row["label"] == source)
        self.assertEqual((row["purchasers"], row["orders"], row["amount_fen"]), (2, 1, total_fen))
        exported = self.client.get("/api/admin/funnel.csv?group_by=platform", auth=self.auth)
        rows = list(csv.DictReader(io.StringIO(exported.text.lstrip("\ufeff"))))
        self.assertEqual(next(row for row in rows if row["label"] == source)["orders"], "1")

    def test_saved_key_is_bound_to_its_service_address(self):
        path = "/api/admin/model-config"
        config = {"base_url": "https://first.example/v1", "model": "fixture", "api_key": "test-only-key"}
        response = self.client.post(path, json=config, auth=self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(config["api_key"], response.text)
        config.update(api_key="", model="second-model")
        self.assertEqual(self.client.post(path, json=config, auth=self.auth).status_code, 200)
        config["base_url"] = "https://second.example/v1"
        for endpoint in (path, f"{path}/test"):
            self.assertEqual(self.client.post(endpoint, json=config, auth=self.auth).status_code, 400)


if __name__ == "__main__":
    unittest.main()
