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

    def test_inventory_threshold_and_unrestricted_price(self):
        for net in retail_stock.NETWORKS:
            url='https://'+net+('/catalog/p/test' if net=='shop.a1.by' else '/audio/test/')
            item=dict(supplier_name=net,source_url=url,price='109.00',currency='BYN')
            minsk=lambda address,**kw:dict(city='Минск',address=address,available=True,**kw)
            record=dict(network=net,url=url,complete=True,unrestricted_price=True,currency='BYN',price='109.00',
                        stores=[minsk('ул. Первая, 1'),minsk('ул. Вторая, 2')])
            def assess(stores=None,**changes):
                return retail_stock.evaluate(item,dict(record,**changes,**({'stores':stores} if stores is not None else {})))
            self.assertTrue(assess()['ok'])
            self.assertEqual(assess([minsk('ул. Первая, 1')])['reason'],retail_stock.ONE)
            self.assertEqual(assess([dict(city='Гродно',address='ул. Третья, 3',available=True)])['reason'],retail_stock.ZERO)
            self.assertEqual(assess([minsk('ул. Первая, 1'),minsk('ул. Первая 1')])['reason'],retail_stock.ONE)
            self.assertEqual(assess([minsk('ул. Первая, 1',display=True),minsk('ул. Вторая, 2')])['reason'],retail_stock.ONE)
            self.assertEqual(assess([minsk('ул. Первая, 1',quantity=1),minsk('ул. Вторая, 2')])['reason'],retail_stock.ONE)
            self.assertEqual(assess(complete=False)['reason'],retail_stock.UNKNOWN)
            self.assertEqual(assess(url='https://'+net+'/other')['reason'],retail_stock.UNKNOWN)
            self.assertEqual(assess(unrestricted_price=False)['reason'],retail_stock.CONDITIONAL)
            self.assertEqual(assess(price='119')['reason'],retail_stock.CONDITIONAL)
            quote=dict(supplier_name=net,currency='BYN',raw='109.00',retail_stock=assess())
            retail_stock.require_snapshot(quote)
            with patch.object(retail_stock,'read_live',return_value=record):
                retail_stock.require_live(item,quote)
            with patch.object(retail_stock,'read_live',return_value=dict(record,stores=[record['stores'][0]])):
                with self.assertRaisesRegex(ValueError,'один магазин'):
                    retail_stock.require_live(item,quote)

    def test_retail_can_be_chosen_only_with_valid_evidence(self):
        url='https://shop.a1.by/catalog/p/test'
        item=dict(offers()[0],supplier_name='shop.a1.by',price='109',currency='BYN',source_url=url)
        data=dict(network='shop.a1.by',url=url,complete=True,unrestricted_price=True,currency='BYN',price='109',
                  stores=[dict(city='Минск',address='ул. Первая, 1',available=True),dict(city='Минск',address='ул. Вторая, 2',available=True)])
        with patch.object(retail_stock,'read_live',return_value=data):
            q=self.scan([item])
        self.assertEqual(q['status'],'ok')
        self.assertEqual(q['supplier_name'],'shop.a1.by')
        retail_stock.require_snapshot(q)
