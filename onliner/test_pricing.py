import unittest
from decimal import Decimal as D
from onliner.pricing import purchase,quote,markup,verified_offer

class PricingTests(unittest.TestCase):
    def test_tiers(self):
        for amount,expected in [('200','.20'),('200.01','.13'),('400','.13'),('400.01','.10'),('799.99','.10'),('800','.08')]:
            self.assertEqual(markup(D(amount)),D(expected))
    def test_formula(self):
        p=purchase(dict(price='3916.90',currency='BYN',tax_status='without_vat',delivery_workdays=2),D('3'))
        self.assertEqual(quote(p,181,D('3'))['recommended_byn'],'5480.00')
    def test_assisst_and_rounding(self):
        from onliner.availability import eligible_offer
        from onliner.pricing import offer_mismatch
        row=dict(original_name='iPhone 17 Black ASSISST',price='1000',currency='BYN',tax_status='with_vat',delivery_workdays=1)
        self.assertFalse(eligible_offer(row))
        self.assertIsNone(purchase(row,D('3')))
        self.assertEqual(offer_mismatch(row,'Apple iPhone 17','black','Мобильные телефоны',{'title':'iPhone 17 Black'}),'б/у (assisst)')
        regular=dict(row,original_name='iPhone 17 Black')
        q=quote(purchase(regular,D('3')),181,D('3'))
        self.assertEqual(D(q['recommended_byn'])%10,0)
        self.assertEqual(D(q['commission_byn']), (D(q['recommended_byn'])*D('.0352')).quantize(D('.01')))
        self.assertIsNone(quote(purchase(dict(regular,price='1'),D('3')),181,D('3')))
    def test_delivery_vat_and_cap(self):
        row=dict(price='5000',currency='BYN',tax_status='with_vat',delivery_workdays=2)
        p=purchase(row,D('3'))
        self.assertEqual(p['cost'],D('5000'))
        self.assertEqual(quote(p,348,D('3'))['commission_byn'],'270.00')
        self.assertIsNone(purchase(dict(row,delivery_workdays=3),D('3')))
        self.assertIsNone(purchase(dict(row,delivery_workdays=None),D('3')))
        self.assertIsNotNone(purchase(dict(row,tax_status='unknown'),D('3')))
        self.assertIsNotNone(purchase(dict(row,tax_status=None),D('3')))
        self.assertIsNotNone(purchase(dict(row,tax_status=''),D('3')))
    def test_explicit_gross(self):
        p=purchase(dict(price='100',price_with_vat='120',currency='USD',tax_status='without_vat',delivery_workdays=1),D('3'))
        self.assertEqual(p['cost'],D('360'))
    def test_sim_conflict(self):
        model='Apple iPhone 18 Pro eSIM 2TB'
        lookup=dict(title='iPhone 18 Pro eSIM 2TB (черный)')
        self.assertTrue(verified_offer(dict(original_name='Apple iPhone 18 Pro eSIM 2Tb (Black) JP'),model,'черный','Мобильные телефоны',lookup))
        self.assertFalse(verified_offer(dict(original_name='Apple iPhone 18 Pro Nano-SIM 2Tb (Black) JP'),model,'черный','Мобильные телефоны',lookup))


    def test_short_memory_and_standard_physical_sim(self):
        model='Apple iPhone 18 Pro Max nano-SIM 256GB'
        lookup=dict(title='iPhone 18 Pro Max 256GB (черный)')
        def check(name):
            return verified_offer(dict(original_name=name),model,'черный','Мобильные телефоны',lookup)
        self.assertTrue(check('iPhone 18 Pro Max 256 Black SIM+eSIM'))
        self.assertTrue(check('Apple iPhone 18 Pro Max 256GB Black Nano-SIM'))
        self.assertFalse(check('iPhone 18 Pro 256 Glacier SIM+eSIM'))
        self.assertFalse(check('iPhone 18 Pro Max 256 Glacier SIM+eSIM'))
        self.assertFalse(check('iPhone 18 Pro Max 512 Black SIM+eSIM'))
        self.assertFalse(check('iPhone 18 Pro Max 256 Black eSIM'))
        self.assertFalse(check('iPhone 18 Pro Max 256 Black Dual SIM'))
        self.assertFalse(check('iPhone 18 Pro Max 256 Black'))


    def test_android_catalog_missing_sim_does_not_reject_supplier_nanosim(self):
        model='HONOR X9e Pro 8/256GB'
        lookup=dict(title='X9e Pro 8GB/256GB международная версия (черный)')
        self.assertTrue(verified_offer(
            dict(original_name='HONOR X9e Pro 8GB/256GB Nano-SIM Black'),
            model,'черный','Мобильные телефоны',lookup))

    def test_explicit_android_sim_is_ignored_when_catalog_specifies_it(self):
        model='HONOR X9e Pro 8/256GB Nano-SIM'
        lookup=dict(title='X9e Pro 8GB/256GB eSIM (черный)')
        self.assertTrue(verified_offer(
            dict(original_name='HONOR X9e Pro 8GB/256GB Nano-SIM Black'),
            model,'черный','Мобильные телефоны',lookup))

    def test_android_storage_conflict_still_rejected(self):
        model='HONOR X9e Pro 8/256GB'
        lookup=dict(title='X9e Pro 8GB/256GB международная версия (черный)')
        self.assertFalse(verified_offer(
            dict(original_name='HONOR X9e Pro 8GB/512GB Nano-SIM Black'),
            model,'черный','Мобильные телефоны',lookup))


    def test_non_apple_sim_is_not_a_variant(self):
        model='HONOR X9e Pro 8/256GB'
        lookup=dict(title='X9e Pro 8GB/256GB международная версия (черный)')
        self.assertTrue(verified_offer(
            dict(original_name='HONOR X9e Pro 8GB/256GB Nano-SIM Black'),
            model,'черный','Мобильные телефоны',lookup))
        self.assertTrue(verified_offer(
            dict(original_name='HONOR X9e Pro 8GB/256GB eSIM Black'),
            model,'черный','Мобильные телефоны',lookup))
        self.assertTrue(verified_offer(
            dict(original_name='HONOR X9e Pro 8GB/256GB Dual SIM Black'),
            model,'черный','Мобильные телефоны',lookup))


    def test_redmi_4g_supplier_without_radio_label(self):
        model='Xiaomi Redmi 17 4G 6/256GB'
        lookup=dict(title='Redmi 17 6GB/256GB международная версия (черный)')
        def check(name):
            return verified_offer(dict(original_name=name),model,'черный','Мобильные телефоны',lookup)
        self.assertTrue(check('Xiaomi Redmi 17 6GB/256GB Black'))
        self.assertTrue(check('Xiaomi Redmi 17 LTE 6GB/256GB Black'))
        self.assertFalse(check('Xiaomi Redmi 17 5G 6GB/256GB Black'))
        self.assertFalse(check('Xiaomi Redmi 17 6GB/128GB Black'))
        self.assertFalse(check('Xiaomi Redmi Note 17 6GB/256GB Black'))

    def test_catalog_radio_discriminates_supplier(self):
        model='Xiaomi Redmi Note 17 6/256GB'
        lookup=dict(title='Redmi Note 17 5G 6GB/256GB (фиолетовый)')
        self.assertFalse(verified_offer(dict(original_name='Xiaomi Redmi Note 17 4G 6GB/256GB Purple'),model,'фиолетовый','Мобильные телефоны',lookup))


    def test_unlabelled_redmi_note_does_not_buy_5g(self):
        model='Xiaomi Redmi Note 17 6/256GB'
        lookup=dict(title='Redmi Note 17 6GB/256GB международная версия (фиолетовый)')
        def check(name):
            return verified_offer(dict(original_name=name),model,'фиолетовый','Мобильные телефоны',lookup)
        self.assertTrue(check('Xiaomi Redmi Note 17 6GB/256GB Purple'))
        self.assertTrue(check('Xiaomi Redmi Note 17 4G 6GB/256GB Purple'))
        self.assertFalse(check('Xiaomi Redmi Note 17 5G 6GB/256GB Purple'))


    def test_actual_redmi_supplier_memory_formats(self):
        model='Xiaomi Redmi 17 4G 6/256GB'
        lookup=dict(title='Redmi 17 6GB/256GB международная версия (черный)')
        def check(name):
            return verified_offer(dict(original_name=name),model,'черный','Мобильные телефоны',lookup)
        for name in ('Xiaomi redmi 17 6+256G black EU with nfc 4G',
                     'Xiaomi Redmi 17 6Gb 256Gb (Black) EU',
                     'Xiaomi Redmi 17 6/256 Black EU',
                     'Redmi 17 6/256 Black EU'):
            with self.subTest(name=name):self.assertTrue(check(name))
        for name in ('Xiaomi Redmi 17 4/256 Black EU',
                     'Xiaomi Redmi 17 6/128 Black EU',
                     'Xiaomi Redmi 17 256GB Black EU',
                     'Xiaomi Redmi 17 6/256 Black EU 5G',
                     'Xiaomi Redmi 17 6/256 Blue EU'):
            with self.subTest(name=name):self.assertFalse(check(name))


    def test_rejection_reason_is_specific(self):
        from onliner.pricing import offer_mismatch
        model='Xiaomi Redmi 17 4G 4/256GB'
        lookup=dict(title='Redmi 17 4GB/256GB международная версия (черный)')
        def reason(name):
            return offer_mismatch(dict(original_name=name),model,'черный','Мобильные телефоны',lookup)
        self.assertEqual(reason('Xiaomi Redmi 17 6/256 Black EU'),'RAM')
        self.assertEqual(reason('Xiaomi Redmi 17 4/128 Black EU'),'накопитель')
        self.assertIsNone(reason('Xiaomi Redmi 17 4Gb 256Gb Black EU'))

    def test_annotate_catalog_column_before_supplier_columns(self):
        from unittest.mock import patch, MagicMock
        import sys
        from types import SimpleNamespace
        from onliner import pricing
        headers=['Категория магазина','Модель магазина','Цвет магазина','Цена, BYN',
                 'Результат поиска в каталоге','Актуальных поставщиков','Приоритет ассортимента']
        lookup={'status':'exact','section_id':'181','product_id':'5320320',
                'title':'Redmi 17 4GB/256GB международная версия (темно-синий)'}
        row=['Мобильные телефоны','Xiaomi Redmi 17 4G 4/256GB','синий',730,lookup,8,'high']
        sheets=[('Можно добавить',[headers,row])]
        offer=dict(original_name='Xiaomi Redmi 17 4/256 Black EU',supplier_id=1,
                   supplier_name='Test',price='100',currency='USD',
                   tax_status='with_vat',delivery_workdays=1,condition_tags=[])
        key={'model':'redmi 17'}
        connect=MagicMock()
        conn=connect.return_value.__enter__.return_value
        cursor=conn.cursor.return_value.__enter__.return_value
        cursor.__iter__.return_value=iter([offer])
        # Isolate I/O and parser: exercise the full annotation loop and both
        # accesses to the saved catalog result using the new report layout.
        import onliner
        fake_store=SimpleNamespace(connect=connect)
        with patch.object(onliner,'store',fake_store,create=True), patch.dict(sys.modules,{'onliner.store':fake_store,
                                    'price_history':SimpleNamespace(get_bsb_usd_sale_rate=lambda:D('3'))}), patch.object(pricing.av,'candidate_key',return_value=key), patch.object(pricing.av,'variant',return_value=key), patch.object(pricing,'offer_mismatch',return_value=None) as verify:
            result=pricing.annotate(sheets)
        verify.assert_called_once_with(offer,row[1],row[2],row[0],lookup)
        self.assertEqual(result,{'ok':1})
        self.assertEqual(row[-1]['status'],'ok')
        self.assertEqual(row[5],1)
        self.assertEqual(row[4],lookup)

    def test_supplier_phone_prefix(self):
        from onliner import product_identity as identity
        self.assertEqual(identity.normalize_name('Смартфон Xiaomi POCO C95 Pro 8/256GB зеленый'),
                         'POCO C95 Pro 8GB/256GB зеленый')
        self.assertTrue(identity.normalize_name('Чехол для смартфона POCO C95 Pro').startswith('Чехол'))
        model='Xiaomi Redmi 17 4G 6/256GB'
        lookup=dict(title='Redmi 17 6GB/256GB международная версия (черный)')
        self.assertTrue(verified_offer(dict(original_name='Смартфон Xiaomi Redmi 17 6/256 Black EU'),model,'черный','Мобильные телефоны',lookup))
        self.assertFalse(verified_offer(dict(original_name='Смартфон Xiaomi Redmi 17 4/256 Black EU'),model,'черный','Мобильные телефоны',lookup))
        self.assertFalse(verified_offer(dict(original_name='Смартфон Xiaomi Redmi 17 5G 6/256 Black EU'),model,'черный','Мобильные телефоны',lookup))

    def test_international_default_and_explicit_china(self):
        model='Xiaomi Redmi 17 4G 4/256GB'
        lookup=dict(title='Redmi 17 4GB/256GB международная версия (черный)')
        def check(name):
            return verified_offer(dict(original_name=name),model,'черный','Мобильные телефоны',lookup)
        for suffix in ('',' международная версия',' Global version',' EU version'):
            with self.subTest(suffix=suffix):
                self.assertTrue(check('Xiaomi Redmi 17 4/256 Black'+suffix))
        for suffix in (' CN',' Китайская версия',' 🇨🇳'):
            with self.subTest(suffix=suffix):
                self.assertFalse(check('Xiaomi Redmi 17 4/256 Black'+suffix))

    def test_scoped_iphone_shades_and_legacy_policy(self):
        from onliner.product_identity import iphone_shade,excluded_iphone,normalize_name
        self.assertTrue(iphone_shade('Apple iPhone 16 Plus 128GB','бирюзовый','iPhone 16 Plus 128 Teal SIM+eSIM'))
        self.assertFalse(iphone_shade('Apple iPhone 16 Pro 128GB','пустынный титан','iPhone 16 Pro 128 Natural Titanium'))
        self.assertTrue(excluded_iphone('Apple iPhone 14 Pro Max 128GB'))
        self.assertTrue(excluded_iphone('iPhone SE 2022'))
        self.assertFalse(excluded_iphone('Apple iPhone 15 128GB'))
        self.assertFalse(excluded_iphone('Apple iPhone Air'))
        self.assertEqual(normalize_name('Samsung Galaxy Tab S11 Ultra 16/1TB Silver'),'Samsung Galaxy Tab S11 Ultra 16GB/1TB Silver')
