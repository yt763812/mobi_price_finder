import os
import unittest
from unittest.mock import MagicMock, patch

from onliner.mobistore_api import _positive_price, collect_catalog, product_rows, deduplicate_rows


class MobiStoreApiTests(unittest.TestCase):
    def test_duplicate_prices_keep_minimum_in_either_order(self):
        a = ["Очки", "Meta Ray-Ban RW4012", "серый/черный", 1370.0, "variantId=1", "now"]
        b = ["Очки", "Meta Ray-Ban RW4012", "серый/черный", 1410.0, "variantId=2", "now"]
        other = ["Очки", "Meta Ray-Ban RW4012", "белый", 1500.0, "variantId=3", "now"]
        for rows in ([a,b,other], [b,a,other]):
            with self.assertLogs("onliner.mobistore_api", level="WARNING") as logs:
                result, duplicates, conflicts = deduplicate_rows(rows)
            self.assertEqual(result, [a,other])
            self.assertEqual((duplicates, conflicts), (1,1))
            self.assertIn("variantId=1", logs.output[0])
            self.assertIn("variantId=2", logs.output[0])

    def test_same_price_duplicate_is_not_conflict(self):
        a = ["Очки", "Model", "черный", 100.0, "variantId=1", "now"]
        self.assertEqual(deduplicate_rows([a,a]), ([a],1,0))

    def test_cash_price_only_and_unpriced_variants_are_skipped(self):
        product = {
            "id": "10", "name": "OnePlus 15T 12/256GB",
            "category_name": "Мобильные телефоны", "brand_name": "OnePlus",
            "variants": {
                "1": {"id": "1", "productId": "10", "name": "белый",
                      "priceNal": "2360.00", "priceBeznal": "2997.00"},
                "2": {"id": "2", "productId": "10", "name": "черный",
                      "priceNal": "0.00", "priceBeznal": "2997.00"},
                "3": {"id": "3", "productId": "10", "name": "синий",
                      "priceNal": None, "priceBeznal": "2997.00"},
            },
        }
        rows, priced, skipped = product_rows(product, "2026-11-29 12:00")
        self.assertEqual(priced, 1)
        self.assertEqual(skipped, 2)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][2], "белый")
        self.assertEqual(rows[0][3], 2360.0)
        self.assertIn("priceNal", rows[0][4])

    def test_missing_brand_is_added_but_xiaomi_subbrand_is_preserved(self):
        base = {"id": "1", "category_name": "Мобильные телефоны",
                "variants": {"1": {"id": "1", "productId": "1",
                                    "name": "", "priceNal": "10.00"}}}
        apple = dict(base, name="iPhone Duo", brand_name="Apple")
        amazfit = dict(base, name="Amazfit Active", brand_name="Xiaomi")
        self.assertEqual(product_rows(apple, "now")[0][0][1], "Apple iPhone Duo")
        self.assertEqual(product_rows(amazfit, "now")[0][0][1], "Amazfit Active")

    def test_non_positive_or_invalid_prices_are_unavailable(self):
        self.assertIsNone(_positive_price("0.00"))
        self.assertIsNone(_positive_price(None))
        self.assertIsNone(_positive_price("not-a-price"))
        self.assertIsNone(_positive_price("-12.50"))
        self.assertEqual(_positive_price("12,50"), 12.5)

    @patch.dict(os.environ, {"MOBISTORE_API_KEY": "test-key"})
    @patch("onliner.mobistore_api.requests.Session")
    def test_all_pages_are_loaded_and_legacy_contract_is_returned(self, session_factory):
        first = {
            "pagination": {"page": "1", "count": "1", "pages_count": 2, "producs_count": "2"},
            "products": {"10": {"id": "10", "name": "Apple iPhone Duo",
                "category_name": "Мобильные телефоны", "brand_name": "Apple",
                "variants": {"100": {"id": "100", "productId": "10",
                    "name": "серебристый", "priceNal": "100.00", "priceBeznal": "120.00"}}}},
        }
        second = {
            "pagination": {"page": "2", "count": "1", "pages_count": 2, "producs_count": "2"},
            "products": {"20": {"id": "20", "name": "Sony Xperia",
                "category_name": "Мобильные телефоны", "brand_name": "Sony",
                "variants": {"200": {"id": "200", "productId": "20",
                    "name": "черный", "priceNal": "200.00", "priceBeznal": "240.00"}}}},
        }
        session = MagicMock()
        session.get.side_effect = [
            MagicMock(status_code=200, json=MagicMock(return_value=first)),
            MagicMock(status_code=200, json=MagicMock(return_value=second)),
        ]
        session_factory.return_value.__enter__.return_value = session
        result = collect_catalog(count=1)
        self.assertEqual(result["products_discovered"], 2)
        self.assertEqual(result["products_priced"], 2)
        self.assertEqual(result["products_processed"], 2)
        self.assertEqual(len(result["rows"]), 2)
        self.assertEqual(session.get.call_count, 2)
        self.assertEqual(session.get.call_args_list[1].kwargs["params"]["page"], 2)
        self.assertEqual(result["source"], "mobistore_rest_api")


if __name__ == "__main__":
    unittest.main()