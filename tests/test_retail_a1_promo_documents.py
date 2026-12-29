import unittest
from decimal import Decimal
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from retail_a1_promo_documents import document_urls,parse_table,Probe,document_policy

DOC='https://static.a1.by/documents/6ac588d7-e75b-4d1c-8e75-300b3033f85c.pdf'
CAMPAIGN='https://shop.a1.by/promotions/iphone-so-skidkoj-v-a1'
HTML=f'<main><h1>Акция</h1><p>Размер скидки <a href="{DOC}">ссылка</a></p><p>Перечень товаров <a href="https://evil.by/documents/6ac588d7-e75b-4d1c-8e75-300b3033f85c.pdf">ссылка</a></p></main>'
HEADER='Модель Цена без акции одним платежом руб. Цена по акции одним платежом руб. Скидка руб.'

class DocumentsTest(unittest.TestCase):
    def test_only_linked_official_document(self):
        self.assertEqual(document_urls(HTML,CAMPAIGN),[DOC])
        self.assertEqual(document_urls(HTML.replace('Размер скидки','Документ'),CAMPAIGN),[])
    def test_public_apple_prices_and_wrapped_name(self):
        rows=parse_table('Apple iPhone 15 128GB   3799   2299   1500\nApple MacBook Neo 13 A18 Pro\n2026 256GB A3404   3099   2799   300',HEADER)
        self.assertEqual(rows[0]['price'],Decimal('2299'))
        self.assertEqual(rows[1]['model'],'Apple MacBook Neo 13 A18 Pro 2026 256GB A3404')
    def test_wrapped_model_above_amounts(self):
        rows=parse_table('БП наушники Apple AirPods 4 с\nактивным шумоподавлением\n    669   649   20',HEADER)
        self.assertEqual(rows[0]['model'],'БП наушники Apple AirPods 4 с активным шумоподавлением')
    def test_public_price_not_private(self):
        rows=parse_table('ТВ Samsung QE55S85HAEXPY   6 399   4 899   1 500   4 599   1 800',HEADER+' для всех для клиентов А1')
        self.assertEqual(rows[0]['price'],Decimal('4899'))
        with self.assertRaises(ValueError):parse_table('ТВ Samsung X   6399   4899   1500',HEADER+' для клиентов А1')
    def test_wrong_amount_or_unknown_header_rejected(self):
        for layout,head in [('Apple iPhone 15   3799   2299   500',HEADER),('Apple iPhone 15   3799   2299   1500','Рассрочка')]:
            with self.assertRaises(ValueError):parse_table(layout,head)
    @patch('retail_a1_promo_documents.read_pdf')
    @patch('retail_a1_promo_documents.Policy',side_effect=PermissionError('robots denied'))
    def test_static_host_policy_denies_download(self,policy,download):
        probe=Probe();probe.inspect(HTML,CAMPAIGN);probe.inspect(HTML,CAMPAIGN)
        policy.assert_called_once_with('static.a1.by');download.assert_not_called();self.assertTrue(probe.stopped)

    def test_missing_static_robots_scoped_to_pdf(self):
        with patch('retail_a1_promo_documents.Policy',side_effect=HTTPError('https://static.a1.by/robots.txt',404,'Not Found',{},None)):
            policy=document_policy()
        policy.authorize(DOC)
        self.assertGreaterEqual(policy.delay,1.5)
        for url in ('https://static.a1.by/catalog', DOC+'?x=1',DOC.replace('static.a1.by','shop.a1.by')):
            with self.assertRaises(PermissionError):policy.authorize(url)

    @patch('retail_a1_promo_documents.read_pdf')
    def test_other_policy_errors_stop(self,download):
        robots='https://static.a1.by/robots.txt'
        for error in [HTTPError(robots,code,'error',{},None) for code in (301,401,403,429,500,503)]+[URLError('network'),HTTPError(DOC,404,'Not Found',{},None)]:
            with patch('retail_a1_promo_documents.Policy',side_effect=error):
                probe=Probe();probe.inspect(HTML,CAMPAIGN)
                self.assertTrue(probe.stopped)
        download.assert_not_called()

    @patch('retail_a1_promo_documents.parse_pdf',return_value=[])
    @patch('retail_a1_promo_documents.read_pdf')
    @patch('retail_a1_promo_documents.Policy')
    def test_missing_document_does_not_skip_other_link(self,policy,download,parse):
        second=DOC.replace('6ac588d7','7ac588d7')
        html=HTML.replace('</main>',f'<p>Скидки <a href="{second}">файл</a></p></main>')
        download.side_effect=[HTTPError(DOC,404,'Not Found',{},None),b'%PDF-test']
        probe=Probe();probe.inspect(html,CAMPAIGN)
        self.assertEqual(download.call_count,2);self.assertFalse(probe.stopped)
        parse.assert_called_once_with(b'%PDF-test')

    @patch('retail_a1_promo_documents.read_pdf',side_effect=HTTPError(DOC,403,'Forbidden',{},None))
    @patch('retail_a1_promo_documents.Policy')
    def test_denied_document_stops(self,policy,download):
        second=DOC.replace('6ac588d7','7ac588d7')
        html=HTML.replace('</main>',f'<p>Скидки <a href="{second}">файл</a></p></main>')
        probe=Probe();probe.inspect(html,CAMPAIGN)
        download.assert_called_once();self.assertTrue(probe.stopped)
