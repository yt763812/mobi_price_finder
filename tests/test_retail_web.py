"""Small fixtures reconstructed from the visible A1 product/card DOM.

MTS fixtures exercise strict positive/negative semantics; real current MTS
markup has not yet been checked live.
"""
import sys
import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from a1_catalog_dryrun import _page_choices, crawl, SECTIONS
from a1_supplier_worker import prepare_snapshot
from onliner import retail_stock
from retail_web import a1_detail, a1_offline_urls, mts_detail, mts_detail_offline, offline_label

BLACK='https://shop.a1.by/catalog/p/accessories/headphones/wireless-headphones/earphones_huawei_freebuds_6i_black_1022570'
WHITE='https://shop.a1.by/catalog/p/accessories/headphones/wireless-headphones/earphones_huawei_freebuds_6i_black_1022566'
IPHONE='https://shop.a1.by/catalog/p/phones/smartphones/apple_iphone_17_256_white_1028205'
BLACK_NAME='Наушники Huawei FreeBuds 6i черный'
IPHONE_NAME='Смартфон Apple iPhone 17 256GB белый'
UNAVAILABLE='<p class="text-xs text-secondary-light">Товар в интернет-магазине отсутствует</p>'
BUY='<button data-qa="product-card-action-to-purchase" data-button-state="add-to-cart">В корзину</button>'
DELIVERY='<p>Доставка: бесплатно</p><p>Самовывоз: бесплатно</p>'

def detail(name,sku,price,label,action):
    return f'''<html><main><h1>{name}</h1><p>Код товара {sku}</p>
      <div data-qa="purchase-block"><div data-qa="main-block">
        <span data-qa="price-old">249,00 руб</span>
        <span data-qa="price-current">{price} руб<span><a href="/conditions">{label}</a></span></span>
        <div data-qa="full-price-info"><div><p>Полная цена</p></div><div><p>4999,00 руб</p></div></div>
        {action}{DELIVERY}</div></div>
      <section><a href="{WHITE}">Другой цвет</a>{BUY}</section>
      </main></html>'''

def offer(url,name,price):
    return dict(supplier_name='shop.a1.by',source_url=url,original_name=name,price=price,currency='BYN')

def tile(url,name,offline=False):
    return f'''<div class="grid h-full row-span-3 grid-rows-subgrid">
      <div class="h-full w-full min-w-0"><a href="{url}">109,00 руб {name}</a></div>
      <div><button>В 1 клик</button>{'<p>В наличии только в офлайн магазинах А1</p>' if offline else ''}</div>
      </div>'''

class RetailHTMLTests(unittest.TestCase):
    def test_a1_offline_sibling_belongs_only_to_exact_variant(self):
        html=tile(BLACK,BLACK_NAME,True)+tile(WHITE,'Наушники Huawei FreeBuds 6i белый')
        self.assertEqual(a1_offline_urls(html),{BLACK})
        parsed,links=_page_choices(html)
        self.assertEqual(set(links),{BLACK,WHITE})
        self.assertEqual(parsed.offline_urls,{BLACK})

    def test_filter_counts_unavailable_for_coverage_but_excludes_price(self):
        html='<script type="application/ld+json">{"@type":"ItemList","numberOfItems":2}</script>'+tile(BLACK,BLACK_NAME,True)+tile(WHITE,'Наушники Huawei FreeBuds 6i белый')
        with patch('a1_catalog_dryrun.fetch',return_value=html):
            result=crawl('headphones_wireless',10,1,0)
        self.assertEqual(result['found'],2)
        self.assertEqual(result['offline_only'],1)
        self.assertFalse(result['issues'])
        # Include six other coherent snapshots; duplicate contradictory URL
        # across sections must not turn an offline item back into a price.
        other={'found':1,'expected_items':1,'issues':[],'products':[dict(url=BLACK,price_byn='109.00',text=BLACK_NAME)]}
        snap=prepare_snapshot(dict.fromkeys(SECTIONS,other)|{'headphones_wireless':result})
        self.assertTrue(snap['ready_to_commit'])
        self.assertNotIn(BLACK,snap['selected'])
        self.assertIn(WHITE,snap['selected'])

    def test_a1_absent_even_with_recommendation_buy_and_delivery_banner(self):
        item=offer(BLACK,BLACK_NAME,'109')
        html=detail(BLACK_NAME,'1022570','109,00','для клиентов A1',UNAVAILABLE)
        self.assertEqual(retail_stock.evaluate(item,a1_detail(html,item))['reason'],retail_stock.OFFLINE)

    def test_a1_online_exact_product_and_public_price(self):
        item=offer(IPHONE,IPHONE_NAME,'3399')
        html=detail(IPHONE_NAME,'1028205','3 399,00','со скидкой для всех',BUY)
        self.assertTrue(retail_stock.evaluate(item,a1_detail(html,item))['ok'])
        for bad in (html.replace('1028205','1028206'),html.replace(IPHONE_NAME,'Другой телефон'),
                    html.replace(BUY,BUY.replace('<button','<button disabled')),
                    html.replace(BUY,''),html.replace(DELIVERY,'')):
            self.assertEqual(retail_stock.evaluate(item,a1_detail(bad,item))['reason'],retail_stock.UNKNOWN)
        conditional=html.replace('со скидкой для всех','для клиентов A1')
        self.assertEqual(retail_stock.evaluate(item,a1_detail(conditional,item))['reason'],retail_stock.CONDITIONAL)
        changed=html.replace('3 399,00','3 499,00')
        self.assertEqual(retail_stock.evaluate(item,a1_detail(changed,item))['reason'],retail_stock.CONDITIONAL)

    def test_only_explicit_mts_offline_and_online_in_exact_product_area(self):
        url='https://shop.mts.by/phones/samsung/samsung-galaxy-a57/'
        name='Смартфон Samsung Galaxy A57'
        item=dict(supplier_name='shop.mts.by',source_url=url,original_name=name,price='1219',currency='BYN')
        head=f'<h1>{name}</h1><div>Код товара: 00100</div><section>Единый платеж 1219 BYN</section>'
        html=f'<main><div>{head}<p>В наличии в интернет-магазине</p><p>Доставка по Минску</p><button>Купить</button></div></main>'
        # Existing MTS exact detail price parser is mocked here: local runtime
        # has no bs4 package, its production dependency is in requirements.txt.
        fake=SimpleNamespace(detail_offer=lambda *args:('00100',Decimal('1219'),None))
        with patch.dict(sys.modules,{'scrapers.mts_modern':fake}):
            self.assertTrue(retail_stock.evaluate(item,mts_detail(html,item))['ok'])
            for bad in (html.replace('В наличии в интернет-магазине','В наличии'),html.replace('по Минску','по Гродно'),
                        html.replace('<button>','<button disabled>'),html.replace('00100','')):
                self.assertFalse(retail_stock.evaluate(item,mts_detail(bad,item))['ok'])
            self.assertFalse(retail_stock.evaluate(item,mts_detail(html.replace('1219 BYN','1219 BYN для абонентов МТС'),item))['ok'])
            offline=html.replace('В наличии в интернет-магазине','Нет в наличии')
            self.assertTrue(mts_detail_offline(offline,name,url))
            self.assertEqual(retail_stock.evaluate(item,mts_detail(offline,item))['reason'],retail_stock.OFFLINE)
            other=f'<main><div>{head}</div><section><a href="/phones/samsung/other/">Other</a><p>Нет в наличии</p></section></main>'
            self.assertFalse(mts_detail_offline(other,name,url))
        self.assertFalse(offline_label('Под заказ'))
        self.assertFalse(offline_label('В наличии'))

if __name__=='__main__':unittest.main()
