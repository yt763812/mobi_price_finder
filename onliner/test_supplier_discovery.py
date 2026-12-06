import unittest
from onliner.product_identity import normalize_name, factory_codes, conflicting_codes
from onliner.pricing import verified_offer

class SupplierDiscoveryTests(unittest.TestCase):
    def test_samsung_short_names(self):
        self.assertEqual(normalize_name('Samsung A06 4/64 Black'),'Samsung Galaxy A06 4GB/64GB Black')
        self.assertEqual(factory_codes('Samsung Galaxy A06 4/64 Black (A065F)'),frozenset({'sma065f'}))
        self.assertTrue(conflicting_codes('Samsung Galaxy A06 SM-A065F','Samsung A06 (A066B)'))
        model='Samsung Galaxy A06 4/64GB'
        lookup={'title':'Galaxy A06 4GB/64GB (черный)'}
        self.assertTrue(verified_offer({'original_name':'Samsung A06 4/64 Black'},model,'черный','Мобильные телефоны',lookup))
        self.assertFalse(verified_offer({'original_name':'Samsung A06 4/128 Black'},model,'черный','Мобильные телефоны',lookup))

    def test_tecno_names(self):
        self.assertEqual(normalize_name('Pova 6 Neo 8/256 Black'),'Tecno Pova 6 Neo 8GB/256GB Black')
        self.assertEqual(normalize_name('Tecno Pova6 8/256 Black'),'Tecno Pova 6 8GB/256GB Black')
        model='Tecno Pova 6 8/256GB'
        lookup={'title':'Pova 6 8GB/256GB (черный)'}
        self.assertTrue(verified_offer({'original_name':'Pova 6 8/256 Black'},model,'черный','Мобильные телефоны',lookup))
        self.assertFalse(verified_offer({'original_name':'Pova 6 Neo 8/256 Black'},model,'черный','Мобильные телефоны',lookup))
