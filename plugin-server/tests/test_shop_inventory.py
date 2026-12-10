import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


class ShopInventoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1]), *sys.path]):
            import catalog_matching
            import shop_inventory
        cls.inventory = shop_inventory
        cls.matcher = catalog_matching

    def test_inventory_rejects_ambiguous_unroutable_or_unpictured_products(self):
        product = self.inventory.CATALOG[0]
        with TemporaryDirectory() as tmp:
            shop = Path(tmp)
            image = shop / product["image"].removeprefix("/shop/")
            image.parent.mkdir(parents=True)
            image.touch()
            for bad in (
                dict(product), dict(product, id=True), dict(product, id=10**15),
                dict(product, id="2001"), dict(product, id=999, image="/shop/images/missing.webp"),
                dict(product, id=999, price=float("nan")), dict(product, id=999, price=-1),
                dict(product, id=999, price=None), dict(product, id=999, price=0),
            ):
                with self.subTest(sku=bad["id"]):
                    (shop / "catalog.json").write_text(json.dumps([product, bad]))
                    with self.assertRaises(ValueError):
                        self.inventory.load_products(shop)

    def test_official_offer_requires_a_provider_owned_destination_and_source(self):
        link = "https://www.apple.com.cn/apple-music/"
        offer = {"brand": "Apple Music", "source": link, "url": link}
        product = dict(self.inventory.CATALOG[0], price=None, deliveryType="official", official=offer)
        with TemporaryDirectory() as tmp:
            shop = Path(tmp)
            image = shop / product["image"].removeprefix("/shop/")
            image.parent.mkdir(parents=True)
            image.touch()
            path = shop / "catalog.json"
            for price in (12.0, None):
                path.write_text(json.dumps([dict(product, price=price)]))
                self.assertEqual(self.inventory.load_products(shop)[product["id"]]["price"], price)
            for changes in (
                {"url": "https://www.apple.com.cn.invalid/apple-music/"},
                {"source": "https://www.apple.com.cn@unrelated.invalid/"},
                {"url": "http://www.apple.com.cn/apple-music/"},
                {"url": "https://www.apple.com.cn:8443/"},
                {"url": "https://www.apple.com.cn\n/"},
                {"brand": "Microsoft 365"},
                {"aliases": "音乐会员"},
                {"durationsDays": [False, 0]},
            ):
                with self.subTest(changes=changes):
                    path.write_text(json.dumps([dict(product, official={**offer, **changes})]))
                    with self.assertRaisesRegex(ValueError, "official subscription"):
                        self.inventory.load_products(shop)

    def test_models_and_sku_references_resolve_to_exact_stocked_row(self):
        for text in ("推荐SB-01", "推荐SKU: 2005", "想买商品编号2005"):
            with self.subTest(text=text):
                row = self.matcher.keyword_match(text)
                self.assertIs(row, self.inventory.get_product(2005))
                self.assertEqual(self.matcher.model_candidates(text), (row,))
        for text in ("推荐 DS-9999 或者 CFX-FFFFFFFF", "想买SKU 99999999的手机", "推荐TL-999的桨板"):
            with self.subTest(text=text):
                self.assertIsNone(self.matcher.keyword_match(text))
                self.assertEqual(self.matcher.model_candidates(text), ())
        variant = next(row for row in self.inventory.CATALOG
                       if row.get("edition") == "discovery" and row.get("family") and not row.get("featured"))
        self.assertIs(self.matcher.keyword_match("想买" + variant["title"]), variant)
        self.assertEqual(self.matcher.model_candidates(variant["title"]), (variant,))
        for sku in (2005.0, "2005", True, None, []):
            self.assertIsNone(self.inventory.get_product(sku))

    def test_stocked_objects_override_historical_accessory_exclusions(self):
        for noun in ("洗衣机", "头戴式耳机", "手机壳"):
            with self.subTest(noun=noun):
                row = self.matcher.keyword_match("推荐一台" + noun)
                self.assertIn(noun, row["title"])
                self.assertIs(row, self.inventory.get_product(row["id"]))
        self.assertIsNone(self.matcher.keyword_match("推荐一款桨板尾鳍"))
        self.assertIn("咖啡豆", self.matcher.keyword_match("想买咖啡豆")["title"])
        self.assertIn("洗衣机", self.matcher.keyword_match("想买保险和洗衣机")["title"])
        for title in ("手机维修工具与收纳盒", "工具 · DS-4HPBN Pry Bar and Nail Puller Set"):
            self.assertEqual(self.matcher.keyword_match("想买" + title)["title"], title)

    def test_model_candidates_come_from_the_request_and_preserve_selected_variant(self):
        self.assertEqual(self.matcher.model_candidates("想买星际跃迁飞碟"), ())
        candidates = self.matcher.model_candidates("想买 6 L 双组装保冷箱")
        self.assertTrue(any(p.get("option") == "6 L · 双组装" and "保冷箱" in p["title"] for p in candidates))
        self.assertLessEqual(len(candidates), 60)
        self.assertTrue(all(p is self.inventory.get_product(p["id"]) for p in candidates))
        row = self.inventory.get_product(2005)
        self.assertIs(self.matcher.variant_for(dict(row, title="替换的广告文案"), ""), row)
        self.assertIsNone(self.matcher.variant_for({"id": -1}, ""))

    def test_recall_obeys_budget_pack_size_and_requested_object(self):
        for question in ("推荐3 L双组装保冷箱", "想买6L双组装保冷箱，预算50元",
                         "想买蓝牙耳机的充电仓替换件", "推荐适配洗衣机的排水软管",
                         "路由器怎么设置密码", "怎么做咖啡豆推荐系统"):
            with self.subTest(question=question):
                match = self.matcher.recall_catalog(question)
                self.assertIsNone(match.direct)
                self.assertFalse(match.candidates)
        match = self.matcher.recall_catalog("推荐6升双组装保冷箱，预算70元")
        self.assertEqual(match.direct["option"], "6 L · 双组装")
        self.assertLessEqual(match.direct["price"], 70)
        headset = self.matcher.recall_catalog("给我推荐一副戴眼镜也舒服的头戴式耳机")
        self.assertIn("头戴式耳机", headset.direct["title"])

    def test_shortlist_is_bounded_unique_and_deterministic(self):
        query = "想找能站在水面上划行的装备"
        rows = self.matcher.model_candidates(query)
        self.assertIn(2001, [row["id"] for row in rows])
        self.assertLessEqual(len(rows), 8)
        self.assertEqual(len(rows), len(set(row["id"] for row in rows)))
        self.assertEqual(rows, self.matcher.model_candidates(query))

    def test_requested_object_and_qualifiers_hold_across_the_whole_shortlist(self):
        for query, expected, object_name, qualifier in (
            ("想买给笔记本散热用的单风扇支架", 796351257357, "支架", "单风扇|single.fan"),
            ("自己手冲咖啡，想买锥形滤纸", 6164, "滤纸", "锥形|cone"),
            ("上班要把饭菜分开装，推荐一个双格便当盒", 30824, "便当盒", "双室|双格|两格"),
            ("想买块软木面的瑜伽垫", 13004, "瑜伽垫", "软木|cork"),
            ("塑料砧板，预算30元", 49733698707, "砧板", "塑料|plastic"),
            ("推荐修补书脊用的布面胶带", 50005, "胶带|修补带", "书脊|修书"),
            ("想要给卡死的罐盖拧开的垫子", 50004, "垫", "开盖|罐盖"),
        ):
            with self.subTest(query=query):
                rows = self.matcher.model_candidates(query)
                self.assertIn(expected, {p["id"] for p in rows})
                for row in rows:
                    self.assertRegex(row["title"], object_name)
                    description = " ".join((row["title"], row.get("nameEn", ""), row["description"],
                                            *row.get("features", ()), *map(str, row["specs"].values())))
                    self.assertRegex(description.casefold(), qualifier)

    def test_laptop_carrier_must_prove_its_size_and_rain_protection(self):
        rain = self.matcher.model_candidates("想找雨天上班装电脑也防水的包")
        self.assertTrue(rain)
        self.assertEqual(rain[0]["id"], 50001)
        self.assertIn(660004580865, {p["id"] for p in rain})  # English name supplies rain cover and laptop fit.
        self.assertEqual(self.matcher.keyword_match("求推荐一个能在雨天背16英寸电脑的通勤双肩包")["id"], 50001)
        rolltops = self.matcher.model_candidates("雨天通勤，想给16寸笔记本买个带卷口的防雨包")
        self.assertIn(50001, {p["id"] for p in rolltops})
        self.assertNotIn(79497038175, {p["id"] for p in rolltops})  # A 24-inch firewood tote.
        for q in ("想买能在雨天装19英寸电脑的包", "我想要一个可以浸水的电脑包",
                  "想买一个盖章用的布", "想找能盖章的布"):
            with self.subTest(query=q):
                self.assertFalse(self.matcher.model_candidates(q))

    def test_groceries_match_net_contents_and_do_not_turn_into_delivery_orders(self):
        for text in ("想买袋500克黑米", "想买一斤黑米", "想买0.5kg的黑米"):
            with self.subTest(text=text):
                match = self.matcher.recall_catalog(text)
                self.assertEqual(match.direct["id"], 51002)
                self.assertTrue(all("黑米" in p["title"] for p in match.candidates))
        for text in ("想买750克的黑米", "想买500克黑米，预算0.01元", "给我点一份黑米外卖",
                     "推荐SKU 51002，净含量至少501克"):
            with self.subTest(text=text):
                self.assertFalse(self.matcher.model_candidates(text))
        self.assertEqual(self.matcher.keyword_match("想买SKU 51002，净含量500克以内")["id"], 51002)
        self.assertNotIn(51001, [p["id"] for p in self.matcher.model_candidates("我想买小米手机")])
        for text, sku in (("推荐能冲泡的酸辣红薯粉", 51010), ("买一包熬酸梅汤用的料", 51021),
                          ("想吃咸蛋黄酥", 51049)):
            self.assertEqual(self.matcher.keyword_match(text)["id"], sku, text)
        self.assertIsNone(self.matcher.keyword_match("想吃咸蛋黄酥，怎么做"))

    def test_grocery_ingredient_exclusions_and_cross_contact(self):
        self.assertFalse(self.matcher.model_candidates("想买葱香小桃酥，不要含鸡蛋的"))
        self.assertFalse(self.matcher.model_candidates("我对花生过敏，想买点心"))
        # An ordinary avoidance request can use both ingredient and allergen declarations.
        self.assertEqual(self.matcher.keyword_match("想买葱香小桃酥，不要含牛奶的")["id"], 51052)
        # The same ingredients alone cannot establish safety for a milk allergy.
        self.assertFalse(self.matcher.model_candidates("我对牛奶过敏，想买葱香小桃酥"))

    def test_membership_requires_the_requested_provider_entitlement_and_period(self):
        for text, sku in (("想开个百度网盘会员", 52110), ("想买百度网盘 超级会员 SVIP", 52110),
                          ("帮我续费 QQ 音乐会员", 52105),
                          ("开通B站大会员", 52102), ("购买QQ音乐豪华绿钻月卡", 52105)):
            with self.subTest(text=text):
                self.assertEqual(self.matcher.keyword_match(text)["id"], sku)
        for text in ("想买明日海星影城的会员月卡", "给站内账户充值100元话费", "推荐一个会员",
                     "想买有点东西年度会员", "给本站续费60天会员",
                     "想买爱奇艺星钻会员", "开通Apple Music家庭版会员", "购买QQ音乐豪华绿钻年卡",
                     "我想买百度网盘会员，预算10元"):
            with self.subTest(text=text):
                self.assertFalse(self.matcher.model_candidates(text))
        music = self.matcher.model_candidates("开通一个月的音乐会员")
        self.assertEqual({p["collection"] for p in music}, {"音乐会员"})
        self.assertFalse(any(p.get("deliveryType") == "digital" for p in
                             self.matcher.model_candidates("想买一份纸质家庭收支记账表")))
        self.assertEqual(self.matcher.keyword_match("想买家庭月度收支电子记账表")["id"], 52003)
        self.assertEqual(self.matcher.keyword_match("想买一份可下载的旅行行程预算模板")["id"], 52004)

    def test_use_case_recall_is_grounded_and_preserves_explicit_object(self):
        examples = (("想找可以隔绝办公室声音的装备", ("降噪", "隔音")),
                    ("想买一件适合跑步时听歌的东西", ("运动耳机",)),
                    ("我想选适合通勤的听歌设备", ("耳机",)))
        for text, nouns in examples:
            with self.subTest(text=text):
                match = self.matcher.recall_catalog(text)
                self.assertIsNone(match.direct)
                self.assertTrue(any(noun in p["title"] for p in match.candidates[:3] for noun in nouns))
                self.assertTrue(all(p is self.inventory.get_product(p["id"]) for p in match.candidates))
                self.assertIs(match.on_unavailable, match.candidates[0])
        quiet = self.matcher.model_candidates(examples[0][0])
        self.assertTrue(all("earwarmer" not in p.get("nameEn", "").lower() for p in quiet))
        self.assertTrue(all("运动耳机" in p["title"] for p in self.matcher.model_candidates(examples[1][0])))
        for p in self.matcher.model_candidates("想买能隔绝窗户外噪音的东西"):
            self.assertTrue(any(n in p["title"] for n in ("隔音条", "隔音窗帘", "吸音板", "隔音板", "隔音棉")))
        speakers = self.matcher.model_candidates("推荐跑步时候听歌用的音箱")
        self.assertTrue(speakers)
        self.assertTrue(all("音箱" in p["title"] for p in speakers))
