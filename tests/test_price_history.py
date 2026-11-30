import unittest

from price_history import product_identity, PERIOD_DAYS, STALE_AFTER
from product_parser import parse_product


class PriceHistoryIdentityTests(unittest.TestCase):
    def identity(self, name):
        return product_identity({"original_name": name})

    def test_region_is_ignored(self):
        a = self.identity("Apple iPhone 17 Pro Max 256GB Black USA")
        b = self.identity("Apple iPhone 17 Pro Max 256GB Black EU")
        self.assertEqual(a["key"], b["key"])
        self.assertNotIn("USA", a["name"])
        self.assertNotIn("EU", b["name"])

    def test_model_modifiers_are_part_of_identity(self):
        self.assertNotEqual(
            self.identity("Apple iPhone 17 Pro 256GB Black")["key"],
            self.identity("Apple iPhone 17 Pro Max 256GB Black")["key"],
        )

    def test_storage_and_ram_are_part_of_identity(self):
        self.assertNotEqual(
            self.identity("Samsung Galaxy S26 8GB/256GB Black")["key"],
            self.identity("Samsung Galaxy S26 12GB/256GB Black")["key"],
        )
        self.assertNotEqual(
            self.identity("Samsung Galaxy S26 12GB/256GB Black")["key"],
            self.identity("Samsung Galaxy S26 12GB/512GB Black")["key"],
        )

    def test_color_and_sim_are_part_of_identity(self):
        base = self.identity("Apple iPhone 17 Pro 256GB Black Nano-SIM")
        self.assertNotEqual(base["key"], self.identity("Apple iPhone 17 Pro 256GB White Nano-SIM")["key"])
        self.assertNotEqual(base["key"], self.identity("Apple iPhone 17 Pro 256GB Black eSIM")["key"])

    def test_parser_distinguishes_physical_and_esim_variants(self):
        self.assertEqual(parse_product("iPhone 17 Pro 256GB Nano-SIM")["sim"], "nano_sim")
        self.assertEqual(parse_product("iPhone 17 Pro 256GB eSIM")["sim"], "esim")
        self.assertEqual(parse_product("iPhone 17 Pro 256GB Nano-SIM + eSIM")["sim"], "sim_esim")

    def test_region_is_ignored_but_unknown_sim_is_not_guessed(self):
        a = self.identity("Apple iPhone 17 Pro 256GB Black")
        b = self.identity("Apple iPhone 17 Pro 256GB Black Nano-SIM")
        self.assertNotEqual(a["key"], b["key"])

    def test_bundle_accessory_does_not_change_base_identity(self):
        a = self.identity("Apple iPhone 17 Pro 256GB Black")
        b = self.identity("Apple iPhone 17 Pro 256GB Black + AirPods")
        self.assertEqual(a["key"], b["key"])

    def test_used_refurbished_and_activated_are_excluded(self):
        for suffix in ("б/у", "Refurbished", "активированный"):
            with self.subTest(suffix=suffix):
                self.assertIsNone(self.identity("Apple iPhone 17 Pro 256GB Black " + suffix))

    def test_retention_and_stale_threshold(self):
        self.assertEqual(PERIOD_DAYS["all"], None)
        self.assertEqual(STALE_AFTER.total_seconds(), 120 * 60 * 60)


if __name__ == "__main__":
    unittest.main()
