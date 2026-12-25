import copy
import unittest
from unittest.mock import patch, MagicMock

import learning_webapp
from onliner import color_review as cr


def fixture(size=256,sid=7):
    name=f'Samsung Galaxy A56 5G 8/{size} Black'
    return dict(id=size,model=f'Samsung Galaxy A56 5G 8/{size}GB',category='Мобильные телефоны',
                color='графит',catalog_lookup=dict(status='exact',product_id=str(size),
                title=f'Galaxy A56 5G 8GB/{size}GB (графит)'),
                pricing=dict(color_suggestions=[dict(supplier_id=sid,color='black',name=name,
                 supplier='Test',price='100',currency='USD',days=1)]))


class ColorTests(unittest.TestCase):
    def test_group_scope(self):
        groups=cr.group_rows([fixture(),fixture(128),fixture(512,9)],{}, {})
        self.assertEqual(len(groups),2)
        g=next(iter(groups.values()))
        self.assertTrue(g['allowed'])
        self.assertEqual(g['cards'],2)
        self.assertEqual(g['scope'],'family')

    def test_unsafe(self):
        row=fixture()
        for name in ['Samsung Galaxy A56 5G 8/128 Black','Samsung Galaxy A56 5G 8/256 Black White']:
            row['pricing']['color_suggestions'][0]['name']=name
            self.assertFalse(next(iter(cr.group_rows([row],{},{}).values()))['allowed'])

    def test_revision(self):
        row=fixture()
        k,g=next(iter(cr.group_rows([row],{},{}).items()))
        changed=cr.group_rows([row],{},{k:dict(state='accepted',at='now')})[k]
        self.assertNotEqual(changed['key'],g['key'])
        self.assertEqual(changed['state'],'accepted')

    def test_manager(self):
        with self.assertRaises(PermissionError):
            learning_webapp.dispatch('/api/learning/color_decide',{},'45',False)

    def test_stale(self):
        groups=cr.group_rows([fixture()],{}, {})
        k,g=next(iter(groups.items()))
        with patch.object(cr,'read',return_value=(104,groups)):
            with self.assertRaises(ValueError):
                cr.decide(dict(job_id=103,key=g['key'],action='accept'),1,MagicMock())

    def test_unknown_phrase(self):
        row=fixture()
        ex=row['pricing']['color_suggestions'][0]
        ex.update(name='Samsung Galaxy A56 5G 8/256 (Lunar Mist)',color='lunar mist')
        self.assertFalse(next(iter(cr.group_rows([row],{},{}).values()))['allowed'])

    def test_scoped_translations(self):
        from onliner.finish_names import TRANSLATIONS, synonyms
        for model, rules in TRANSLATIONS.items():
            for source, target in rules.items():
                with self.subTest(model=model,source=source):
                    self.assertIn(source,synonyms(model,target))
                    self.assertIn(target,synonyms(model,source))
                    self.assertFalse(synonyms('another brand',source))
                    self.assertIn(source,cr.pricing._color_candidates(model,target,'smartphone',None))

    def test_real_pixel(self):
        model='Google Pixel 9 Pro XL 256GB'
        offer=dict(original_name='Google Pixel 9 Pro XL 16Gb 256Gb (Rose Quartz) US')
        lookup=dict(title='Pixel 9 Pro XL 16GB/256GB (розовый кварц)')
        for color in ('лесной орех','фарфор','розовый кварц'):
            reason=cr.pricing.offer_mismatch(offer,model,color,'Мобильные телефоны',lookup)
            self.assertEqual(reason is None,color=='розовый кварц')

    def test_block_conflicts(self):
        for target,source in [('лавандовый','Black'),('фарфор','Obsidian')]:
            self.assertTrue(cr.learning.obvious_conflict(target,source))

    def test_decide(self):
        groups=cr.group_rows([fixture()],{}, {})
        k,g=next(iter(groups.items()))
        conn=MagicMock()
        conn.return_value.__enter__.return_value.execute.return_value.fetchone.return_value=None
        with patch.object(cr,'read',return_value=(104,groups)):
            self.assertTrue(cr.decide(dict(job_id=104,key=g['key'],action='accept'),1,conn)['ok'])
