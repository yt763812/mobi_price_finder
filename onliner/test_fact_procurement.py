import copy
import json
import unittest
from decimal import Decimal
from unittest.mock import patch,MagicMock
from manufacturer_facts import Facts,validate,SEED_FILE
from onliner import fact_procurement as fp, procurement_shadow as sh, pricing, publication, store


def registry():
    return Facts([dict(validate(r['data']),id=i+1) for i,r in enumerate(json.loads(SEED_FILE.read_text()))])


def target(model='Apple iPhone 16 nano-SIM 128GB',color='розовый',category='Мобильные телефоны',pid='4622270',title='iPhone 16 128GB (розовый)'):
    return dict(model=model,color=color,category=category,
                lookup=dict(status='exact',product_id=pid,section_id='181',manufacturer_id='2',manufacturer_name='Apple',title=title),
                legacy_stage='variant')


def offer(name='APPLE GSM Смартфон APPLE iPhone 16 128GB Pink, А3286'):
    return dict(original_name=name,supplier_id=1,supplier_name='Supplier',price=100,currency='USD',
                tax_status='with_vat',condition_tags=[],delivery_workdays=1)


class FactProcurementTests(unittest.TestCase):
    def test_real_verified_iphone_and_wrong_color(self):
        t=target();facts=registry()
        proof=fp.verify(t,offer(),facts)
        self.assertEqual([x['field'] for x in proof],['sim'])
        for name in ('iPhone 16 128GB Black A3286','iPhone 16 256GB Pink A3286','iPhone 16 128GB Pink A3286 eSIM',
                     'iPhone 16 Plus 128GB Pink A3286','Case iPhone 16 128GB Pink A3286'):
            self.assertEqual(fp.verify(t,offer(name),facts),[],name)

    def test_real_watch_and_airpods(self):
        t=target('OnePlus Watch Lite','черный','Умные часы','5034110','OnePlus Watch Lite (черный)')
        self.assertTrue(fp.verify(t,offer('OnePlus Watch Lite OPWWE262 Black 🇪🇺'),registry()))
        t=target('Apple AirPods Max (с разъёмом USB Type-C)','фиолетовый','Наушники','4622546','AirPods Max (с разъёмом USB Type-C, фиолетовый)')
        self.assertTrue(fp.verify(t,offer('Airpods Max (2024) Purple'),registry()))
        self.assertFalse(fp.verify(t,offer('Airpods Max (2024) Purple Lightning'),registry()))

    def test_independent_conflicts_bare_capacity_and_color(self):
        t=target('Apple iPad Pro 11" 2025 512GB','серебристый','Планшеты','1','iPad Pro 11" 2025 512GB (Wi-Fi, серебристый)')
        fields=fp.conflicts(t,'Apple iPad Pro 11 M5 256 Space Black Cellular',registry())
        self.assertIn('storage',fields)
        self.assertIn('connectivity',fields)
        t=target('Apple iPhone 16 nano-SIM 128GB','ультрамарин')
        self.assertIn('color',fp.conflicts(t,'iPhone 16 128Gb Black A3286',registry()))

    def test_apply_only_verified_no_offer_and_no_review_group_promotion(self):
        t=target();q=pricing.quote(pricing.purchase(offer(),3),181,3)
        q.update(manufacturer_proof=fp.verify(t,offer(),registry()),verification='manufacturer_facts')
        h=['category','model','color','price','reason','Результат поиска в каталоге','Актуальных поставщиков','Рекомендация цены']
        row=[t['category'],t['model'],t['color'],1000,'test',t['lookup'],0,{'status':'no_offer','supplier_counts':{}}]
        k=sh.key(t['category'],t['model'],t['color'],sh.scope(t['lookup']))
        quotes={k:dict(quote=q,suppliers={1})}
        for title,expected in [('Можно добавить','candidate_group'),('Проверить','review_group')]:
            report=[(title,[h[:],copy.deepcopy(row)])]
            stats=fp.apply_verified(report,quotes,{})
            self.assertEqual(stats,{'priced':1,expected:1})
            self.assertEqual(report[0][1][1][-1]['status'],'ok')
            self.assertEqual(report[0][1][1][-2],1)
        report=[('Можно добавить',[h[:],copy.deepcopy(row),copy.deepcopy(row)])]
        self.assertEqual(fp.apply_verified(report,quotes,{}),{'duplicate_product_id':1})
        self.assertEqual(report[0][1][1][-1]['status'],'no_offer')

    def test_publication_rechecks_and_revoked_fact_blocks(self):
        t=target();o=offer();q=pricing.quote(pricing.purchase(o,3),181,3)
        q.update(manufacturer_proof=fp.verify(t,o,registry()),verification='manufacturer_facts')
        self.assertTrue(q['manufacturer_proof'])
        item=dict(model=t['model'],category=t['category'],color=t['color'],catalog_lookup=t['lookup'],pricing=q)
        conn=MagicMock()
        conn.return_value.__enter__.return_value.execute.return_value.fetchall.return_value=[o]
        import manufacturer_facts as mf
        all_rows=[dict(validate(r['data']),id=i+1) for i,r in enumerate(json.loads(SEED_FILE.read_text()))]
        with patch.object(store,'connect',conn),patch.object(store,'learned_colors',return_value=[]), \
             patch('price_history.get_bsb_usd_sale_rate',return_value=3),patch.object(mf,'load',return_value=all_rows):
            publication.verify_purchase(item)
            with patch.object(mf,'load',return_value=[]):
                with self.assertRaises(ValueError):publication.verify_purchase(item)
            conn.return_value.__enter__.return_value.execute.return_value.fetchall.return_value=[dict(o,price=101)]
            with self.assertRaises(ValueError):publication.verify_purchase(item)


    def test_radio_family_only_fact_cannot_enrich_offer(self):
        from manufacturer_facts import safe_variant_fact
        d=dict(kind='smartphone',model='Xiaomi Redmi Note 15',source_model='Xiaomi Redmi Note 15',
               selectors=['Xiaomi Redmi Note 15'],field='radio',value='5g',mode='append',replacement='',
               source_url='https://www.mi.com/global/product/redmi-note-15-5g/specs/',evidence='5G variant exists.')
        self.assertFalse(safe_variant_fact(d))
        self.assertTrue(safe_variant_fact(dict(d,selectors=['AB12345'])))
        t=target('Xiaomi Redmi Note 15 5G 6/128GB','черный','Мобильные телефоны','1','Redmi Note 15 5G 6/128GB (черный)')
        self.assertFalse(fp.verify(t,offer('Xiaomi Redmi Note 15 6/128 Black EU'),Facts([dict(validate(d),id=100)])))

    def test_palette_literal_rewrite_and_conflict(self):
        t=target('Apple AirPods Max (с разъёмом USB Type-C)','полуночный','Наушники','1','AirPods Max (с разъёмом USB Type-C, полуночный)')
        facts=registry()
        changed,used=facts.palette_rewrite(t,'AirPods Max (2024) Midnight')
        self.assertIn('полуночный',changed)
        self.assertEqual([x['field'] for x in used],['color'])
        for name in ('AirPods Max (2024) Blue','AirPods Max (2024) Midnight Black','AirPods Max (2024) Midnight Orange'):
            self.assertEqual(facts.palette_rewrite(t,name),(name,[]))
        self.assertFalse(fp.verify(t,offer('AirPods Max (2024) Midnight Lightning'),facts))

    def test_code_removal_preserves_other_tokens(self):
        t=target('JBL Tune 110','белый','Наушники','1','JBL Tune 110 (белый)')
        d=dict(kind='headphones',model='JBL Tune 110',source_model='JBL Tune 110',selectors=['JBLT110WHT'],
               field='model_code',value='JBLT110WHT',mode='replace',replacement='',
               source_url='https://jbl.com/test',evidence='Factory code for white model.')
        facts=Facts([dict(validate(d),id=100)])
        changed,used,_=facts.transform(t,'Наушники JBL Tune 110 / JBLT110WHT (белый)')
        self.assertNotIn('/',changed)
        self.assertIn('белый',changed)
        self.assertFalse(fp.verify(t,offer('JBL Tune 110 / JBLT110WHT (черный)'),facts))


    def test_scoped_palette_and_generation_full_verifier(self):
        facts=registry()
        t=target('Apple AirPods Max (с разъёмом USB Type-C)','полуночный','Наушники','1','AirPods Max (с разъёмом USB Type-C, полуночный)')
        proof=fp.verify(t,offer('AirPods Max (2024) Midnight'),facts)
        self.assertEqual({p['field'] for p in proof},{'connector','color'})
        for name in ('AirPods Max (2024) Blue','AirPods Max (2024) Midnight Orange','AirPods Max (2024) Midnight Lightning'):
            self.assertFalse(fp.verify(t,offer(name),facts),name)
        t=target('Apple iPad Pro 11" 2025 512GB','серебристый','Планшеты','2','iPad Pro 11" 2025 512GB (Wi-Fi, серебристый)')
        self.assertTrue(fp.verify(t,offer('iPad Pro 11 M5 512 silver Wi Fi'),facts))
        for name in ('iPad Pro 11 M5 256 silver Wi Fi','iPad Pro 11 M5 512 silver Cellular','iPad Pro 11 M5 512 black Wi Fi','iPad Pro 11 M5 512 silver'):
            self.assertFalse(fp.verify(t,offer(name),facts),name)
