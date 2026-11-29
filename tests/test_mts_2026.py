import unittest
from mts_full_store import partition_detail_issues
from decimal import Decimal
from scrapers.mts_modern import discover_cards, detail_offer
from scrapers.mts_store_catalog_v4 import crawl_mts_catalog, discover_catalogue_preorders

BASE = 'https://shop.mts.by/phones/'
NAME = 'Смартфон Samsung Galaxy A57 (A576) 8/256GB серый'
LINK = '/phones/samsung/samsung-galaxy-a57-8-256gb-a576-gray/'
CATALOG = f'''<html><main><div class="goods-container"><div class="tile">
 <a href="{LINK}">{NAME}</a>
 <span>от 56.48 BYN/мес.</span><span>от 1219 BYN</span>
 <span>1899 BYN -35%</span><button>Купить</button>
 </div></div></main></html>'''
DETAIL = f'''<html><main><h1>{NAME}</h1><div>Код товара: 00-00010065</div>
 <section><div><b>Единый платеж</b></div><div><span>1219 BYN</span></div></section>
 <section>Настроить оплату частями 56.48 BYN/мес.</section></main></html>'''

class FakeFetcher:
    def get(self, url):
        if url == BASE: return CATALOG
        if url.endswith('gray/'): return DETAIL
        raise AssertionError(url)


class FullStore404PolicyTests(unittest.TestCase):
    def test_two_stale_detail_404s_allowed_for_147_card_category(self):
        issues = [
            ('SKU-X', 'detail HTTP/parse failure: HTTPError: HTTP Error 404: Not Found'),
            ('SKU-Y', 'detail HTTP/parse failure: HTTPError: HTTP Error 404: Not Found'),
        ]
        missing, blocking = partition_detail_issues(issues, 147)
        self.assertEqual(len(missing), 2)
        self.assertEqual(blocking, [])

    def test_non_404_issue_still_blocks_even_with_404_allowance(self):
        issues = [
            ('SKU-X', 'detail HTTP/parse failure: HTTPError: HTTP Error 404: Not Found'),
            ('SKU-Y', 'detail HTTP/parse failure: HTTPError: HTTP Error 404: Not Found'),
            ('SKU-Z', 'detail HTTP/parse failure: URLError: timed out'),
        ]
        missing, blocking = partition_detail_issues(issues, 147)
        self.assertEqual(len(missing), 2)
        self.assertEqual(len(blocking), 1)

    def test_fourth_404_exceeds_capped_allowance(self):
        issues = [
            (f'SKU-{i}', 'detail HTTP/parse failure: HTTPError: HTTP Error 404: Not Found')
            for i in range(4)
        ]
        missing, blocking = partition_detail_issues(issues, 350)
        self.assertEqual(missing, [])
        self.assertEqual(len(blocking), 4)


class ModernTests(unittest.TestCase):
    def test_catalog_finds_product_not_nav(self):
        result = discover_cards(CATALOG,BASE)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0].name,NAME)
    def test_home_goods_catalog_item_without_buy_button_is_discovered(self):
        home = 'https://shop.mts.by/for-home/?page=17'
        product = 'https://shop.mts.by/for-home/for-kitchen/elektrochaynik-bosch-twk7l461/'
        html = f'''<html><main><div class="catalog__list">
          <div class="catalog__item">
            <div class="catalog__top">Под заказ</div>
            <a class="catalog__img" href="{product}"
               aria-label="Электрочайник Bosch TWK7L461"></a>
            <div class="catalog__descr">
              <a class="catalog__title" href="{product}">
                Электрочайник Bosch TWK7L461
              </a>
            </div>
            <div class="catalog__price">от 11.27 BYN /мес. +2 от 209 BYN</div>
          </div>
        </div></main></html>'''
        result = discover_cards(html, home)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].url, product)
        self.assertEqual(result[0].name, 'Электрочайник Bosch TWK7L461')

    def test_catalog_structural_fallback_without_button_or_card_class(self):
        changed_markup = f'''<html><main><div class="new-tile">
          <a href="{LINK}">{NAME}</a>
          <span>1219 BYN</span>
          <a class="purchase-action" href="#">В корзину</a>
        </div></main></html>'''
        result = discover_cards(changed_markup, BASE)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].name, NAME)


    def test_preorder_detector_handles_nested_changed_cta_and_duplicate_links(self):
        preorder_html = f'''<html><main><section class="new-product-card">
          <a href="{LINK}"><img src="/image.jpg" alt="{NAME}"></a>
          <a href="{LINK}"><strong>{NAME}</strong></a>
          <div class="availability"><button aria-label="Оформить предзаказ">
            <span>Оформить предзаказ</span>
          </button></div>
          <span>1219 BYN</span>
        </section></main></html>'''
        found = discover_catalogue_preorders(preorder_html, BASE)
        self.assertEqual(set(found), {'https://shop.mts.by' + LINK})

    def test_home_catalogue_continues_after_preorder_only_page(self):
        home = 'https://shop.mts.by/for-home/'
        p1 = 'https://shop.mts.by/for-home/brand/home-device-one/'
        p2 = 'https://shop.mts.by/for-home/brand/home-device-preorder/'
        p3 = 'https://shop.mts.by/for-home/brand/home-device-three/'
        names = {
            p1: 'Устройство для дома модель One',
            p2: 'Устройство для дома модель Preorder',
            p3: 'Устройство для дома модель Three',
        }

        def listing(url, name, link, cta='Купить'):
            return f'''<html><main><div class="product-tile">
              <a href="{link}">{name}</a><span>100 BYN</span>
              <button>{cta}</button>
            </div></main></html>'''

        page1 = f'''<html><main><div>Показано 1–12 из 36</div>
          <div class="product-tile"><a href="{p1}">{names[p1]}</a>
          <span>100 BYN</span><button>Купить</button></div>
          <a href="?page=2">2</a></main></html>'''
        page2 = f'''<html><main><section class="new-card">
          <a href="{p2}">{names[p2]}</a><span>100 BYN</span>
          <button aria-label="Оформить предзаказ"><span>Оформить предзаказ</span></button>
          </section></main></html>'''
        page3 = listing(home, names[p3], p3)
        details = {
            p1: f'''<html><main><h1>{names[p1]}</h1><div>Код товара: SKU-ONE</div>
              <section><b>Единый платеж</b><span>100 BYN</span></section></main></html>''',
            p3: f'''<html><main><h1>{names[p3]}</h1><div>Код товара: SKU-THREE</div>
              <section><b>Единый платеж</b><span>100 BYN</span></section></main></html>''',
        }

        class HomeFetcher:
            def get(self, url):
                if url == home:
                    return page1
                if url == home + '?page=2':
                    return page2
                if url == home + '?page=3':
                    return page3
                if url in details:
                    return details[url]
                raise AssertionError(f'Unexpected URL: {url}')

        result = crawl_mts_catalog(HomeFetcher(), home, 'home_all', max_pages=5)
        self.assertEqual(result.pages, 3)
        self.assertEqual(result.cards, 3)
        self.assertEqual(result.preorder_skipped, 1)
        self.assertFalse(result.incomplete)
        self.assertFalse(result.issues)
        self.assertEqual(len(result.products), 2)


    def test_unparsed_linked_page_does_not_stop_later_catalogue_pages(self):
        home = 'https://shop.mts.by/for-home/'
        name_one = 'Умный домашний прибор модель One'
        name_three = 'Умный домашний прибор модель Three'
        url_one = home + 'brand/device-one/'
        url_three = home + 'brand/device-three/'

        def card(name, url):
            return f'''<section class="new-tile">
              <a href="{url}">{name}</a><span>100 BYN</span>
              <button>Купить</button></section>'''

        page1 = f'''<html><main><div>Показано 1–12 из 36</div>
          {card(name_one, url_one)}
          <a href="?page=2">2</a><a href="?page=3">3</a></main></html>'''
        # Simulate a large HTTP-200 response with pagination but no card markup.
        page2 = f'''<html><main><div class="catalogue-shell">
          <div class="empty-content">Каталог загружается</div>
          <a href="?page=2">2</a><a href="?page=3">3</a>
          </div></main></html>'''
        page3 = f'''<html><main>{card(name_three, url_three)}
          <a href="?page=2">2</a><a href="?page=3">3</a></main></html>'''
        detail_one = f'''<html><main><h1>{name_one}</h1><div>Код товара: SKU-ONE</div>
          <section><b>Единый платеж</b><span>100 BYN</span></section></main></html>'''
        detail_three = f'''<html><main><h1>{name_three}</h1><div>Код товара: SKU-THREE</div>
          <section><b>Единый платеж</b><span>100 BYN</span></section></main></html>'''

        class BrokenPageFetcher:
            def __init__(self):
                self.calls = []
            def get(self, url):
                self.calls.append(url)
                if url == home: return page1
                if url == home + '?page=2': return page2
                if url == home + '?page=3': return page3
                if url == url_one: return detail_one
                if url == url_three: return detail_three
                raise AssertionError(f'Unexpected URL: {url}')

        fetcher = BrokenPageFetcher()
        result = crawl_mts_catalog(fetcher, home, 'home_all', max_pages=5)
        self.assertIn(home + '?page=3', fetcher.calls)
        self.assertEqual(result.pages, 2)  # pages 1 and 3 contained recognised products
        self.assertEqual(result.cards, 2)
        self.assertEqual(len(result.products), 2)
        self.assertTrue(result.incomplete)  # page 2 remains an explicit coverage gap
        self.assertTrue(any('page 2 returned no recognised products' in item
                            for item in result.pagination_anomalies))

    def test_single_payment_only(self):
        sku, amount, issue = detail_offer(DETAIL,BASE+LINK.lstrip('/'),NAME)
        self.assertIsNone(issue)
        self.assertEqual(sku,'00-00010065')
        self.assertEqual(amount,Decimal('1219'))
    def test_no_monthly_price_instead(self):
        bad = DETAIL.replace('<div><span>1219 BYN</span></div>', '<div><span>56.48 BYN/мес.</span></div>')
        self.assertIsNotNone(detail_offer(bad, BASE,NAME)[2])
    def test_crawl_modern(self):
        result = crawl_mts_catalog(FakeFetcher(), BASE, 'smartphones',max_pages=1)
        self.assertEqual(len(result.products),1)
        self.assertFalse(result.issues)
        self.assertEqual(result.products[0].price,Decimal('1219'))

if __name__ == '__main__': unittest.main()
