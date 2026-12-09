import unittest
from onliner.learning import scope, substitute_color, load_rules

class LearningTests(unittest.TestCase):
    def test_scope_and_negative_decision(self):
        lookup={'status':'exact','product_id':'123'}
        key=scope(lookup,'Мобильные телефоны','Redmi 17 4G 4/256GB','сиреневый')
        row=dict(zip(('product_id','category','model','shop_color'),key))
        row.update(supplier_color='purple',accepted=False)
        accepted,denied=load_rules([row])
        self.assertNotIn(key,accepted)
        self.assertIn('purple',denied[key])
        self.assertNotEqual(key,scope(dict(lookup,product_id='456'),'Мобильные телефоны','Redmi 17 4G 4/256GB','сиреневый'))
    def test_literal_substitution(self):
        self.assertEqual(substitute_color('Redmi 17 4/256 Purple 🇨🇳','purple','сиреневый'),
                         'Redmi 17 4/256 сиреневый 🇨🇳')
        self.assertEqual(substitute_color('Redmi 17 purple purple','purple','сиреневый'),'Redmi 17 purple purple')

    def test_obvious_color_conflicts(self):
        from onliner.learning import obvious_conflict
        self.assertTrue(obvious_conflict('чёрный','Green'))
        self.assertTrue(obvious_conflict('белый','Black'))
        self.assertFalse(obvious_conflict('серый','Grey'))
        self.assertFalse(obvious_conflict('сиреневый','Purple'))
        self.assertFalse(obvious_conflict('золотистый','золотой рассвет'))

    def test_bad_legacy_learning_is_not_used(self):
        key=scope({'status':'exact','product_id':'123'},'Телефоны','Model','черный')
        row=dict(zip(('product_id','category','model','shop_color'),key))
        row.update(supplier_color='green',accepted=True)
        accepted,denied=load_rules([row])
        self.assertNotIn(key,accepted)
        self.assertIn('green',denied[key])

    def test_named_color_conflicts(self):
        from onliner.learning import obvious_conflict
        for first,second in [('бирюзовый','Black'),('ультрамарин','Pink'),('пустынный титан','природный титан'),('лунный камень','Obsidian'),('голубой','Burgundy')]:
            self.assertTrue(obvious_conflict(first,second))
        self.assertFalse(obvious_conflict('бирюзовый','Teal'))


    def test_supplier_color_vocabulary(self):
        from onliner.learning import supplier_color, obvious_conflict
        for word in ('Desert','десерт','коричневый','коричнивый','Desert Titanium'):
            self.assertEqual(supplier_color('iPhone 16 Pro 256 '+word+' SIM+eSIM'),word.lower())
        self.assertFalse(obvious_conflict('пустынный титан','коричневый'))
        self.assertTrue(obvious_conflict('пустынный титан','природный титан'))
        self.assertIsNone(supplier_color('iPhone 16 Pro 256 Desert Black'))
        self.assertEqual(substitute_color('iPhone 16 Pro 256 чёрный','черный','black'),'iPhone 16 Pro 256 black')

    def test_short_distinctive_finish_not_broad_color(self):
        from onliner.pricing import offer_mismatch
        model='Apple iPhone 16 Pro nano-SIM 256GB'
        lookup={'status':'exact','product_id':'123','title':'iPhone 16 Pro 256GB (пустынный титан)'}
        for color in ('Desert','десерт','Desert Titanium'):
            self.assertIsNone(offer_mismatch({'original_name':'iPhone 16 Pro 256 '+color+' SIM+eSIM'},model,'пустынный титан','Мобильные телефоны',lookup))
        for color in ('Brown','коричневый','Natural Titanium','Black','Desert Black'):
            self.assertIsNotNone(offer_mismatch({'original_name':'iPhone 16 Pro 256 '+color+' SIM+eSIM'},model,'пустынный титан','Мобильные телефоны',lookup))
        self.assertIsNotNone(offer_mismatch({'original_name':'iPhone 16 Pro 512 Desert SIM+eSIM'},model,'пустынный титан','Мобильные телефоны',lookup))

    def test_family_learning_reused_only_for_same_supplier_and_model(self):
        from onliner.learning import family_scope, aliases_for
        from onliner.pricing import offer_mismatch
        cat='Мобильные телефоны'
        color='пустынный титан'
        model='Apple iPhone 16 Pro nano-SIM 256GB'
        lookup={'status':'exact','product_id':'123','title':'iPhone 16 Pro 256GB (пустынный титан)'}
        key=family_scope(lookup,cat,model,color,7)
        self.assertIsNotNone(key)
        _,sid,category,family,shop_color=key
        accepted,denied=load_rules([dict(supplier_id=sid,category=category,family=family,shop_color=shop_color,supplier_color='коричневый',accepted=True)])
        other_model='Apple iPhone 16 Pro eSIM 512GB'
        other_lookup=dict(lookup,product_id='456',title='iPhone 16 Pro Dual eSim 512GB (пустынный титан)')
        self.assertEqual(aliases_for(accepted,other_lookup,cat,other_model,color,7),{'коричневый'})
        self.assertEqual(aliases_for(accepted,other_lookup,cat,other_model,color,8),set())
        self.assertEqual(aliases_for(accepted,dict(lookup,title='iPhone 16 Pro Max 256GB (пустынный титан)'),cat,'Apple iPhone 16 Pro Max 256GB',color,7),set())
        row={'supplier_id':7,'original_name':'iPhone 16 Pro 512 коричневый eSIM'}
        self.assertIsNone(offer_mismatch(row,other_model,color,cat,other_lookup,learned=accepted))
        self.assertIsNotNone(offer_mismatch(dict(row,supplier_id=8),other_model,color,cat,other_lookup,learned=accepted))
        self.assertIsNotNone(offer_mismatch(dict(row,original_name='iPhone 16 Pro 256 коричневый eSIM'),other_model,color,cat,other_lookup,learned=accepted))
