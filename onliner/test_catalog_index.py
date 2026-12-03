import unittest
from unittest.mock import patch
from onliner import catalog_lookup as cat

class DirectoryIndexTests(unittest.TestCase):
    def test_reuses_parsed_directory(self):
        products={'1':'Redmi 17 4GB/256GB (черный)','2':'Redmi 17 6GB/256GB (черный)'}
        with patch.object(cat,'attrs',wraps=cat.attrs) as parse:
            index=cat.DirectoryIndex('smartphone','Xiaomi',products)
            self.assertEqual(parse.call_count,2)
            for _ in range(3):
                result=cat.resolve_products('Мобильные телефоны','Xiaomi Redmi 17 4GB/256GB','черный','Xiaomi',products,index=index)
                self.assertEqual(result['status'],'exact')
                self.assertEqual(result['product_id'],'1')
            self.assertEqual(parse.call_count,5)

    def test_deadline(self):
        catalog=cat.Catalog(None,deadline=0)
        with self.assertRaises(TimeoutError):catalog.get('/sections')
