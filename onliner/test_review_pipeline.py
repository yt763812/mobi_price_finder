import unittest
from onliner.review_pipeline import reconcile, finalize

class ReviewPipelineTests(unittest.TestCase):
    def test_exact_id_overrides_name_and_unresolved_retained(self):
        header=['category','model','color','price','reason','Результат поиска в каталоге']
        def row(pid,status='exact'):
            return ['phones','model','black',100,'legacy',dict(status=status,product_id=pid)]
        sheets=[('Можно добавить',[header.copy(),row('1'),row('2')]),
                ('Проверить',[header.copy()]),
                ('Уже на Onliner',[header.copy(),row('3'),row('4','not_found')])]
        stats=reconcile(sheets,{'1'})
        self.assertEqual(len(sheets[0][1]),2)
        self.assertEqual(len(sheets[1][1]),3)
        self.assertEqual(len(sheets[2][1]),2)
        self.assertEqual(stats['phones']['total'],4)
        self.assertEqual(stats['phones']['already_listed'],1)

    def test_no_price_moves_to_review(self):
        header=['category','model','color','price','reason','Рекомендация цены']
        sheets=[('Можно добавить',[header.copy(),['phones','m','black',100,'reason',{'status':'no_offer'}]]),
                ('Проверить',[header.copy()]),('Уже на Onliner',[header.copy()])]
        finalize(sheets)
        self.assertEqual(len(sheets[0][1]),1)
        self.assertEqual(len(sheets[1][1]),2)
