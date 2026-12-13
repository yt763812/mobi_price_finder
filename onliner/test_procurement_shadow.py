import unittest
from unittest.mock import patch,MagicMock
from decimal import Decimal
from onliner import procurement_shadow as sh
from onliner import pricing


def target():
    return dict(category='Планшеты',model='Apple iPad Air 11 2026 512GB',color='серый',
                lookup=dict(status='exact',product_id='1',section_id='284',manufacturer_id='2',
                            title='Apple iPad Air 11 2026 Wi-Fi 512GB (серый)'),
                model_id='a'*64,legacy_stage='variant')


def offer(name='Apple iPad Air 11 2026 512GB WiFi Gray',days=1):
    return dict(original_name=name,supplier_id=1,supplier_name='Supplier',
                price=100,currency='USD',tax_status='with_vat',condition_tags=[],delivery_workdays=days)


class ShadowTests(unittest.TestCase):
    def test_same_variant_label_is_not_strict_verification(self):
        with patch.object(sh,'physical_check',return_value=None),patch.object(pricing,'offer_mismatch',return_value='модель'):
            status,result=sh.evaluate(target(),offer(),Decimal(3),{},review={'case_key':'a'})
        self.assertEqual(status,'reviewed_quote')
        self.assertEqual(result['legacy_reason'],'модель')
        self.assertEqual(result['cost_byn'],'300.00')

    def test_explicit_conflict_or_delivery_blocks_even_reviewed_pair(self):
        with patch.object(sh,'physical_check',return_value='explicit_conflict'):
            self.assertEqual(sh.evaluate(target(),offer(),3,{},review={'case_key':'a'}),('explicit_conflict',None))
        with patch.object(sh,'physical_check',return_value=None):
            self.assertEqual(sh.evaluate(target(),offer(days=3),3,{},review={'case_key':'a'}),('delivery',None))

    def test_review_must_be_current_scoped_model_and_color(self):
        t=target();k=sh.key(t['category'],t['model'],t['color'],('284/2','1'))
        c=dict(category=t['category'],target=t['model'],target_color=t['color'],scope='284/2',pid='1',
               target_model_id=t['model_id'],supplier_id=1,name=offer()['original_name'])
        self.assertEqual(sh.review_target({'snapshot':c},{k:t})[0],k)
        for change in (dict(target_color='silver'),dict(pid='2'),dict(target_model_id='b'*64)):
            self.assertEqual(sh.review_target({'snapshot':dict(c,**change)},{k:t}),(None,None))

    def test_color_rule_must_have_target_value_and_literal_source(self):
        t=target();o=offer('Apple iPad Air 11 2026 512GB WiFi Silver')
        r=dict(kind='attribute',field='color',canonical_value='gray',phrase='silver',id=7)
        with patch('onliner.learning.supplier_color',return_value='silver'),patch.object(sh,'physical_check',return_value=None),patch.object(pricing,'offer_mismatch',side_effect=['цвет',None]):
            status,result=sh.evaluate(t,o,3,{},rule=r)
        self.assertEqual(status,'color_rule_verified')
        self.assertEqual(result['name'],o['original_name'])
        self.assertIsNone(sh.color_rewrite(t,o,dict(r,canonical_value='white')))
        self.assertIsNone(sh.color_rewrite(t,o,dict(r,field='generation')))


    def test_shadow_never_modifies_report(self):
        import copy
        t=target()
        header=['Категория магазина','Модель магазина','Цвет магазина','Цена, BYN','Причина',
                'Результат поиска в каталоге','Рекомендация цены']
        sheets=[('Проверить',[header,[t['category'],t['model'],t['color'],1000,'test',t['lookup'],
                                      dict(status='no_offer',failure_stage='variant')]])]
        before=copy.deepcopy(sheets)
        c=dict(category=t['category'],target=t['model'],target_color=t['color'],scope='284/2',pid='1',
               target_model_id=t['model_id'],supplier_id=1,name=offer()['original_name'],supplier='Supplier')
        review=dict(case_key='k',revision=1,snapshot=c)
        def load(conn,targets):
            for x in targets.values():x['model_id']=t['model_id']
            return [review],[]
        with patch.object(sh,'load',side_effect=load),patch.object(sh,'query',return_value=[offer()]), \
             patch.object(sh.review_quality,'compare',return_value={'conflicts':[],'warnings':[]}), \
             patch.object(sh,'physical_check',return_value=None),patch.object(pricing,'offer_mismatch',return_value='модель'):
            result=sh.run(sheets,Decimal(3),{},MagicMock())
        self.assertEqual(sheets,before)
        self.assertEqual(result['cards'],{'reviewed_quote':1})
        self.assertEqual(result['examples'][0]['case_key'],'k')
