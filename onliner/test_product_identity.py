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

    def test_redmi_color_is_diagnostic_not_proof(self):
        result = resolve_products('Мобильные телефоны', 'Xiaomi Redmi 17 4G 6/128GB',
            'синий', 'Xiaomi', {'5334792':'Redmi 17 6GB/128GB международная версия (темно-синий)',
            '5382403':'Redmi 17 5G 6GB/128GB международная версия (синий)'})
        self.assertEqual(result['status'], 'not_found')
        self.assertTrue(any('возможный синоним' in r for x in result['options'] for r in x['reasons']))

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
