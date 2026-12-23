import unittest
from onliner.review_pipeline import reconcile, finalize

class ReviewPipelineTests(unittest.TestCase):
    def test_autopilot_reprices_only_exact_current_iphones_and_preserves_uncertain(self):
        header=['category','model','color','price','reason','Результат поиска в каталоге']
        def row(pid,model='Apple iPhone 17',brand='Apple',section='181'):
            return ['phones',model,'black',100,'legacy',dict(status='exact',product_id=pid,
                    manufacturer_name=brand,section_id=section)]
        sheets=[('Можно добавить',[header.copy(),row('1')]),
                ('Проверить',[header.copy(),row('2')]),
                ('Уже на Onliner',[header.copy(),row('3'),row('4','Samsung S25','Samsung'),
                                   row('5','Apple iPhone 13'),row('6','Apple iPad','Apple','140')])]
        reconcile(sheets,{'2','3','4','5','6'},autopilot=True)
        self.assertEqual([(r[-1]['product_id'],r[-1]['autopilot_intent']) for r in sheets[0][1][1:]],
                         [('1','new'),('3','update')])
        self.assertEqual(sheets[1][1][1][-1]['autopilot_intent'],'update')
        self.assertEqual([r[-1]['product_id'] for r in sheets[2][1][1:]],['4','5','6'])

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

    def test_prepare_all_brands_without_sending(self):
        header=['category','model','color','price','reason','Результат поиска в каталоге']
        def row(pid,brand,**extra):
            return ['phones',brand+' phone','black',100,'legacy',dict(status='exact',product_id=pid,
                    manufacturer_name=brand,section_id='181',**extra)]
        sheets=[('Можно добавить',[header.copy(),row('1','Samsung'),row('5','Honor',published_only=True)]),
                ('Проверить',[header.copy(),row('2','Xiaomi')]),
                ('Уже на Onliner',[header.copy(),row('3','Samsung'),row('4','Apple')])]
        reconcile(sheets,{'2','3','4'},publication=True,existing={'3':{'price':'1000','promo':'900','count':1}})
        self.assertEqual([(r[-1]['product_id'],r[-1]['publication_intent']) for r in sheets[0][1][1:]],
                         [('1','new'),('3','update'),('4','update')])
        self.assertEqual(sheets[0][1][2][-1]['existing_price'],'1000')
        self.assertEqual(sheets[1][1][1][-1]['status'],'unverified')
        self.assertEqual(sheets[1][1][2][-1]['publication_intent'],'update')
