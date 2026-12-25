import unittest
from .test_color_review import fixture
from onliner import color_review as cr, learning, palette


class PaletteTests(unittest.TestCase):
    def test_evidence(self):
        for (model,alias),color in palette.VERIFIED.items():
            self.assertEqual(palette.advice(model,alias,color)[0],'verified')
            self.assertTrue(palette.PALETTES[model]['source'].startswith('https://'))
        self.assertEqual(palette.advice('honor x9d','gold','бежевый')[0],'ambiguous')
        self.assertEqual(palette.advice('samsung galaxy tab s11','gray','серебристый')[0],'conflict')
        self.assertEqual(palette.advice('unknown','orange','космический оранжевый')[0],'check')

    def test_scope_and_refusal(self):
        row=fixture()
        args=(row['catalog_lookup'],row['category'],row['model'],row['color'])
        k=learning.family_scope(*args,7)
        rule=dict(supplier_id=0,category=k[2],family=k[3],shop_color=k[4],
                  supplier_color='black',accepted=True)
        rules,_=learning.load_rules([rule,dict(rule,supplier_id=7,accepted=False)])
        self.assertEqual(learning.aliases_for(rules,*args,9),{'black'})
        self.assertFalse(learning.aliases_for(rules,*args,7))
        self.assertFalse(learning.aliases_for(rules,{},*args[1:],9))

    def test_shared_decision(self):
        rows=[fixture(),fixture(512,9)]
        groups=cr.group_rows(rows,{}, {})
        cr.decorate(groups,{})
        self.assertTrue(all(g['wide'] for g in groups.values()))
        k=next(iter(groups))
        decisions={k:dict(state='rejected')}
        groups=cr.group_rows(rows,{},decisions)
        cr.decorate(groups,decisions)
        self.assertFalse(any(g['wide'] for g in groups.values()))
        broad=(*learning.all_suppliers(k[:-1]),k[-1])
        cr.decorate(groups,{broad:dict(state='accepted')})
        self.assertTrue(any(g.get('covered') for g in groups.values()))
