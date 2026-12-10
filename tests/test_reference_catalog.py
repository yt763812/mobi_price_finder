import json
import unittest
from unittest.mock import MagicMock
from reference_catalog import (Reference, tokens, mobistore_records,
                               onliner_records, persist, discover)
from onliner.catalog_lookup import Catalog


class ReferenceCatalogTests(unittest.TestCase):
    def test_generic_tokens_new_brands_and_categories(self):
        self.assertEqual(tokens('FutureBrand ZX900'),tokens('futurebrand ZX 900'))
        self.assertNotEqual(tokens('FutureBrand ZX900'),tokens('FutureBrand ZX900 Pro'))
        self.assertNotEqual(tokens('Bosch WGG244Z0'),tokens('Bosch WGG244Z1'))

    def test_unpriced_variants_and_raw_unknown_labels(self):
        rows=list(mobistore_records({'id':123,'name':'ZX900','brand_name':'FutureBrand',
            'category_name':'Стиральные машины','variants':{
                '1':{'id':1,'name':'Crystal Ice','priceNal':0},
                '2':{'id':2,'name':'Sand','priceNal':100}}}))
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0].variant_label,'Crystal Ice')
        self.assertEqual(rows[0].attributes,{'product_id':'123','variant_id':'1'})
        self.assertNotEqual(rows[0].external_id,rows[1].external_id)
        self.assertNotIn('price',rows[0].attributes)

    def test_source_namespaces_and_raw_observations(self):
        dirs=[('31','44','Холодильники','FutureBrand',{'123':'ZX900 / XL (Ice)'})]
        record=list(onliner_records(dirs))[0]
        self.assertEqual(record.source,'onliner')
        self.assertEqual(record.scope,'31/44')
        self.assertEqual(record.title,'ZX900 / XL (Ice)')
        self.assertEqual(record.variant_label,'')
        self.assertEqual(record.attributes['product_id'],'123')

    def test_directory_capture_uses_existing_validated_cache(self):
        c=Catalog(MagicMock())
        c.cache={'/sections':{'7':'Холодильники'},
                 '/sections/7/manufacturers':{'9':'Brand'},
                 '/sections/7/manufacturers/9/products':{'11':'ZX 100'},
                 '/sections/7/manufacturers/10/products':{'12':'unknown brand'}}
        self.assertEqual(list(c.reference_directories()),
                         [('7','9','Холодильники','Brand',{'11':'ZX 100'})])
        c.session.get.assert_not_called()

    def test_persistence_batched_namespaced_and_no_delete(self):
        connect=MagicMock()
        conn=connect.return_value.__enter__.return_value
        cur=conn.cursor.return_value.__enter__.return_value
        shop=[Reference('mobistore','catalog','id','Ноутбуки','Brand','New 77')]
        dirs=[('1','2','Ноутбуки','Brand',{'id':'New 77'})]
        result=persist(68,shop,dirs,connect=connect)
        self.assertEqual(result['observed'],{'mobistore':1,'onliner':1})
        sql,params=cur.executemany.call_args.args
        self.assertIn('ON CONFLICT(source,scope,external_id)',sql)
        self.assertNotIn('DELETE',sql)
        self.assertEqual([x[0] for x in params],['mobistore','onliner'])
        self.assertEqual(params[0][-2:],(68,68))
        self.assertEqual(json.loads(params[0][10]),{})

    def test_discovery_is_bounded_and_parameterized(self):
        connect=MagicMock()
        conn=connect.return_value.__enter__.return_value
        discover('ZX900',category='Стиральные машины',brand='Brand',limit=10,connect=connect)
        sql,params=conn.execute.call_args.args
        self.assertIn('tokens @> %s::text[]',sql)
        self.assertEqual(params,[['900','zx'],'стиральные машины','brand',10])
        self.assertNotIn('ZX900',sql)
        with self.assertRaises(ValueError):
            discover('ZX900',limit=1000,connect=connect)
