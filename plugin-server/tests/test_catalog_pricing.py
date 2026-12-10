import json
import sys
import unittest
from collections import defaultdict
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER))
from catalog_pricing import apply_prices


class CatalogPriceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = json.loads((SERVER / "public/shop/catalog.json").read_text())
        cls.ids = {item["id"]: item for item in cls.catalog}

    def test_all_prices_are_lower_and_repeatable_in_any_order(self):
        expected = {p["id"]: (p["price"], p.get("priceBasis")) for p in self.catalog}
        for item in self.catalog:
            price, basis = expected[item["id"]]
            if item.get("deliveryType") == "official":
                self.assertIsNone(basis)
                continue
            self.assertGreater(price, 0)
            self.assertLess(price, basis)
            self.assertAlmostEqual(price * 100, round(price * 100))
        rebuilt = apply_prices([dict(p) for p in reversed(self.catalog)])
        self.assertEqual(expected, {p["id"]: (p["price"], p.get("priceBasis")) for p in rebuilt})

    def test_membership_prices_use_discount_once_and_preserve_unpriced_offers(self):
        offers = [{"deliveryType": "official", "price": price} for price in (None, 12)]
        self.assertEqual(apply_prices(offers), [
            {"deliveryType": "official", "price": None}, {"deliveryType": "official", "price": 12},
        ])
        priced = [p.copy() for p in self.catalog if p.get("official", {}).get("priceFen")]
        self.assertEqual(len(priced), 10)
        for item in apply_prices(apply_prices(priced)):
            self.assertEqual(round(item["price"] * 100), (item["official"]["priceFen"] * 3 + 2) // 5)

    def test_comparable_units_and_variant_prices(self):
        # Comparable retail benchmarks from IKEA China and Xiaomi, normalized per unit.
        for sku, benchmark in [(5004, 4.99), (5088, 24.99), (8086, 24.99 / 5),
                               (14044, 29), (14128, 39), (2010, 59.99)]:
            self.assertLess(self.ids[sku]["price"], benchmark * 0.72)
        groups = defaultdict(list)
        for item in self.catalog:
            groups[item.get("family")].append(item)
        for group in groups.values():
            if group[0].get("pack"):
                singles = {p["size"]: p["price"] for p in group if p["pack"] == 1}
                for p in group:
                    if p["pack"] == 2:
                        self.assertLess(singles[p["size"]], p["price"])
                        self.assertLess(p["price"], singles[p["size"]] * 2)
        mouthwash = {p["option"]: p["price"] for p in groups["ABOV-BA192EFE89B4"]}
        one, six = mouthwash["1 L · 单瓶"], mouthwash["1 L · 6 瓶装"]
        self.assertTrue(one < six < one * 6)
        self.assertEqual(len({p["price"] for p in groups["ABOV-F91981BF1DF4"]}), 1)

    def test_price_uses_actual_item_not_accessory_or_importer_label(self):
        for text, low, high in [("三键 USB 光电鼠标", 7, 25), ("外接电源十口 USB", 20, 60),
                                ("台式烤面包烤箱", 45, 130), ("十二速玻璃杯搅拌机", 25, 90),
                                ("带遥控器窗口安装空调", 300, 850)]:
            item = next(p for p in self.catalog if p["title"].startswith(text))
            self.assertTrue(low <= item["price"] <= high, item["title"])
