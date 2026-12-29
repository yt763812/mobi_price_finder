import unittest
from decimal import Decimal
from unittest.mock import Mock
from retail_a1_promotions import campaign_urls,parse_campaign,collect,merge_into_baseline,INDEX

INDEX_HTML='<h1>Акции</h1><a href="/promotions/huawei">01.12.2026 Скидки Huawei</a><a href="/promotions/archive">Архив</a><a href="/catalog/phones?page=2">01.12.2026</a><a href="https://other.by/promotions/x">01.12.2026</a>'
def tile(slug='test_1',name='Наушники Huawei FreeBuds 6i белый',old='219,00',current='109,00',extra=''):
    return f'<div data-qa="product-card"><a href="/catalog/p/{slug}"><div data-qa="price-old">{old} <span>руб</span></div><div data-qa="price-current">{current} <span>руб</span></div><div data-qa="installment">от 9,00 руб/мес</div><p data-qa="product-title">{name}</p></a>{extra}</div>'
def article(cards,terms=''):
    return '<header>Трейд-ин</header><main><h1>Скидки Huawei</h1>'+terms+cards+'</main><footer><a>Трейд-ин</a><a>Для клиентов</a></footer>'
CARD=article(tile())
URL='https://shop.a1.by/catalog/p/test_1'

class PromoTest(unittest.TestCase):
    def test_index_only_dated_campaigns(self):
        self.assertEqual(campaign_urls(INDEX_HTML), [INDEX+'/huawei'])
    def test_discount_full_price_and_footer_ignored(self):
        rows,status=parse_campaign(CARD)
        self.assertEqual(status,'ok')
        self.assertEqual(rows[URL]['price'],Decimal('109'))
        self.assertEqual(rows[URL]['old_price'],Decimal('219'))
        self.assertEqual(rows[URL]['discount_pct'],Decimal('50.2'))
        self.assertEqual(rows[URL]['category'],'headphones')
        self.assertIsNone(rows[URL]['delivery_workdays'])
    def test_actual_observed_iphone_layout(self):
        rows,status=parse_campaign(article(tile(name='Смартфон Apple iPhone 17 256GB белый',old='3 899,00',current='3 399,00')))
        self.assertEqual(rows[URL]['price'],Decimal('3399'))
        self.assertEqual(rows[URL]['old_price'],Decimal('3899'))
    def test_exclude_conditional_missing_discount_and_offline(self):
        for html in (article(tile(),'<p>При покупке смартфона</p>'),article(tile(old='')),article(tile(current='229,00')),article(tile(name='Наушники витринный Huawei')),article(tile(extra='<p>Только в магазинах</p>')),article(tile(extra='<img alt="по промокоду">')),article(tile().replace('price-current','installment'))):
            self.assertFalse(parse_campaign(html)[0])
    def test_isolated_card_condition_does_not_hide_other_card(self):
        rows,_=parse_campaign(article(tile()+tile(slug='bad',extra='<p>При покупке смартфона</p>')))
        self.assertEqual(set(rows),{URL})
    def test_duplicate_conflicting_price_excluded(self):
        self.assertFalse(parse_campaign(article(tile()+tile(current='119,00')))[0])
    def test_text_link_never_used_as_card(self):
        self.assertEqual(parse_campaign(article('<a href="/catalog/p/test_1">109,00 руб Наушники Huawei</a>'))[1],'product_cards_missing')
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
