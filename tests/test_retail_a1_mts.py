import unittest
from datetime import datetime,timezone
from decimal import Decimal
from unittest.mock import patch,Mock
from retail_a1_partial import parse,collect
from retail_mts_feed import prepare
from onliner import retail_opportunities as ro

class A1MtsTests(unittest.TestCase):
    def test_a1_price_only_first_page(self):
        html='<a href="/catalog/p/test_1">109,00 руб. Наушники Huawei FreeBuds 6i белый</a><a href="?page=2">2</a>'
        rows,total,_=parse(html,'headphones_wireless')
        self.assertEqual(total,1)
        self.assertEqual(rows['https://shop.a1.by/catalog/p/test_1']['price'],Decimal('109'))
        self.assertEqual(rows['https://shop.a1.by/catalog/p/test_1']['original_name'],'Наушники Huawei FreeBuds 6i белый')
        self.assertIsNone(rows['https://shop.a1.by/catalog/p/test_1']['delivery_workdays'])
        policy=Mock()
        policy.read.return_value=html
        collect(policy)
        self.assertEqual(policy.read.call_count,7)
        self.assertTrue(all('?' not in x.args[0] for x in policy.read.call_args_list))

    def test_a1_policy_denial_stops(self):
        policy=Mock()
        policy.read.side_effect=PermissionError()
        with self.assertRaises(PermissionError):collect(policy)
        self.assertEqual(policy.read.call_count,1)

    def test_mts_feed_fresh_and_vat(self):
        now=datetime(2026,12,29,tzinfo=timezone.utc)
        data=('name;price;currency;url;category;delivery_workdays;observed_at;vat_included;available\n'
              'Наушники Huawei FreeBuds 6i белый;109;BYN;https://shop.mts.by/gadgets/headphones/test/;headphones;;2026-12-29T00:00:00Z;true;true').encode()
        row=next(iter(prepare(data,now).values()))
        self.assertEqual(row['price'],Decimal('109'))
        self.assertIsNone(row['delivery_workdays'])
        for bad in (data.replace(b'2026-12-29',b'2026-12-28'),data.replace(b';true;true',b';false;true'),data.replace(b'shop.mts.by',b'other.by')):
            with self.assertRaises(ValueError):prepare(bad,now)

    def test_potential_unknown_delivery_external_only(self):
        row=dict(supplier_name='shop.a1.by',external=True,source_url='https://shop.a1.by/catalog/p/test_1',
                 original_name='Наушники Huawei FreeBuds 6i белый',price=109,currency='BYN',tax_status='with_vat',
                 condition_tags=[],warnings=[],delivery_workdays=None,is_fresh=True)
        self.assertIsNone(ro.ineligible_reason(row))
        self.assertTrue(ro.quote_retail(row,280,131,3,halva=3.5)['profitable'])
        self.assertIsNone(row['delivery_workdays'])
        self.assertEqual(ro.ineligible_reason(dict(row,external=False)),'delivery_unconfigured')

if __name__=='__main__':unittest.main()
