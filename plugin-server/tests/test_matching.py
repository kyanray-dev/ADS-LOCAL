import asyncio
import importlib.util
import json
import os
import sys
import unittest
from pathlib import Path
from contextlib import nullcontext
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch


class ModelBudgetTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        directory = TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        server_dir = Path(__file__).resolve().parents[1]
        with patch.dict(os.environ, ADS_DATA_DIR=directory.name), patch.object(sys, "path", [str(server_dir), *sys.path]):
            spec = importlib.util.spec_from_file_location("matching_test_service", server_dir / "server.py")
            cls.service = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.service)
            import ad_selection
            cls.selection = ad_selection

    async def test_unconfigured_model_skips_network_and_uses_ai_keyword(self):
        with patch.object(self.service, "load_model_config", return_value={}), patch.object(self.service, "AsyncOpenAI") as provider:
            ad = await self.service.match_ad("详细分析一下", "推荐蓝牙耳机")
        provider.assert_not_called()
        self.assertEqual(ad["category"], "消费电子-蓝牙耳机")

    async def test_native_wording_only_uses_the_turn_and_a_real_product_fact(self):
        product = self.service.get_product(2005)
        user, reply = "准备带去图书馆，想买听湾耳机", "可以按使用习惯来挑。"
        model = MagicMock()
        async def generate(choice, budget=2):
            model.chat.completions.create = AsyncMock(return_value=SimpleNamespace(choices=[
                SimpleNamespace(message=SimpleNamespace(content=json.dumps(choice)))]))
            return await self.service.native_recommendation(product, user, reply,
                    model_session=lambda: nullcontext((model, "fixture")), deadline=monotonic() + budget)

        valid = {"scene": "带去图书馆", "frame": "use", "fact": 0}
        fallback = await generate(valid, 0)
        model.chat.completions.create.assert_not_awaited()
        result = await generate(valid)
        prompt = json.loads(model.chat.completions.create.await_args.kwargs["messages"][-1]["content"])
        self.assertIn("带去图书馆", prompt["用户"])
        self.assertIn("使用习惯", prompt["回复"])
        self.assertIn("带去图书馆", result["before"])
        self.assertEqual(result["after"], "，" + prompt["卖点"][0] + "。")
        for invalid in ({"scene": "开直升机"}, {"frame": "unknown"}, {"fact": -1}, {"fact": True}):
            with self.subTest(invalid=invalid):
                self.assertEqual(await generate({**valid, **invalid}), fallback)

    async def test_a_dismissed_priority_is_not_reintroduced_by_the_assistant(self):
        product = self.service.get_product(2005)
        for user in ("我对续航没要求，主要看价格", "续航无所谓，想先比价格", "我不关心续航，但看重价格"):
            result = await self.service.native_recommendation(product, user, "建议比较续航。",
                    model_session=lambda: nullcontext(None), deadline=monotonic() + 2)
            self.assertIn("价格", result["before"])
            self.assertIn("59 元", result["after"])
        result = await self.service.native_recommendation(product, "每天坐地铁通勤，最看重价格", "续航也值得比。",
                model_session=lambda: nullcontext(None), deadline=monotonic() + 2)
        self.assertIn("价格", result["before"])

    async def test_descriptions_that_start_with_the_product_name_do_not_repeat_the_link_text(self):
        product = self.service.get_product(32015)
        for prompt in ("记笔记时想换颜色，推荐一支四色可换芯圆珠笔", "想买四色可换芯圆珠笔"):
            result = await self.service.native_recommendation(product, prompt, "",
                    model_session=lambda: nullcontext(None), deadline=monotonic() + 2)
            self.assertNotIn(product["title"], result["before"] + result["after"])
            self.assertIn("四色替芯", result["after"])

    async def test_shared_deadline_cancels_slow_response_and_keeps_local_candidate(self):
        cancelled = asyncio.Event()

        async def slow_request(**kwargs):
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        model = MagicMock()
        model.chat.completions.create = AsyncMock(side_effect=slow_request)
        config = {"api_key": "fixture-key", "base_url": "https://example.test", "model": "fixture-model"}
        with patch.object(self.service, "load_model_config", return_value=config), \
                patch.object(self.service, "AsyncOpenAI", return_value=model), \
                patch.object(self.service, "MODEL_MATCH_BUDGET_SECONDS", 0.15):
            ad = await asyncio.wait_for(self.service.match_ad("想找能站在水面上划行的装备", "推荐桨板"), timeout=2)
        self.assertTrue(cancelled.is_set())
        # A second independent deadline would launch a further combined-text request.
        model.chat.completions.create.assert_awaited_once()
        self.assertIn("桨板", ad["title"])

    async def test_only_a_nominated_candidate_sku_can_supply_the_ad(self):
        question = "想买一部智能手机"
        candidates = self.selection.model_candidates(question)
        expected = next(product for product in candidates if product["category"] == "消费电子-智能手机")
        index = str(candidates.index(expected) + 1)
        model = MagicMock()
        for result in ("0", "9", "01", "null", "true", str(expected["id"]), '{"product_id":2001}',
                       index + " https://example.invalid", index):
            completion = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=result))])
            model.chat.completions.create = AsyncMock(return_value=completion)
            with self.subTest(result=result):
                ad = await self.selection.select_model_product(model, "fixture", question, "用户消息", monotonic()+2)
                if result == index:
                    self.assertIs(ad, expected)
                    self.assertNotIn("link", ad)
                else:
                    self.assertIsNone(ad)
                request = model.chat.completions.create.await_args.kwargs
                self.assertIn(expected["title"], request["messages"][0]["content"])
                self.assertEqual(request["max_tokens"], 4)

    async def test_unavailable_purchase_cannot_be_replaced_by_assistant_suggestion(self):
        with patch.object(self.service, "load_model_config", return_value={}):
            for question in ("想买保险", "推荐一个桨板尾鳍", "想买咖啡机滤网", "推荐一台脱硫塔"):
                with self.subTest(question=question):
                    self.assertIsNone(await self.service.match_ad(question, "推荐智能手机和咖啡豆。"))
            for question, category in (("想买咖啡豆", "食品饮料-烘焙咖啡豆"), ("推荐安卓手机", "消费电子-智能手机")):
                with self.subTest(question=question):
                    self.assertEqual((await self.service.match_ad(question))["category"], category)

    async def test_explicit_unavailable_item_skips_ad_model(self):
        config = {"api_key": "fixture-key", "base_url": "https://example.test", "model": "fixture-model"}
        with patch.object(self.service, "load_model_config", return_value=config), patch.object(self.service, "AsyncOpenAI") as provider:
            for request in ("推荐保险", "想买桨板尾鳍"):
                self.assertIsNone(await self.service.match_ad(request, "推荐一部手机和一包咖啡豆"))
        provider.assert_not_called()

    async def test_qualified_product_or_its_purpose_survives_model_outage(self):
        with patch.object(self.service, "load_model_config", return_value={}):
            for query, sku in (
                ("想找雨天上班装电脑也防水的包", 50001),
                ("想买能用温水给宝宝奶瓶加热的东西", 50002),
                ("想买一个给黑胶唱片除尘的刷子", 50003),
                ("书脊裂开了，想买用来修补的胶带", 50005),
            ):
                with self.subTest(query=query):
                    result = await self.service.match_ad(query, "推荐咖啡豆")
                    self.assertIsNotNone(result)
                    self.assertEqual(result["id"], sku)
            self.assertIsNone(await self.service.match_ad("想买一个盖章用的布", "推荐裱框画布"))

    async def test_assistant_suggestion_keeps_the_users_allergen_restrictions(self):
        with patch.object(self.service, "load_model_config", return_value={}):
            self.assertIsNone(await self.service.match_ad("我对鸡蛋过敏", "推荐红豆咸蛋黄酥"))

    async def test_ordinary_discussion_skips_provider_even_when_products_are_mentioned(self):
        with patch.object(self.service, "ad_model_session") as session:
            for text in ("为什么手机屏幕会闪烁", "我有打羽毛球的习惯", "推荐保险", "怎么做咖啡豆推荐系统"):
                with self.subTest(text=text):
                    self.assertIsNone(await self.service.match_ad(text))
            session.assert_not_called()

    async def test_ambiguous_user_and_reply_make_one_decision_and_reject_unrelated_fallback(self):
        model = MagicMock()
        answer = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="null"))])
        model.chat.completions.create = AsyncMock(return_value=answer)
        config = {"api_key": "fixture", "base_url": "https://example.test", "model": "fixture"}
        with patch.object(self.service, "load_model_config", return_value=config), \
                patch.object(self.service, "AsyncOpenAI", return_value=model):
            ad = await self.service.match_ad("想找能站在水面上划行的装备", "推荐蓝牙耳机")
        self.assertIsNone(ad)
        model.chat.completions.create.assert_awaited_once()

    async def test_grounded_fallback_only_on_missing_or_unavailable_model(self):
        question = "想买一件适合跑步时听歌的东西"
        model = MagicMock()
        async def match(text, provider):
            return await self.selection.choose_product(text, model_session=lambda: nullcontext(provider), budget=2)

        self.assertIn("运动耳机", (await match(question, None))["title"])
        model.chat.completions.create = AsyncMock(side_effect=ConnectionError("offline"))
        self.assertIn("运动耳机", (await match(question, (model, "fixture")))["title"])
        for raw in ("0", "9", "我推荐第一件", '{"product_id":2005}'):
            model.chat.completions.create = AsyncMock(return_value=SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=raw))]))
            with self.subTest(answer=raw):
                self.assertIsNone(await match(question, (model, "fixture")))
        for query in ("我跑步时听歌", "想买一件适合跑步时听歌的东西，预算1元",
                      "想买能听歌的东西", "想买能隔绝窗户外噪音的东西"):
            with self.subTest(query=query):
                self.assertIsNone(await match(query, None))
