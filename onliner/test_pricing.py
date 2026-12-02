import unittest
from decimal import Decimal as D
from onliner.pricing import purchase,quote,markup,verified_offer

class PricingTests(unittest.TestCase):
    def test_tiers(self):
        for amount,expected in [('200','.20'),('200.01','.13'),('400','.13'),('400.01','.10'),('799.99','.10'),('800','.08')]:
            self.assertEqual(markup(D(amount)),D(expected))
    def test_formula(self):
        p=purchase(dict(price='3916.90',currency='BYN',tax_status='without_vat',delivery_workdays=2),D('3'))
        self.assertEqual(quote(p,181,D('3'))['recommended_byn'],'5489.09')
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
