import unittest
from onliner import product_identity as identity
from onliner.catalog_lookup import attrs, resolve_products
from onliner.pricing import offer_mismatch

class SupplierDiscoveryTests(unittest.TestCase):
    def test_samsung_short_name(self):
        self.assertEqual(attrs('Samsung Tab A11 8/128GB','tablet')['base'],
                         attrs('Samsung Galaxy Tab A11 8/128GB','tablet')['base'])

    def test_factory_code_conflict(self):
        self.assertTrue(identity.conflicting_codes('SM-X130','SM-X135'))
        self.assertFalse(identity.conflicting_codes('SM-X130','sm x130'))
        self.assertFalse(identity.conflicting_codes('SM-X130','Galaxy Tab A11'))
        lookup={'title':'Galaxy Tab A11 Wi-Fi SM-X130 8GB/128GB (серебристый)'}
        self.assertEqual(offer_mismatch({'original_name':'Samsung Tab A11 8/128 silver SM-X135'},
                         'Samsung Galaxy Tab A11 8/128GB','серебристый','Планшеты',lookup),'заводской код')

    def test_redmi_models_not_interchangeable(self):
        self.assertTrue(identity.discovery_conflict('xiaomi redmi 17','Xiaomi Redmi Note 17 4G 4/128GB'))
        self.assertTrue(identity.discovery_conflict('xiaomi redmi 17','Xiaomi Redmi 17 Pro 4/128GB'))
        self.assertFalse(identity.discovery_conflict('xiaomi redmi 17','Redmi 17 4G 4/256GB'))
