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

    def test_analyze_is_best_effort(self):
        import psycopg
        with patch.object(database,'_connect',side_effect=psycopg.OperationalError('unavailable')):
            database.analyze_offers()
