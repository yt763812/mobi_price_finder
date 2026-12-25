import os
import sys
import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch, MagicMock

import onliner
from onliner import pricing, retail_stock
from onliner.test_combined_scan import sheets, offers


class RetailPolicyTests(unittest.TestCase):
    def scan(self, choices):
        connect=MagicMock()
        conn=connect.return_value.__enter__.return_value
        cursor=conn.cursor.return_value.__enter__.return_value
        cursor.__iter__.side_effect=lambda:iter(choices)
        fake_store=SimpleNamespace(connect=connect,learned_colors=lambda:[])
        report=sheets()
        with patch.dict(sys.modules,{'onliner.store':fake_store,
                        'price_history':SimpleNamespace(get_bsb_usd_sale_rate=lambda:Decimal('3'))}),              patch.object(onliner,'store',fake_store,create=True),              patch.dict(os.environ, {'SUPPLIER_DISCOVERY_INDEX':'0'}):
            pricing.annotate(report,combined=True)
        return next(row[-1] for _,lines in report for row in lines[1:] if row[2]=='пустынный титан')

    def test_regular_wins_even_when_retail_cheaper(self):
        ordinary=offers()[0]
        cheap=dict(ordinary,supplier_id=55,supplier_name='shop.a1.by',price=100)
        with patch.object(retail_stock,'check') as check:
            result=self.scan([cheap,ordinary])
        check.assert_not_called()
        self.assertEqual(result['supplier_id'],ordinary['supplier_id'])

    def test_retail_only_unknown_denied(self):
        for network in retail_stock.NETWORKS:
            retail=dict(offers()[0],supplier_name=network,price=100)
            result=self.scan([retail])
            self.assertEqual(result['status'],'no_offer')
            self.assertIn(retail_stock.UNKNOWN,result['fast_rejection_reasons'])
            self.assertEqual(result['supplier_counts']['eligible'],0)

    def test_old_snapshot_not_publishable(self):
        for network in retail_stock.NETWORKS:
            with self.assertRaises(ValueError):
                retail_stock.require_snapshot({'supplier_name':network})
        retail_stock.require_snapshot({'supplier_name':'regular'})

    def test_safe_url(self):
        self.assertTrue(retail_stock.valid_url('shop.a1.by','https://shop.a1.by/catalog/p/test'))
        for url in ('https://shop.a1.by.evil.com/catalog/p/test','http://shop.a1.by/catalog/p/test','https://evil@shop.a1.by/catalog/p/test'):
            self.assertFalse(retail_stock.valid_url('shop.a1.by',url))
