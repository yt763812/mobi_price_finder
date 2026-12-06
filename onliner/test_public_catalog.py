import unittest
from unittest.mock import patch
from onliner.public_catalog import public_products,diagnose

class PublicCatalogTests(unittest.TestCase):
    def test_requires_full_title_and_numeric_id(self):
        self.assertEqual(public_products({'products':[{'id':123,'full_name':'Apple iPhone 11 64GB (черный)'},{'id':124,'name':'iPhone 11'}]}),{'123':'Apple iPhone 11 64GB (черный)'})
    def test_public_match_does_not_promote_b2b(self):
        lookup={'status':'not_found','manufacturer_name':'Apple'}
        with patch('onliner.public_catalog.cat.resolve_products',return_value={'status':'exact','product_id':'123','title':'iPhone 11'}):
            result=diagnose('Мобильные телефоны','Apple iPhone 11 64GB','черный',lookup,{'123':'iPhone 11'})
        self.assertEqual(result['status'],'public_exact')
        self.assertEqual(lookup['status'],'not_found')
