import unittest
from onliner.catalog_lookup import resolve_products,id_map,Catalog
from unittest.mock import Mock

class CatalogLookupTests(unittest.TestCase):
    def test_ipad_5g(self):
        products={'1':'iPad 11" 2025 Wi-Fi 256GB (серебристый)',
                  '2':'iPad 11" 2025 5G 128GB (серебристый)',
                  '3':'iPad 11" 2025 5G 256GB (голубой)',
                  '4':'iPad 11" 2025 Wi-Fi + Cellular 256GB (Silver)',
                  '5':'iPad 11" 2025 LTE 256GB (серебристый)',
                  '6':'iPad 11" 2024 5G 256GB (серебристый)'}
        args=('Планшеты','Apple iPad 11" 2025 5G 256GB','серебристый','Apple')
        self.assertEqual(resolve_products(*args,products)['product_id'],'4')
        products['7']=products['4']
        self.assertEqual(resolve_products(*args,products)['status'],'ambiguous')
        del products['4'];del products['7']
        self.assertEqual(resolve_products(*args,products)['status'],'not_found')
    def test_id_map(self):
        self.assertEqual(id_map({'3593709':'Pixel Buds Pro'}),{'3593709':'Pixel Buds Pro'})
        with self.assertRaises(ValueError):
            id_map({'error':'denied'})
    def test_catalog_cache(self):
        session=Mock()
        responses=[{'284':'Планшеты'},{'2':'Apple'},{'3':'iPad 11" 2025 5G 256GB (серебристый)'}]
        session.get.side_effect=[Mock(json=Mock(return_value=x)) for x in responses]
        c=Catalog(session)
        for _ in range(2):
            self.assertEqual(c.resolve('Планшеты','Apple iPad 11" 2025 5G 256GB','серебристый')['product_id'],'3')
        self.assertEqual(session.get.call_count,3)

    def test_iphone_sim_variants(self):
        products={'3896854':'iPhone 14 Plus 512GB (желтый)',
                  '4229831':'iPhone 14 Plus Dual SIM 512GB (желтый)',
                  '3':'iPhone 14 Plus eSIM 512GB (желтый)'}
        args=('Мобильные телефоны',)
        def resolve(model):
            return resolve_products(*args,model,'желтый','Apple',products)
        self.assertEqual(resolve('Apple iPhone 14 Plus Nano-SIM 512GB')['product_id'],'3896854')
        self.assertEqual(resolve('Apple iPhone 14 Plus Dual SIM 512GB')['product_id'],'4229831')
        self.assertEqual(resolve('Apple iPhone 14 Plus eSIM 512GB')['product_id'],'3')
        self.assertEqual(resolve('Apple iPhone 14 Plus 512GB')['status'],'ambiguous')


    def test_android_catalog_ignores_sim_but_iphone_does_not(self):
        products={'1':'X9e Pro 8GB/256GB международная версия (черный)'}
        result=resolve_products('Мобильные телефоны','HONOR X9e Pro 8/256GB Nano-SIM','черный','HONOR',products)
        self.assertEqual(result['status'],'exact')
        products={'1':'iPhone 14 Plus eSIM 512GB (желтый)'}
        result=resolve_products('Мобильные телефоны','Apple iPhone 14 Plus Nano-SIM 512GB','желтый','Apple',products)
        self.assertEqual(result['status'],'not_found')


    def test_catalog_missing_ram_can_match_if_unique(self):
        products={'1':'Redmi 17 4G 256GB (черный)'}
        result=resolve_products('Мобильные телефоны','Xiaomi Redmi 17 4G 4/256GB','черный','Xiaomi',products)
        self.assertEqual(result['status'],'exact')
        self.assertEqual(result['product_id'],'1')

    def test_catalog_missing_laptop_ram_can_match_if_unique(self):
        products={'1':'MacBook Air 13 M5 2026 512GB (серебристый)'}
        result=resolve_products('Ноутбуки','Apple MacBook Air 13" M5 2026 16/512GB','серебристый','Apple',products)
        self.assertEqual(result['status'],'exact')
        self.assertEqual(result['product_id'],'1')

    def test_catalog_ram_conflict_is_never_ignored(self):
        products={'1':'X9e Pro 8GB/512GB международная версия (черный)'}
        result=resolve_products('Мобильные телефоны','HONOR X9e Pro 8/256GB','черный','HONOR',products)
        self.assertEqual(result['status'],'not_found')

    def test_ambiguous_when_catalog_omits_ram_for_multiple_candidates(self):
        products={'1':'Redmi 17 4G 256GB (черный)','2':'Redmi 17 4G 256GB (черный)'}
        result=resolve_products('Мобильные телефоны','Xiaomi Redmi 17 4G 4/256GB','черный','Xiaomi',products)
        self.assertEqual(result['status'],'ambiguous')


    def test_android_radio_missing_and_lte(self):
        args=('Мобильные телефоны','Xiaomi Redmi 17 4G 6/128GB','черный','Xiaomi')
        self.assertEqual(resolve_products(*args,{'1':'Redmi 17 6GB/128GB (черный)'})['product_id'],'1')
        self.assertEqual(resolve_products(*args,{'1':'Redmi 17 LTE 6GB/128GB (черный)'})['product_id'],'1')
        result=resolve_products(*args,{'2':'Redmi 17 5G 6GB/128GB (черный)'})
        self.assertEqual(result['status'],'not_found')
        self.assertIn('4G/5G',result['options'][0]['reasons'])
        self.assertEqual(resolve_products(*args,{'1':'Redmi 17 6GB/128GB (черный)','2':'Redmi 17 4G 6GB/128GB (черный)'})['product_id'],'2')
        self.assertEqual(resolve_products(*args,{'1':'Redmi 17 4G 6GB/256GB (черный)'})['status'],'not_found')


    def test_redmi_note_17_real_diagnostic(self):
        products={'5339851':'Redmi Note 17 5G 6GB/256GB международная версия (фиолетовый)',
                  '5339750':'Redmi Note 17 6GB/256GB международная версия (фиолетовый)'}
        def resolve(model,entries=products):
            return resolve_products('Мобильные телефоны',model,'фиолетовый','Xiaomi',entries)
        self.assertEqual(resolve('Xiaomi Redmi Note 17 6/256GB')['product_id'],'5339750')
        self.assertEqual(resolve('Xiaomi Redmi Note 17 4G 6/256GB')['product_id'],'5339750')
        self.assertEqual(resolve('Xiaomi Redmi Note 17 5G 6/256GB')['product_id'],'5339851')
        self.assertEqual(resolve('Xiaomi Redmi Note 17 6/256GB',{'5339851':products['5339851']})['status'],'not_found')
        self.assertEqual(resolve('Xiaomi Redmi Note 17 6/256GB',dict(products,other=products['5339750']))['status'],'ambiguous')

    def test_device_prefixes_and_international_default(self):
        from onliner.catalog_lookup import attrs
        self.assertEqual(attrs('Наушники AirPods Pro 3','headphones')['base'],
                         attrs('Apple AirPods Pro 3','headphones')['base'])
        self.assertEqual(attrs('Планшет iPad 11 2025 256GB','tablet')['base'],
                         attrs('Apple iPad 11 2025 256GB','tablet')['base'])
        self.assertEqual(attrs('Apple iPad 11 2025 256GB','tablet')['region'],'global')
        self.assertEqual(attrs('Apple iPad 11 2025 256GB китайская версия','tablet')['region'],'china')
        self.assertNotEqual(attrs('Apple iPad 11 2025 256GB','tablet')['connectivity'],
                            attrs('Apple iPad 11 2025 256GB 5G','tablet')['connectivity'])
        self.assertNotEqual(attrs('Apple Watch Series 10 42mm','watch')['base'],
                            attrs('Apple Watch Series 10 46mm','watch')['base'])
