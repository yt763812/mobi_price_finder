"""Regression cases for ID-matched MacBook facts and explicit supplier identity."""
import unittest
from unittest.mock import Mock, patch
from . import macbook as m, availability as av, catalog_lookup as cat, pricing
from . import supplier_prefilter as sf

PRODUCTS={
 '5074281':'MacBook Air 13.6" M5 2026 MDH74',
 '5074005':'MacBook Air 15.3\" M5 2026 MDVH4',
 '5074322':'MacBook Air 15.3" M5 2026 MDV94',
 '5074282':'MacBook Air 13.6" M5 2026 MDHH4',
 '5074296':'MacBook Air 13.6" M5 2026 MDH84',
 '5407586':'MacBook Air 13.6" M5 2026 Z1L000009',
 '4970110':'MacBook Pro 14.2" M5 2025 MDE04',
 '5074018':'MacBook Pro 14.2" M5 Pro 2026 MGDR4',
}
def public(pid,ram=16,ssd=512,color='серебристый'):
    title=PRODUCTS[pid]
    a=m.parse(title)
    return dict(id=int(pid),name=title,manufacturer={'id':225},schema={'id':193},
                description_list=[f"{a['size']}\" 2560x1664, IPS",f"Apple {a['chip'].upper()} (10 ядер)",
                                  f'{ram} ГБ',f'SSD {ssd} ГБ',f'цвет крышки {color}'])
def facts():
    rows=[public('5074005',color='темно-серый'),public('5074281'),public('5074322'),public('5074282',color='голубой'),
          public('5074296',ssd=1024),public('5407586'),public('4970110'),public('5074018',ram=24,ssd=1024)]
    return {str(x['id']):m.official_fact(PRODUCTS[str(x['id'])],x,x['id']) for x in rows}
def model(size='13',extra=''):
    return f'Apple MacBook Air {size}" M5 2026 16/512GB {extra}'.strip()

class MacBookTests(unittest.TestCase):
    def test_examples_retail_and_explicit_cto(self):
        for size,pid in [('13','5074281'),('15','5074322')]:
            r=m.resolve(model(size),'серебристый',PRODUCTS,facts())
            self.assertEqual(r.get('product_id'),pid)
        r=m.resolve(model(extra='Z1L000009'),'серебристый',PRODUCTS,facts())
        self.assertEqual(r.get('product_id'),'5407586')
        self.assertTrue(r['macbook_require_article'])

    def test_not_guessed_when_details_missing_or_standard_duplicate(self):
        fs=facts();fs.pop('5074282')
        self.assertEqual(m.resolve(model(),'серебристый',PRODUCTS,fs)['status'],'ambiguous')
        self.assertEqual(m.resolve(model(),'серебристый',PRODUCTS)['status'],'not_found')
        fs=facts();other=dict(fs['5074281'],code='MDHA4')
        prod=dict(PRODUCTS,other='MacBook Air 13.6" M5 2026 MDHA4')
        self.assertEqual(m.resolve(model(),'серебристый',prod,dict(fs,other=other))['status'],'ambiguous')
        self.assertEqual(m.resolve(model(extra='MDH74'),'серебристый',prod,dict(fs,other=other))['product_id'],'5074281')

    def test_public_fact_requires_id_section_brand_title_and_consistent_chip(self):
        p=public('5074281')
        for change in (dict(id=1),dict(schema={'id':181}),dict(manufacturer={'id':1}),
                       dict(name=PRODUCTS['5074322']),dict(description_list=['Apple M4','16 ГБ','SSD 512 ГБ','цвет крышки серебристый'])):
            self.assertIsNone(m.official_fact(PRODUCTS['5074281'],dict(p,**change),'5074281'))
        self.assertEqual(facts()['5074281']['ram'],16)

    def test_future_chips_and_tb_diagonal(self):
        a=m.parse('Apple MacBook Pro 14.2" M6 Max 2027 64/2TB Space Black')
        self.assertEqual((a['chip'],a['size'],a['ram'],a['ssd']),('m6 max','14.2',64,2048))
        self.assertEqual(m.parse('MacBook Neo 13 A18 Pro 8/256 Pink')['chip'],'a18 pro')
        self.assertTrue(m.size_equal('13','13.6'))
        self.assertFalse(m.size_equal('13.3','13.6'))

    def test_strict_supplier_and_regional_article(self):
        lookup=m.resolve(model(),'серебристый',PRODUCTS,facts())
        def check(name):return pricing.offer_mismatch({'original_name':name},model(),'серебристый','Ноутбуки',lookup)
        for n in ('MacBook Air 13 M5 16/512 Silver','Apple MacBook Air 13.6 M5 16GB 512GB Silver MDH74LL/A',
                  'MacBook Air MDH74LL/A'):
            self.assertIsNone(check(n),n)
        for n in ('MacBook Air 15 M5 16/512 Silver','MacBook Air 13 M4 16/512 Silver',
                  'MacBook Air 13 M5 24/512 Silver','MacBook Air 13 M5 16/1024 Silver',
                  'MacBook Air 13 M5 16/512 Sky Blue','MacBook Air 13 M5 16/512 Silver Z1L000009',
                  'MacBook Air 13 M5 16/512 Silver MDHH4','MacBook Air 13 M5 Silver',
                  'MacBook Air 13 M5 16/512 Silver CTO','MacBook Air 13 M5 16/512 Silver Z1L0-MDH74LL/A',
                  'MacBook Air 13 M5 16/512 Silver 1TB','MacBook Air 13 M5 16/512 Silver Black MDH74','Чехол для MacBook Air 13 M5 MDH74'):
            self.assertIsNotNone(check(n),n)

    def test_pro_requires_article_and_rejects_chip_variant(self):
        r=m.resolve('Apple MacBook Pro 14 M5 Pro 2026 24/1TB','серебристый',PRODUCTS,facts())
        self.assertEqual(r['product_id'],'5074018')
        self.assertIsNone(m.supplier_mismatch('Apple MacBook Pro 14 M5 Pro 2026 24/1TB','серебристый',r,'MacBook Pro MGDR4'))
        for name in ('MacBook Pro 14 M5 Pro 24/1TB Silver','MacBook Pro 14 M5 Max 24/1TB MGDR4'):
            self.assertIsNotNone(m.supplier_mismatch('Apple MacBook Pro 14 M5 Pro 2026 24/1TB','серебристый',r,name))

    def test_availability_not_conflated(self):
        a=av.variant('MacBook Air 13 M5 16/512 Silver')
        for n in ('MacBook Air 15 M5 16/512 Silver','MacBook Air 13 M4 16/512 Silver','MacBook Air 13 M5 24/512 Silver'):
            self.assertFalse(av.matches(a,av.variant(n),check_ram=False))
        self.assertTrue(av.matches(a,av.variant('MacBook Air 13.6 M5 16GB 512GB Silver')))
        self.assertEqual(av.variant('MacBook Pro 14 M5 Pro 24/1TB Space Black')['ram'],24)

    def test_catalog_cache_and_anonymous_public_request(self):
        session=Mock()
        session.get.side_effect=[Mock(json=Mock(return_value=x)) for x in ({'193':'Ноутбуки'},{'225':'Apple'},PRODUCTS)]
        anon=Mock();anon.__enter__=Mock(return_value=anon);anon.__exit__=Mock(return_value=False)
        rows=[public('5074005',color='темно-серый'),public('5074281'),public('5074322'),public('5074282',color='голубой'),public('5074296',ssd=1024),public('5407586')]
        anon.get.return_value=Mock(status_code=200,json=Mock(return_value={'products':rows,'page':{'current':1,'next_items':0}}))
        with patch('requests.Session',return_value=anon):
            c=cat.Catalog(session)
            for size,pid in [('13','5074281'),('15','5074322')]:
                self.assertEqual(c.resolve('Ноутбуки',model(size),'серебристый')['product_id'],pid)
        anon.get.assert_called_once()
        self.assertEqual(anon.get.call_args.kwargs['headers'],{'Accept':'application/json'})
        self.assertFalse(anon.get.call_args.kwargs['allow_redirects'])
        self.assertEqual(session.get.call_count,3)

    def test_mdvh4_real_supplier_spellings_and_catalog_color(self):
        target=model('15')
        lookup=m.resolve(target,'темно-серый',PRODUCTS,facts())
        self.assertEqual(lookup['product_id'],'5074005')
        self.assertEqual(m.resolve(target,'Midnight',PRODUCTS,facts())['product_id'],'5074005')
        def check(name):return pricing.offer_mismatch({'original_name':name},target,'темно-серый','Ноутбуки',lookup)
        for name in ('MB Air 15 2026 M5 16/512 midnight (MDVH4)',
                     'MacBook Air 15 M5 16/512 Midnight MDVH4',
                     'MDVH4 MacBook Air 15 2026 M5 16Gb 512Gb Midnight US',
                     'Apple MacBook Air 15 M5 16/512 Midnight (MDVH4)',
                     'MB-Air MDVH4LL/A','MDVH4','Apple MDVH4RU/A'):
            self.assertIsNone(check(name),name)
        for name in ('MB Air 13 M5 16/512 Midnight MDVH4','MB Air M5 13 16/512 Midnight MDVH4','MB Air 15 M4 16/512 Midnight MDVH4',
                     'MB Pro 15 M5 16/512 Midnight MDVH4','MB Air 15 M5 32GB MDVH4',
                     'MB Air 15 M5 16/999 MDVH4','MB Air 15 M5 16/512 Silver MDVH4',
                     'MB Air 15 M5 16/512 Midnight MDV94','MB Air 15 M5 16/512 Midnight',
                     'Чехол для MB Air MDVH4','Матрица MB Air MDVH4','MDVH4 replacement',
                     'MacBook Air MDVH4 MDV94','MB Air MDVH4 CTO','iPad MDVH4',
                     'MacBook Air 15 M5 16/512 Midnight MDVH4 used'):
            self.assertIsNotNone(check(name),name)
        self.assertEqual(m.conflicts({'color':'dark gray'},{'color':'midnight'}),['цвет'])

    def test_bare_article_is_not_substring(self):
        for name in ('XMDVH4','MDVH4X','MDVH4-other','MDVH4 MDV94','Z1L0-MDVH4'):
            self.assertIsNone(m.article_only(name),name)

    def test_abbreviated_family_and_future_chip(self):
        self.assertEqual(m.parse('MB Pro 14 M6 Max 64/2TB Space Black')['chip'],'m6 max')
        self.assertTrue(av.matches(av.variant('MacBook Air 15 M5 16/512 Midnight'),
                                   av.variant('MB Air 15 2026 M5 16/512 midnight (MDVH4)')))
