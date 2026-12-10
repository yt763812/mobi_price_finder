import unittest
from supplier_recognition import Index,variant_evidence,sample_cases,evaluate_cases,MAX_MODELS,compare_replay


def row(mid,model,brand='Apple',category='Планшеты'):
    return dict(model_id=mid,model=model,brand=brand,category=category)


class SupplierRecognitionTests(unittest.TestCase):
    def setUp(self):
        self.index=Index([
            row('ipad','iPad Pro 11" 2025'),row('ipad13','iPad Pro 13" 2025'),
            row('air','iPad Air 11" 2026'),row('pods','AirPods Max (с разъёмом USB Type-C)',category='Наушники'),
            row('17','iPhone 17 Dual eSIM',category='Мобильные телефоны'),
            row('duo','iPhone Duo',category='Мобильные телефоны'),
            row('phoneair','iPhone Air',category='Мобильные телефоны'),
            row('future','ZX900',brand='FutureBrand',category='Холодильники'),
            row('futurepro','ZX900 Pro',brand='FutureBrand',category='Холодильники'),
            row('shark','Black Shark 6',brand='Xiaomi',category='Мобильные телефоны'),
        ])

    def find(self,name,mid):
        models,_=self.index.candidates(name)
        return next(m for m in models if m['model_id']==mid)

    def test_ipad_cpu_year_requires_review(self):
        name='Apple iPad Pro 11 M5 256 Silver Wi-Fi (MDWL4)'
        m=self.find(name,'ipad')
        self.assertIn('2025',m['missing_model_tokens'])
        self.assertIn('mdwl',m['remaining_tokens'])
        e=variant_evidence(name,m,{'capacity_gb_candidate':256,'literal_color':'silver'})
        self.assertEqual(e['status'],'review')
        self.assertIn('bare_capacity',e['hints'])
        self.assertIn('capacity',e['missing'])

    def test_iphone_esim_and_color(self):
        name='iPhone 17 512 Blue eSIM'
        m=self.find(name,'17')
        self.assertIn('dual',m['missing_model_tokens'])
        e=variant_evidence(name,m,{'capacity_gb_candidate':512,'literal_color':'light blue'})
        self.assertIn('color',e['conflicts'])

    def test_air_color_and_capacity(self):
        name='Apple iPhone Air 1024 Sky Blue (eSim)'
        m=self.find(name,'phoneair')
        e=variant_evidence(name,m,{'capacity_gb_candidate':1024,'literal_color':'white'})
        self.assertIn('color',e['conflicts'])
        self.assertIn('bare_capacity',e['hints'])
        self.assertEqual(variant_evidence('iPhone Air 1TB White',m,
            {'capacity_gb_candidate':1024,'literal_color':'white'})['conflicts'],[])

    def test_duo_never_infer_black(self):
        name='Смартфон iPhone Duo Black 512GB'
        m=self.find(name,'duo')
        self.assertIn('color',variant_evidence(name,m,{'literal_color':'dark blue'})['conflicts'])

    def test_airpods_connector(self):
        m=self.find('Airpods Max (2024) Purple','pods')
        self.assertIn('usb',m['missing_model_tokens'])
        self.assertEqual(variant_evidence('Airpods Max (2024) Purple',m,{'literal_color':'purple'})['status'],'review')

    def test_ipad_air_delivery_separate(self):
        name='Apple iPad Air 11" 2026 512GB (серый космос)'
        m=self.find(name,'air')
        self.assertEqual(variant_evidence(name,m,{'capacity_gb_candidate':512,
            'unresolved_variant_label':'серый космос'})['status'],'review')

    def test_unknown_brand_and_tiers(self):
        models,_=self.index.candidates('900 ZX FutureBrand')
        self.assertEqual(models[0]['model_id'],'future')
        self.assertIn('pro',self.find('900 ZX FutureBrand','futurepro')['missing_model_tokens'])
        self.assertEqual(self.index.candidates('900')[0],[])
        m=self.find('Xiaomi Black Shark 6','shark')
        self.assertIn('color',variant_evidence('Xiaomi Black Shark 6',m,{'literal_color':'black'})['missing'])

    def test_sample_deduplicates_and_counts_target_retrieval_only(self):
        source=dict(category='Планшеты',model='iPad Pro',color='silver',
            catalog_lookup=dict(product_id='10',section_id='1',manufacturer_id='2'),
            pricing=dict(fast_rejection_examples=[dict(name='Apple iPad Pro 11 M5 256 Silver',reason='модель')],
                         rejection_examples=[dict(name='Apple iPad Pro 11 M5 256 Silver')]))
        cases=sample_cases([source,source])
        self.assertEqual(len(cases),1)
        counts,examples=evaluate_cases(self.index,cases,{('1/2','10'):'ipad'})
        self.assertEqual(counts.get('target_top1',0)+counts.get('target_top8',0),1)
        self.assertEqual(examples[0]['target_model_id'],'ipad')
        self.assertEqual(evaluate_cases(self.index,cases,{})[0]['target_not_in_drafts'],1)

    def test_long_model_wins_over_generic_short_title(self):
        rows=[row('short'+str(i),'Tablet',brand='FutureBrand') for i in range(20)]
        rows += [row('correct','Tablet Pro 13 2025',brand='FutureBrand'),
                 row('wrong','Tablet Pro 11 2024',brand='FutureBrand')]
        index=Index(rows)
        models,_=index.candidates('FutureBrand Tablet Pro 13 2025 256GB')
        self.assertEqual(models[0]['model_id'],'correct')

    def test_compound_codes_and_reordered_model(self):
        index=Index([row('a','A56',brand='New'),row('b','A57',brand='New'),
                     row('c','ZX900',brand='FutureBrand')])
        self.assertEqual(index.candidates('A56')[0][0]['model_id'],'a')
        self.assertEqual(index.candidates('900 ZX FutureBrand')[0][0]['model_id'],'c')
        self.assertFalse(index.candidates('56')[0])

    def test_trace_does_not_change_results_and_separates_misses(self):
        index=Index(row(str(i),'Tablet '+str(i),brand='Brand') for i in range(40))
        query='Brand Tablet 15'
        base=index.candidates(query)
        trace={'target':'15'}
        self.assertEqual(index.candidates(query,trace=trace),base)
        self.assertEqual(trace['rank'],1)
        trace={'target':'39'}
        self.assertEqual(index.candidates(query,trace=trace),base)
        self.assertIn(trace['stage'],('top8','below_top8'))
        trace={'target':'absent'}
        self.assertEqual(index.candidates(query,trace=trace),base)
        self.assertEqual(trace['stage'],'no_posting')

    def test_replay_preserves_sample_and_excludes_changed_target(self):
        cases=[dict(scope='a',pid=str(i),name='test'+str(i),
                    target_model_id=str(i),status=status)
               for i,status in enumerate(('target_top1','target_not_retrieved','target_top8'))]
        after=[dict(cases[0],status='target_not_retrieved'),
               dict(cases[1],status='target_top8'),
               dict(cases[2],target_model_id='different')]
        result=compare_replay({'id':7,'examples':cases},after)
        self.assertEqual(result['comparable'],2)
        self.assertEqual(result['changed_targets'],1)
        self.assertEqual(result['improved'],1)
        self.assertEqual(result['regressed'],1)
        self.assertEqual(result['before_top8'],result['after_top8'])
        with self.assertRaises(ValueError):
            compare_replay({'id':7,'examples':cases},list(reversed(after)))

    def test_bounded_pool(self):
        index=Index(row(str(i),f'Brand Tablet {i}',brand='Brand') for i in range(1000))
        models,clipped=index.candidates('Brand Tablet 42')
        self.assertLessEqual(len(models),MAX_MODELS)
        self.assertTrue(clipped)
