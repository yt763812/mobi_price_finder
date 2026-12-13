import os
import unittest
from unittest.mock import MagicMock, patch

import bot
import database


class SearchPerformanceTests(unittest.TestCase):
    def test_iphone_discovery_uses_indexable_names_and_supplier_context(self):
        conn=MagicMock()
        cur=conn.__enter__.return_value.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value=[]
        with patch.object(database,'_connect',return_value=conn):
            database.search_offers(iphone_model='iPhone 16 Pro',apple_supplier_ids=[7])
        sql,params=cur.execute.call_args.args
        self.assertIn('o.model ILIKE',sql)
        self.assertIn('o.supplier_id = ANY(%s)',sql)
        self.assertEqual(params,['iPhone 16 Pro','%iphone%','%айфон%','%16%',[7]])
        self.assertIn('validity_hours',sql)

    def test_iphone_query_keeps_strict_variant_checks_and_context(self):
        rows=[dict(original_name='iPhone 16 Pro 256GB Black',supplier_id=1),
              dict(original_name='Айфон 16 Pro 256GB Black',supplier_id=2),
              dict(original_name='16 Pro 256GB Black',supplier_id=7),
              dict(original_name='16 Pro 256GB Black',supplier_id=8),
              dict(original_name='iPhone 16 Pro 512GB Black',supplier_id=1),
              dict(original_name='iPhone 16 Pro Max 256GB Black',supplier_id=1),
              dict(original_name='Чехол iPhone 16 Pro 256GB Black',supplier_id=1)]
        with patch.dict(os.environ,{'APPLE_ONLY_SUPPLIER_IDS':'7'}), \
             patch.object(bot,'search_offers',return_value=rows) as search:
            category,diagonal,matches=bot._find_search_matches('16 Pro 256GB Black')
        search.assert_called_once_with(iphone_model='iPhone 16 Pro',apple_supplier_ids=[7])
        self.assertEqual([o['supplier_id'] for o in matches],[1,2,7])

    def test_unknown_query_rejects_unrelated_rows_before_parser(self):
        requested={'model':None,'family':None,'product_role':'device'}
        with patch.object(bot,'parse_product') as parse:
            self.assertFalse(bot._offer_matches('Bosch холодильник',requested,
                             {'original_name':'Samsung телевизор'}))
            parse.assert_not_called()

    def test_bare_catalog_family_search_includes_numbered_members(self):
        names=['Apple iPad Air 11 M5 256GB Blue',
               'Apple iPad Air 13 M4 512GB Silver',
               'iPad Air 11 2025 128GB',
               'Apple iPad Pro 11 M5 256GB',
               'Apple iPad mini 7 128GB',
               'Чехол для iPad Air 11',
               'Apple MacBook Air 13 M4 256GB']
        rows=[dict(original_name=n,supplier_id=1) for n in names]
        with patch.object(bot,'search_offers',return_value=rows) as search:
            _,_,matches=bot._find_search_matches('iPad Air')
        search.assert_called_once_with('ipad')
        self.assertEqual([o['original_name'] for o in matches],names[:3])
        with patch.object(bot,'search_offers',return_value=rows):
            _,_,matches=bot._find_search_matches('Apple iPad Air')
        self.assertEqual([o['original_name'] for o in matches],names[:3])

    def test_numbered_catalog_model_stays_specific(self):
        rows=[dict(original_name=n,supplier_id=1) for n in
              ['Apple iPad Air 11 256GB','Apple iPad Air 13 256GB']]
        with patch.object(bot,'search_offers',return_value=rows):
            _,_,matches=bot._find_search_matches('iPad Air 11')
        self.assertEqual(matches,rows[:1])

    def test_family_discovery_never_ignores_explicit_query_qualifiers(self):
        from product_parser import parse_product
        for query in ('iPad Air 2025','iPad Air 256GB','iPad Air Blue'):
            requested=parse_product(query)
            original='iPad Air 13 2026 512GB Silver'
            self.assertFalse(bot._catalog_family_search_matches(query,requested,
                             parse_product(original),original))

    def test_analyze_is_best_effort(self):
        import psycopg
        with patch.object(database,'_connect',side_effect=psycopg.OperationalError('unavailable')):
            database.analyze_offers()
