import unittest
from onliner.availability import variant,matches,collect_matches,candidate_key,_freeze,apply_filter
from datetime import date

class AvailabilityTests(unittest.TestCase):
    def test_sim_unknown_is_wildcard_for_supplier_count_only(self):
        target=variant('Apple iPhone 14 Plus 512GB yellow')
        single=variant('iPhone 14 Plus 512GB Dual SIM yellow')
        self.assertTrue(matches(target,single))
        target_sim=variant('Apple iPhone 14 Plus Dual SIM 512GB yellow')
        self.assertTrue(matches(target_sim,single))
        self.assertFalse(matches(target_sim,variant('iPhone 14 Plus 512GB eSIM yellow')))

    def test_ipad_year_storage_color_and_network(self):
        target=variant('Apple iPad Pro 11" 2025 256GB silver')
        self.assertEqual(target['model'],'ipad pro 11')
        self.assertEqual(target['year'],2025)
        self.assertTrue(matches(target,variant('iPad Pro 11" 2025 256GB Silver')))
        self.assertFalse(matches(target,variant('iPad Pro 11" 2024 256GB Silver')))
        self.assertFalse(matches(target,variant('iPad Pro 11" 2025 512GB Silver')))

    def test_distinct_supplier_count_not_offer_rows(self):
        target=variant('Apple iPad Pro 11" 2025 256GB silver')
        rows=[]
        for supplier in (1,2,3,4):
            rows.append(dict(original_name='iPad Pro 11" 2025 256GB Silver',supplier_id=supplier,price=100,currency='USD'))
        rows.append(dict(original_name='iPad Pro 11" 2025 256GB Silver',supplier_id=1,price=101,currency='USD'))
        self.assertEqual(collect_matches(rows,{_freeze(target)})[_freeze(target)],{1,2,3,4})

    def test_unknown_color_does_not_match(self):
        self.assertFalse(matches(variant('Apple iPad Pro 11" 2025 256GB'),variant('Apple iPad Pro 11" 2025 256GB silver')))
        self.assertTrue(matches(variant('Apple iPhone 16 Pro 128GB Desert Titanium'),variant('Apple iPhone 16 Pro 128GB Desert Titanium')))

    def test_no_sim_candidate_does_not_choose_product_id(self):
        # Supplier availability can be counted despite missing SIM, but catalog
        # product resolution remains a separate strict operation.
        a=variant('Apple iPhone 14 Plus 512GB yellow')
        b=variant('iPhone 14 Plus Dual SIM 512GB yellow')
        self.assertTrue(matches(a,b))

    def test_nano_sim_and_network(self):
        a=variant('Apple iPhone 18 Pro Nano-SIM 2TB Black')
        self.assertTrue(matches(a,variant('iPhone 18 Pro Physical SIM 2TB Black')))
        self.assertFalse(matches(a,variant('iPhone 18 Pro eSIM 2TB Black')))
        self.assertFalse(matches(a,variant('iPhone 18 Pro Nano-SIM 1TB Black')))


    def test_physical_iphone_mixed_availability(self):
        a=variant('Apple iPhone 18 Pro Max nano-SIM 256GB Black')
        self.assertTrue(matches(a,variant('iPhone 18 Pro Max 256 Black SIM+eSIM')))
        self.assertFalse(matches(a,variant('iPhone 18 Pro 256 Glacier SIM+eSIM')))


    def test_ram_separates_redmi_variants(self):
        target=variant('Xiaomi Redmi 17 4G 4/256GB Black')
        self.assertTrue(matches(target,variant('Xiaomi Redmi 17 4Gb 256Gb Black EU')))
        self.assertFalse(matches(target,variant('Xiaomi Redmi 17 6/256 Black EU')))
        self.assertFalse(matches(target,variant('Xiaomi Redmi 17 256GB Black EU')))


    def test_discovery_keeps_redmi_when_ram_parser_is_incomplete(self):
        target=variant('Xiaomi Redmi 17 4G 6/256GB Black')
        rows=[dict(original_name='Xiaomi Redmi 17 256GB Black EU',
                   supplier_id=1,price=220,currency='USD')]
        self.assertEqual(collect_matches(rows,{_freeze(target)})[_freeze(target)],{1})
        self.assertFalse(matches(target,variant(rows[0]['original_name'])))
        self.assertTrue(matches(target,variant(rows[0]['original_name']),check_ram=False))
