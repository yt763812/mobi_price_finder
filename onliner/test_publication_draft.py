import unittest
from decimal import Decimal
from onliner.publication_draft import parse_price, final_price

class PublicationDraftTests(unittest.TestCase):
    def test_price(self):
        self.assertEqual(parse_price('2499,90'),Decimal('2499.90'))
        for invalid in ('0','-1','NaN','1.001','1e3','1 000'):
            with self.assertRaises(ValueError):parse_price(invalid)

    def test_override(self):
        item={'pricing':{'recommended_byn':'2500.00'}}
        self.assertEqual(final_price(item),Decimal('2500.00'))
        item['manager_price_byn']=Decimal('2499.90')
        self.assertEqual(final_price(item),Decimal('2499.90'))
