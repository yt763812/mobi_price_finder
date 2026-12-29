import unittest
from decimal import Decimal
from unittest.mock import Mock
from retail_a1_promotions import campaign_urls,parse_campaign,collect,merge_into_baseline,INDEX

INDEX_HTML='<h1>Акции</h1><a href="/promotions/huawei">01.12.2026 Скидки Huawei</a><a href="/promotions/archive">Архив</a><a href="/catalog/phones?page=2">01.12.2026</a><a href="https://other.by/promotions/x">01.12.2026</a>'
CARD='<h1>Скидки Huawei</h1><a href="/catalog/p/test_1">219,00 руб. 109,00 руб. от 9,00 руб/мес Наушники Huawei FreeBuds 6i белый</a>'
URL='https://shop.a1.by/catalog/p/test_1'

class PromoTest(unittest.TestCase):
    def test_index_only_dated_campaigns(self):
        self.assertEqual(campaign_urls(INDEX_HTML), [INDEX+'/huawei'])
    def test_discount_full_price(self):
        rows,status=parse_campaign(CARD)
        self.assertEqual(status,'ok')
        self.assertEqual(rows[URL]['price'],Decimal('109'))
        self.assertEqual(rows[URL]['category'],'headphones')
        self.assertIsNone(rows[URL]['delivery_workdays'])
    def test_exclude_conditional_missing_discount_and_offline(self):
        for html in (CARD+'<p>При покупке смартфона</p>',CARD.replace('219,00 руб. ',''),CARD.replace('109,00','229,00'),CARD.replace('Huawei','витринный Huawei')):
            self.assertFalse(parse_campaign(html)[0])
    def test_robots_and_no_product_following(self):
        policy=Mock();policy.read.side_effect=[INDEX_HTML,CARD]
        self.assertEqual(len(collect(policy)),1)
        self.assertEqual([x.args[0] for x in policy.read.call_args_list],[INDEX,INDEX+'/huawei'])
        policy=Mock();policy.read.return_value=INDEX_HTML;policy.authorize.side_effect=PermissionError()
        self.assertEqual(collect(policy),{})
        self.assertEqual(policy.read.call_count,1)
    def test_baseline_preserved(self):
        baseline={URL:{'price':Decimal('140')}}
        policy=Mock();policy.read.side_effect=[INDEX_HTML,CARD]
        self.assertEqual(merge_into_baseline(baseline,policy),baseline)
        policy=Mock();policy.read.side_effect=PermissionError('denied')
        self.assertIs(merge_into_baseline(baseline,policy),baseline)
        self.assertEqual(policy.read.call_count,1)
