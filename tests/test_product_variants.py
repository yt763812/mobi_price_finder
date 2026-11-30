import unittest

from product_parser import parse_product


class ModelVariantMatchingTest(unittest.TestCase):
    def assert_distinct_models(self, requested, offered):
        requested_model = parse_product(requested)["model"]
        offered_model = parse_product(offered)["model"]
        self.assertIsNotNone(requested_model, requested)
        self.assertIsNotNone(offered_model, offered)
        self.assertNotEqual(requested_model.casefold(), offered_model.casefold())

    def test_huawei_watch_fit_pro_is_not_base_fit(self):
        requested = parse_product("HUAWEI Watch Fit 5 Pro")
        offered = parse_product("HUAWEI WATCH FIT 5")
        self.assertEqual(requested["model"], "watch fit 5 pro")
        self.assertEqual(offered["model"], "watch fit 5")
        self.assertNotEqual(requested["model"], offered["model"])

    def test_iphone_pro_and_pro_max_are_distinct(self):
        self.assert_distinct_models("iPhone 17 Pro", "iPhone 17")
        self.assert_distinct_models("iPhone 17 Pro Max", "iPhone 17 Pro")
        self.assert_distinct_models("iPhone 17 Plus", "iPhone 17")

    def test_samsung_ultra_is_not_base_model(self):
        self.assert_distinct_models("Samsung Galaxy S26 Ultra", "Samsung Galaxy S26")

    def test_exact_same_variant_still_matches(self):
        self.assertEqual(
            parse_product("Huawei Watch Fit 5 Pro")["model"],
            parse_product("HUAWEI WATCH FIT 5 PRO")["model"],
        )


if __name__ == "__main__":
    unittest.main()
