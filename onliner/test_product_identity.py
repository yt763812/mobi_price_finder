import unittest

from onliner import product_identity as identity
from onliner.catalog_lookup import resolve_products


class UnifiedIdentityTests(unittest.TestCase):
    def test_memory_spellings(self):
        for name in ('Redmi 17 4+256G', 'Xiaomi Redmi 17 4Gb 256Gb',
                     'Xiaomi Redmi 17 4/256GB', 'Xiaomi Redmi 17 4/256'):
            self.assertEqual(identity.normalize_name(name), 'Xiaomi Redmi 17 4GB/256GB')

    def test_poco_ram_conflict(self):
        result = resolve_products('Мобильные телефоны', 'POCO F9 Ultra 12/512GB',
            'черный', 'POCO', {'5348239':'F9 Ultra 12GB/256GB международная версия (черный)',
            '5348262':'F9 Ultra 16GB/512GB международная версия (черный)'})
        self.assertEqual(result['status'], 'not_found')
        self.assertIn('RAM', next(x for x in result['options'] if x['product_id']=='5348262')['reasons'])

    def test_redmi_confirmed_color_4g_only(self):
        result = resolve_products('Мобильные телефоны', 'Xiaomi Redmi 17 4G 6/128GB',
            'синий', 'Xiaomi', {'5334792':'Redmi 17 6GB/128GB международная версия (темно-синий)',
            '5382403':'Redmi 17 5G 6GB/128GB международная версия (синий)'})
        self.assertEqual(result['status'], 'exact')
        self.assertEqual(result['product_id'], '5334792')
        self.assertFalse(identity.color_matches('xiaomi redmi 17','синий','темно-синий','5g','5g'))
        self.assertFalse(identity.color_matches('xiaomi redmi note 17','синий','темно-синий','4g','4g'))

    def test_near_model_diagnostic_only(self):
        result = resolve_products('Мобильные телефоны', 'Honor X7e 6/256GB',
            'оранжевый', 'Honor', {'1':'X7 6GB/256GB (оранжевый)'})
        self.assertEqual(result['status'], 'not_found')
        self.assertEqual(result['options'][0]['product_id'], '1')

    def test_scoped_colors(self):
        self.assertTrue(identity.color_matches('honor 600','белое золото','бежевый'))
        self.assertFalse(identity.color_matches('honor 600 pro','белое золото','бежевый'))

    def test_poco_brand_and_android_sim(self):
        result = resolve_products('Мобильные телефоны','Xiaomi POCO F9 Ultra 16/512GB Nano-SIM',
            'черный','POCO',{'5348262':'F9 Ultra 16GB/512GB международная версия (черный)'})
        self.assertEqual(result['status'], 'exact')

    def test_iphone_16_esim_not_ram(self):
        products={'4622272':'iPhone 16 128GB (черный)',
                  '4690589':'iPhone 16 Dual eSim 128GB (черный)',
                  '4691513':'iPhone 16 Dual SIM 128GB (черный)'}
        result=resolve_products('Мобильные телефоны','Apple iPhone 16 eSim 128GB','черный','Apple',products)
        self.assertEqual(result['status'],'exact')
        self.assertEqual(result['product_id'],'4690589')
        self.assertEqual(identity.normalize_name('Apple iPhone 16 128GB'),'Apple iPhone 16 128GB')

    def test_a17_network_variants(self):
        products={'4994691':'Galaxy A17 4G SM-A175F 6GB/128GB (черный)',
                  '4894030':'Galaxy A17 5G SM-A176B 6GB/128GB (черный)'}
        result=resolve_products('Мобильные телефоны','Samsung Galaxy A17 4G 6/128GB','черный','Samsung',products)
        self.assertEqual(result['status'],'exact')
        self.assertEqual(result['product_id'],'4994691')

    def test_unrelated_huawei_family(self):
        self.assertFalse(identity.near_model('huawei pura 90s pro','huawei mate 90 pro'))

    def test_unmarked_region_matches_international_not_china(self):
        products={'5320321':'Redmi 17 4GB/256GB международная версия (фиолетовый)',
                  '999':'Redmi 17 4GB/256GB китайская версия (фиолетовый)'}
        result=resolve_products('Мобильные телефоны','Xiaomi Redmi 17 4G 4/256GB','фиолетовый','Xiaomi',products)
        self.assertEqual(result['status'],'exact')
        self.assertEqual(result['product_id'],'5320321')
