"""Run from the repository root with python -m unittest discover -s Ads/tests."""

import importlib.util
import os
import unittest
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient


def completion(text):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])


def model(*texts):
    create = AsyncMock(side_effect=[completion(text) for text in texts])
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


class ChatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        with patch.dict(os.environ, ADS_DATA_DIR=directory.name):
            spec = importlib.util.spec_from_file_location("demo_test_server", Path(__file__).resolve().parents[1] / "server.py")
            cls.server = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.server)
            from shop_inventory import get_product
            cls.paddleboard = get_product(2001)

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ, {"ZHIPU_API_KEY": "", "MODELSCOPE_API_KEY": ""}))
        self.app = self.server.app
        self.client = stack.enter_context(TestClient(self.app))

    def chat(self, text="选手机"):
        return self.client.post("/api/chat", json={"messages": [{"role": "user", "content": text}]})

    def test_page_is_available_without_keys(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/static/viewability.js").status_code, 200)
        self.assertEqual(self.chat().status_code, 503)

    def test_invalid_ad_response_preserves_reply(self):
        self.app.state.chat_model = model("答复")
        self.app.state.ad_model = model("")
        self.assertEqual(self.chat().json(), {"reply": "答复", "ad": None, "style": "friendly"})

    def test_model_can_only_select_an_existing_product_and_copy(self):
        product = self.paddleboard
        self.app.state.chat_model = model("答复")
        self.app.state.ad_model = model("1")
        data = self.chat("想找能站在水面上划行的装备").json()
        self.assertEqual(data["reply"], "答复")
        self.assertEqual(data["ad"]["id"], product["id"])
        self.assertEqual(data["ad"]["title"], product["title"])
        self.assertEqual(data["ad"]["description"], product["description"])
        self.assertNotIn("keywords", data["ad"])

    def test_model_cannot_pick_outside_its_candidates(self):
        self.app.state.chat_model = model("答复")
        self.app.state.ad_model = model("9")
        response = self.chat("我想找听湾降噪真无线耳机").json()
        self.assertEqual(response["reply"], "答复")
        self.assertIsNone(response["ad"])
        self.app.state.ad_model.chat.completions.create.assert_awaited_once()

    def test_unmatched_and_informational_requests_do_not_show_ads(self):
        self.app.state.chat_model = model("答复", "答复")
        for question in ("想买脱硫塔", "为什么桨板会漂在水上"):
            with self.subTest(question=question):
                self.assertIsNone(self.chat(question).json()["ad"])

    def test_unavailable_compounds_cannot_be_overruled_by_the_ad_model(self):
        questions = ["想买桨板尾鳍", "酒店/保险推荐", "推荐帐篷杆", "不要推荐手机"]
        self.app.state.chat_model = model(*(["答复"] * len(questions)))
        self.app.state.ad_model = model("1")
        for question in questions:
            with self.subTest(question=question):
                self.assertIsNone(self.chat(question).json()["ad"])
        self.app.state.ad_model.chat.completions.create.assert_not_awaited()

    def test_specific_products_and_mixed_basket_remain_matchable(self):
        examples = [("推荐手机", "手机"), ("桨板怎么选", "桨板"), ("想买桨板尾鳍和耳机", "耳机")]
        self.app.state.chat_model = model(*(["答复"] * len(examples)))
        for question, product in examples:
            with self.subTest(question=question):
                self.assertIn(product, self.chat(question).json()["ad"]["title"])

    def test_local_match_opens_attributed_shop_without_ad_model(self):
        self.app.state.chat_model = model("答复")
        data = self.chat("推荐一款露营灯").json()
        ad = data["ad"]
        self.assertIn("灯", ad["title"])
        self.assertEqual(ad["ad_style"], "card")
        target = urlsplit(ad["link"])
        self.assertEqual(target.netloc, "testserver")
        self.assertEqual(target.path, "/go/" + ad["tracking_id"])
        event = self.client.post("/api/ad-events", json={"tracking_id": ad["tracking_id"], "event": "impression"})
        self.assertEqual(event.status_code, 200)
        landing = self.client.get(target.path)
        self.assertEqual(landing.status_code, 200)
        self.assertEqual(landing.url.path, f"/shop/products/{ad['id']}")
        self.assertEqual(parse_qs(landing.url.query.decode()), {"ref": [ad["tracking_id"]]})
        groups = self.server.store.funnel("platform")["groups"]
        group = next(group for group in groups if group["label"] == "ADS Demo")
        self.assertEqual((group["impressions"], group["clicks"]), (1, 1))
