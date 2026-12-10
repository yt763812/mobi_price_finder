import unittest
from unittest.mock import MagicMock
from canonical_catalog import derive,comparison,explicit_capacity,build
from catalog_profiles import seed_fields,SEEDS


def draft(title,label='',category='Мобильные телефоны',brand='Apple',source='mobistore',id='1'):
    return derive(dict(source=source,scope='test',external_id=id,category=category,
                       brand=brand,title=title,variant_label=label),seed_fields(SEEDS.get(category,[])),1)


class CanonicalDraftTests(unittest.TestCase):
    def test_capacity(self):
        for v in ('1TB','1024 GB','1 ТБ'):self.assertEqual(explicit_capacity(v)[0],1024)
        for v in ('1024','8/256GB','16GB RAM','8GB/256GB','16GB 512GB','0GB'):
            self.assertIsNone(explicit_capacity(v)[0],v)

    def test_future_brand(self):
        a=draft('FutureBrand ZX900 256GB','black',brand='FutureBrand')
        b=draft('ZX900 256 GB (черный)',brand='FutureBrand',source='onliner')
        c=draft('ZX900 512GB (черный)',brand='FutureBrand',source='onliner')
        d=draft('ZX900 Pro 256GB (черный)',brand='FutureBrand',source='onliner')
        self.assertEqual(a['model_id'],b['model_id'])
        self.assertEqual(comparison(a,b)['status'],'draft_same')
        self.assertEqual(a['model_id'],c['model_id'])
        self.assertEqual(comparison(a,c)['status'],'conflict')
        self.assertNotEqual(a['model_id'],d['model_id'])

    def test_user_iphone17(self):
        a=draft('iPhone 17 Dual eSIM 512GB (голубой)',source='onliner')
        b=draft('iPhone 17 512 Blue eSIM')
        self.assertNotEqual(comparison(a,b)['status'],'draft_same')

    def test_user_air(self):
        a=draft('iPhone Air 1TB','облачный белый')
        b=draft('iPhone Air 1024GB','Sky Blue')
        self.assertEqual(a['model_id'],b['model_id'])
        self.assertEqual(a['evidence']['capacity_gb_candidate'],1024)
        self.assertNotEqual(a['variant_id'],b['variant_id'])

    def test_user_duo(self):
        a=draft('iPhone Duo 512GB','темно-синий')
        b=draft('iPhone Duo 512GB','Black')
        self.assertEqual(a['model_id'],b['model_id'])
        self.assertNotEqual(comparison(a,b)['status'],'draft_same')

    def test_user_ipad_pro(self):
        a=draft('iPad Pro 11" 2025 256GB','серебристый','Планшеты')
        b=draft('iPad Pro 11 M5 256 Silver Wi-Fi (MDWL4)','','Планшеты')
        self.assertEqual(comparison(a,b)['status'],'model_review')
        self.assertIn('mdwl4',b['model'])

    def test_user_airpods(self):
        a=draft('AirPods Max (с разъёмом USB Type-C, фиолетовый)','','Наушники')
        b=draft('Airpods Max (2024) Purple','','Наушники')
        self.assertIn('usb type-c',a['model'])
        self.assertEqual(a['evidence']['literal_color'],'purple')
        self.assertEqual(comparison(a,b)['status'],'model_review')

    def test_user_ipad_air(self):
        a=draft('iPad Air 11" 2026 512GB','серый космос','Планшеты')
        b=draft('iPad Air 11" 2026 512GB','серый космос','Планшеты',source='onliner')
        self.assertEqual(comparison(a,b)['status'],'draft_same')
        self.assertNotIn('delivery',a['evidence'])

    def test_unknown_category(self):
        a=draft('ZX900','Black','Future appliances','FutureBrand')
        self.assertEqual(a['evidence'],{'unresolved_variant_label':'black'})
        self.assertNotEqual(draft('ZX900',brand='',id='1')['model_id'],draft('ZX900',brand='',id='2')['model_id'])

    def test_original_supplier_spellings_remain_unconfirmed(self):
        cases=[
            ('iPhone 17 Dual eSIM 512GB (голубой)','iPhone 17 512 Blue eSIM','Мобильные телефоны'),
            ('iPhone Air 1TB (облачный белый)','Apple iPhone Air 1024 Sky Blue (eSim)','Мобильные телефоны'),
            ('iPhone Duo 512GB (ночное небо)','Смартфон iPhone Duo Black 512GB','Мобильные телефоны'),
            ('iPad Pro 11" 2025 256GB (серебристый)','Apple iPad Pro 11 M5 256 Silver Wi-Fi (MDWL4)','Планшеты'),
            ('AirPods Max (с разъёмом USB Type-C, фиолетовый)','Airpods Max (2024) Purple','Наушники'),
        ]
        for target,supplier,category in cases:
            with self.subTest(target=target):
                a=draft(target,category=category,source='onliner')
                b=draft(supplier,category=category,source='supplier')
                self.assertNotEqual(comparison(a,b)['status'],'draft_same')
        # Same title is not proof of acceptable delivery. Commercial terms are
        # deliberately absent from this module and checked in legacy pricing.
        a=draft('iPad Air 11" 2026 512GB (серый космос)',category='Планшеты',source='onliner')
        b=draft('Apple iPad Air 11" 2026 512GB (серый космос)',category='Планшеты',source='supplier')
        self.assertEqual(comparison(a,b)['status'],'draft_same')
        self.assertNotIn('delivery',a['evidence'])

    def test_missing_table(self):
        connect=MagicMock()
        conn=connect.return_value.__enter__.return_value
        conn.execute.return_value.fetchone.return_value={'name':None}
        self.assertEqual(build(connect=connect)['models'],0)
        conn.cursor.assert_not_called()
