import unittest
from decimal import Decimal
from retail_external import parse_page,detail_proof,valid_product_url,days
from onliner import retail_opportunities as ro, retail_catalog_search as independent

class ExternalPilotTests(unittest.TestCase):
    def test_stox_card_and_order_days(self):
        html='<div class="pcard"><a href="/product/test">Наушники Huawei FreeBuds 6i белый</a><div class="pom_price">109.00 руб</div><div>Доставка по Минску: 1 день</div></div>'
        rows,total,recognized=parse_page('stox.by','https://stox.by/catalogs/nausniki-i-garnitury',html,'headphones')
        self.assertEqual((total,recognized,len(rows)),(1,1,1))
        row=next(iter(rows.values()))
        self.assertEqual(row['price'],Decimal('109.00'))
        self.assertEqual(row['delivery_workdays'],1)
        self.assertEqual(days('Доставка по Минску: 2-3 дней'),3)

    def test_unreliable_layout_fails(self):
        with self.assertRaises(ValueError):
            parse_page('stox.by','https://stox.by/catalogs/test','<div class="pcard"><a href="/product/test">Наушники A</a></div>','headphones')

    def test_amd_parser_not_stock_verified(self):
        html='<div class="product-thumb"><div class="title"><a href="/naushniki-i-garnitury/test/">Наушники Huawei FreeBuds 6i белый</a></div><div class="new-price">109.00</div>руб.</div>'
        rows,_,_=parse_page('www.amd.by','https://www.amd.by/naushniki-i-garnitury/',html,'headphones')
        row=next(iter(rows.values()))
        self.assertIsNone(row['delivery_workdays'])
        self.assertIsNone(detail_proof('www.amd.by',row['url'],row['original_name'],row['price'],html))

    def test_stox_detail_needs_exact_offer_and_delivery(self):
        html='''<h1>Наушники Huawei FreeBuds 6i белый</h1><script type="application/ld+json">
        {"@type":"Product","name":"Наушники Huawei FreeBuds 6i белый","url":"https://stox.by/product/test",
        "offers":{"@type":"Offer","url":"https://stox.by/product/test","price":109,"priceCurrency":"BYN","availability":"https://schema.org/InStock"}}
        </script><div><span class="product-price-bl-mini-value">109.00</span><button>В корзину</button><span>Доставка по Минску: 1 день</span></div>'''
        args=('stox.by','https://stox.by/product/test','Наушники Huawei FreeBuds 6i белый',Decimal('109'))
        self.assertTrue(detail_proof(*args,html)['ok'])
        for bad in (html.replace('InStock','BackOrder'),html.replace('109.00','110.00'),html.replace('1 день','2-3 дня'),html.replace('<button>','<button disabled>')):
            self.assertIsNone(detail_proof(*args,bad))

    def test_report_only_and_no_second_vat(self):
        row=dict(supplier_name='stox.by',external=True,source_url='https://stox.by/product/test',
                 original_name='Наушники Huawei FreeBuds 6i белый',price=109,currency='BYN',tax_status='with_vat',
                 condition_tags=[],warnings=[],delivery_workdays=1,is_fresh=True)
        self.assertIsNone(ro.ineligible_reason(row))
        self.assertEqual(ro.quote_retail(row,280,131,3,halva=3.5)['purchase_vat_added'],'0.00')
        self.assertEqual(ro.ineligible_reason(dict(row,external=False)),'unsupported_source')
        self.assertFalse(valid_product_url('stox.by','https://evil.example/product/test'))

if __name__=='__main__':unittest.main()
