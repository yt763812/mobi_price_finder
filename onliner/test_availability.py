import unittest
from datetime import date
from onliner.availability import candidate_key, collect_matches, apply_filter, old_iphone

class AvailabilityTests(unittest.TestCase):
    def test_exact_iphone_variant(self):
        key=candidate_key('Apple iPhone 12 mini 128GB','черный')
        rows=[dict(original_name='iPhone 12 mini 128GB Black',supplier_id=1,price=100,currency='USD'),
              dict(original_name='iPhone 12 mini 128GB Black',supplier_id=1,price=101,currency='USD'),
              dict(original_name='iPhone 12 mini 256GB Black',supplier_id=2,price=100,currency='USD'),
              dict(original_name='iPhone 12 mini 128GB White',supplier_id=3,price=100,currency='USD'),
              dict(original_name='iPhone 12 mini 128GB Black',supplier_id=4,price=100,currency='USD',is_fresh=False)]
        self.assertEqual(collect_matches(rows,{key})[key],{1})
        self.assertTrue(old_iphone(key,date(2026,12,1)))

    def test_filter_and_review(self):
        model='Apple iPhone 12 mini 128GB'
        key=candidate_key(model,'черный')
        headers=['Категория','Модель','Цвет','Цена','Причина']
        sheets=[('Можно добавить',[headers[:],['Телефоны',model,'черный',100,'new'],['Телефоны','Unknown device','',100,'new']]),('Проверить',[headers[:]])]
        counts=apply_filter(sheets,{key:{1,2}},date(2026,12,1))
        self.assertEqual(counts,{'old_review':1,'no_supplier':1})
        self.assertEqual(len(sheets[0][1]),1)
        self.assertEqual(sheets[1][1][1][-2:],[2,'old_review'])
