import unittest
from catalog_fact_candidates import extract


class CatalogTechnicalTests(unittest.TestCase):
    def test_cross_category_codes_and_units(self):
        codes,fields=extract('Bosch WGG244F0BY 9 kg 230 V','','Стиральные машины')
        self.assertIn('WGG244F0BY',codes)
        self.assertEqual(fields['mass_kg'],['9'])
        self.assertEqual(fields['voltage_v'],['230'])

    def test_codes_do_not_turn_capacities_into_model_codes(self):
        codes,fields=extract('Samsung Galaxy Tab SM-X130 4/64GB 128GB Wi-Fi','','Планшеты')
        self.assertIn('SM-X130',codes)
        self.assertNotIn('128GB',codes)
        self.assertNotIn('64GB',codes)
        self.assertNotIn('4/64GB',codes)
        self.assertEqual(fields['connectivity'],'Wi-Fi')

    def test_labelled_code_and_multiple_measurements_preserved(self):
        codes,fields=extract('Example art model: abc123 20 W 40 W','','Unknown category')
        self.assertIn('ABC123',codes)
        self.assertEqual(fields['power_w'],['20','40'])
