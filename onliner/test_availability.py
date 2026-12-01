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


    def test_real_iphone_18_pro_2tb_and_report_columns(self):
        from onliner import comparison
        model='Apple iPhone 18 Pro eSim 2TB'
        key=candidate_key(model,'черный')
        rows=[dict(original_name='Apple iPhone 18 Pro eSIM 2Tb (Black) JP',
                   supplier_id=42,price=2386.63,currency='USD',condition_tags=[])]
        self.assertEqual(collect_matches(rows,{key})[key],{42})
        shops, catalog, excluded=comparison.build(
            [['Категория','Модель (карточка)','Цвет','Цена, BYN'],
             ['Мобильные телефоны',model,'черный',7620]],
            [['Раздел','Бренд','Модель','productId'],
             ['Мобильные телефоны','Apple','iPhone 18 Pro 256GB eSIM (черный)','1']],
            comparison.get_aliases(None))
        sheets,_,_=comparison.make_report(shops,catalog,excluded,{}, {})
        apply_filter(sheets,{key:{42}},date(2026,12,1))
        count=0
        for title, lines in sheets:
            if title not in ('Можно добавить','Проверить','Уже на Onliner'):
                continue
            self.assertEqual(len(lines[0]),len(set(lines[0])))
            for row in lines[1:]:
                self.assertEqual(len(row),len(lines[0]))
                if title!='Уже на Onliner':
                    self.assertEqual(dict(zip(lines[0],row))['Актуальных поставщиков'],1)
                    count+=1
        self.assertEqual(count,1)
