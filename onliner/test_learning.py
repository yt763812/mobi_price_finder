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
