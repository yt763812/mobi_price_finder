import json
import unittest
from unittest.mock import patch,MagicMock
from decimal import Decimal
import manufacturer_facts as mf
from onliner import procurement_shadow as sh, pricing


class ManufacturerFactsTests(unittest.TestCase):
    def setUp(self):
        rows=json.loads(mf.SEED_FILE.read_text())
        self.rows=[dict(mf.validate(x['data']),id=i+1) for i,x in enumerate(rows)]
        self.facts=mf.Facts(self.rows)

    def target(self,model,color,category,title=None):
        return dict(model=model,color=color,category=category,lookup={'title':title or model,
            'product_id':'1','section_id':'181'},legacy_stage='variant')

    def test_sim_literal_and_no_overwrite(self):
        t=self.target('Apple iPhone 16 nano-SIM 128GB','розовый','Мобильные телефоны')
        n='APPLE GSM Смартфон APPLE iPhone 16 128GB Pink, А3286'
        changed,used,_=self.facts.transform(t,n)
        self.assertEqual(changed,n+' nano-SIM')
        self.assertEqual(used[0]['field'],'sim')
        self.assertIsNone(self.facts.transform(t,n+' eSIM')[0])
        self.assertIsNone(self.facts.transform(t,n.replace('А3286','А32860'))[0])
        t['model']='Apple iPhone 16 Plus nano-SIM 128GB'
        self.assertIsNone(self.facts.transform(t,n)[0])

    def test_generation_and_code_rewrite_only_literal(self):
        t=self.target('Apple AirPods Max (с разъёмом USB Type-C)','фиолетовый','Наушники')
        n='Airpods Max (2024) Purple'
        self.assertEqual(self.facts.transform(t,n)[0],'AirPods Max (с разъёмом USB Type-C) Purple')
        self.assertIsNone(self.facts.transform(t,n.replace('2024','2020'))[0])
        t=self.target('OnePlus Watch Lite','черный','Умные часы')
        n='OnePlus Watch Lite OPWWE262 Black 🇪🇺'
        self.assertEqual(self.facts.transform(t,n)[0],'OnePlus Watch Lite  Black 🇪🇺')
        self.assertIsNone(self.facts.transform(t,n.replace('OPWWE262','OPWWE263'))[0])

    def test_palette_does_not_confuse_factory_colors(self):
        t=self.target('Apple iPhone 16 Plus nano-SIM 128GB','черный','Мобильные телефоны')
        self.assertTrue(self.facts.palette_conflict(t,'iPhone 16 Plus 128 Teal SIM+eSIM'))
        t=self.target('Samsung Galaxy Tab A11 4/64GB','серебристый','Планшеты')
        self.assertTrue(self.facts.palette_conflict(t,'Samsung Galaxy Tab A11 4/64Gb Wifi Gray'))

    def test_full_part_number_not_shortened(self):
        t=self.target('Apple iPad Pro 11" 2025 256GB','серебристый','Планшеты')
        name='iPad Pro 11” M5 256 Silver Wi-Fi [MDWL4]'
        self.assertNotIn('sku',[r['field'] for r in self.facts.matched(t,name)])
        self.assertIn('sku',[r['field'] for r in self.facts.matched(t,name.replace('MDWL4','MDWL4LL/A'))])

    def test_shadow_never_accepts_on_fact_alone(self):
        t=self.target('Apple iPhone 16 nano-SIM 128GB','розовый','Мобильные телефоны')
        o=dict(original_name='iPhone 16 128GB Pink A3286',price=100,currency='USD',
               tax_status='with_vat',supplier_id=1,supplier_name='Supplier',delivery_workdays=1,condition_tags=[])
        with patch.object(sh,'physical_check',return_value=None),patch.object(pricing,'offer_mismatch',side_effect=['SIM',None]):
            status,ex=sh.evaluate(t,o,Decimal(3),{},facts=self.facts,fact_only=True)
        self.assertEqual(status,'manufacturer_verified')
        self.assertEqual(ex['name'],o['original_name'])
        with patch.object(sh,'physical_check',return_value=None),patch.object(pricing,'offer_mismatch',side_effect=['SIM','RAM']):
            status,ex=sh.evaluate(t,o,Decimal(3),{},facts=self.facts,fact_only=True)
        self.assertEqual(status,'manufacturer_review')

    def test_seed_validation_rejects_bad_source(self):
        row={k:v for k,v in self.rows[0].items() if k!='id'}
        with self.assertRaises(ValueError):mf.validate(dict(row,source_url='http://example.org'))
        with self.assertRaises(ValueError):mf.validate(dict(row,field='storage'))


    def test_manufacturer_palette_accepts_distinct_marketing_labels(self):
        for color in ('полуночный','звездный свет','оранжевый'):
            t=self.target('Apple AirPods Max (с разъёмом USB Type-C)',color,'Наушники')
            self.assertTrue(self.facts.palette_conflict(t,'AirPods Max (2024) Blue'))
        t=self.target('Apple AirPods Max (с разъёмом USB Type-C)','синий','Наушники')
        self.assertFalse(self.facts.palette_conflict(t,'AirPods Max (2024) Blue'))
        self.assertTrue(self.facts.palette_conflict(t,'AirPods Max (2024) Midnight'))
        self.assertTrue(self.facts.palette_conflict(t,'AirPods Max (2024) Blue Orange'))
        data={k:v for k,v in self.rows[-1].items() if k!='id'}
        with self.assertRaises(ValueError):
            mf.validate(dict(data,value={'midnight':['blue'],'blue':['blue']}))
