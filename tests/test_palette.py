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

    def test_screenshots(self):
        for model, target, source, expected in [
            ('POCO X8 Pro 8/256GB','мятный','белый','conflict'),
            ('Samsung Galaxy S25 FE 256GB','черный','Navy','conflict'),
            ('Samsung Galaxy S25 FE 256GB','черный','Jetblack','verified'),
            ('Samsung Galaxy A57 8/256GB','фиолетовый','Lilac','likely'),
            ('POCO X8 Pro 8/256GB','мятный','Mint Green','verified'),
        ]:
            with self.subTest(model=model,source=source):
                cat='Мобильные телефоны'
                lookup=dict(status='exact',product_id='1',title=f'{model} ({target})')
                k=learning.family_scope(lookup,cat,model,target,7)
                base=k[3].split('|')[0]
                self.assertEqual(palette.advice(base,source,target)[0],expected)
                name=model.replace('FE 256GB','FE 8Gb 256Gb')+' ('+source+') IN'
                rule=dict(supplier_id=7,category=k[2],family=k[3],shop_color=k[4],
                          supplier_color=source.lower())
                def mismatch(value,decision=None):
                    rules,_=learning.load_rules([] if decision is None else [dict(rule,accepted=decision)])
                    return cr.pricing.offer_mismatch(dict(original_name=value,supplier_id=7),
                                                     model,target,cat,lookup,learned=rules)
                self.assertEqual(mismatch(name) is None,expected=='verified')
                self.assertEqual(mismatch(name,True) is None,expected!='conflict')
                self.assertIsNotNone(mismatch(name,False))
                self.assertIsNotNone(mismatch(name.replace('256','128'),True))

    def test_custom_palette(self):
        model='new phone'
        extra=palette.validate_colors(['Navy','White','Mint Green'])
        self.assertEqual(palette.advice(model,'white','мятный',extra)[0],'conflict')
        self.assertEqual(palette.advice(model,'mint green','мятный',extra)[0],'verified')
        self.assertEqual(palette.advice(model,'white','мятный')[0],'check')
        for bad in (['Navy','navy'],[''],['<script>'],['Red']*25,'White'):
            with self.assertRaises(ValueError):
                palette.validate_colors(bad)

    def test_edit_and_clear(self):
        from unittest.mock import patch, MagicMock
        groups=cr.group_rows([fixture()],{}, {})
        cr.decorate(groups,{})
        k,g=next(iter(groups.items()))
        conn=MagicMock()
        execute=conn.return_value.__enter__.return_value.execute
        with patch.object(cr,'read',return_value=(104,groups)):
            for colors,sql in [(['New Shade'],'INSERT'),([], 'DELETE')]:
                cr.decide(dict(job_id=104,key=g['key'],action='palette',colors=colors),1,conn)
                self.assertIn(sql,execute.call_args.args[0])
                self.assertEqual(execute.call_args.args[1][:2],k[2:4])

    def test_training_batch(self):
        for base,alt,color in [
            ('Xiaomi 17 Ultra','Green','звездно-зеленый'),
            ('Samsung Galaxy S25 Ultra','Gray','серый титан'),
            ('POCO F8 Ultra','Blue','синий джинс'),
            ('HONOR 600 Lite','серый','вельветовый серый'),
            ('Xiaomi Redmi Pad 2 Pro','Purple','лавандовый пурпур'),
            ('Xiaomi Redmi Pad 2 Pro','Gray','графитовый серый'),
        ]:
            with self.subTest(base=base,alt=alt):
                model=base+' 8/256GB'
                cat='Планшеты' if 'Pad' in base else 'Мобильные телефоны'
                lookup=dict(status='exact',product_id='1',title=f'{model} ({color})')
                def check(size,learned=None):
                    offer=dict(original_name=f'{base} 8/{size} {alt}',supplier_id=7)
                    return cr.pricing.offer_mismatch(offer,model,color,cat,lookup,learned=learned)
                self.assertIsNone(check(256))
                self.assertIsNotNone(check(128))
                rule=learning.scope(lookup,cat,model,color)
                row=dict(zip(('product_id','category','model','shop_color'),rule))
                denied,_=learning.load_rules([dict(row,accepted=False,supplier_color=alt.lower())])
                self.assertIsNotNone(check(256,denied))

    def test_exclusion_only(self):
        for base,alt,color in [
            ('Samsung Galaxy S25 Ultra','Gray','серебряный титан'),
            ('Samsung Galaxy S25 Ultra','Black','серый титан'),
            ('Samsung Galaxy S26','Sky Blue','лавандовый'),
            ('Samsung Galaxy S26 Ultra','White','лавандовый'),
            ('Samsung Galaxy A57','Navy','фиолетовый'),
            ('Google Pixel 10 Pro XL','Obsidian','фарфор'),
            ('Xiaomi Redmi Pad 2 Pro','Gray','серебристый'),
        ]:
            self.assertEqual(palette.advice(base,alt,color)[0],'conflict')
        self.assertNotEqual(palette.advice('Samsung Galaxy S26','Cobalt Violet','лавандовый')[0],'verified')
        self.assertEqual(palette.advice('Samsung Galaxy S25 Ultra','Black','черный титан')[0],'ambiguous')
        self.assertNotEqual(palette.advice('Unknown','Gray','серый титан')[0],'verified')
