import unittest
from unittest.mock import patch,MagicMock
import learning_analytics as a
import learning_webapp as web


def review(key,name,label='same_variant',mid='aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',sid=17,rev=1,status='target_top8'):
    return dict(case_key=key,label=label,revision=rev,snapshot=dict(
        supplier_id=sid,supplier='Shop',target_model_id=mid,name=name,
        target='FuturePad 2025',category='Tablets',target_color='silver',
        status=status,legacy_reason='generation'))


MODELS={'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa':dict(model='FuturePad 2025',brand='FutureBrand'), 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb':dict(model='Other',brand='FutureBrand')}


class AnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.rows=[review('a','FuturePad M5 256GB'),review('b','FuturePad M5 512GB','same_model')]

    def test_stats_use_label_not_legacy_target(self):
        rows=self.rows+[review('c','Other model','different_model'),review('d','Unknown','uncertain'),
                        review('e','Not reviewed','pending')]
        s=a.summarize(rows)
        self.assertEqual(s['reviewed'],4)
        self.assertEqual(s['counts']['same_model'],1)
        self.assertEqual(s['retrieval']['positive_top8'],2)
        self.assertEqual(s['retrieval']['negative_in_top8'],1)
        self.assertEqual(s['categories'][0]['total'],5)

    def test_repeated_distinct_names_propose_literal_scope(self):
        p,_=a.generate(self.rows,MODELS,[])
        self.assertEqual(len(p),1)
        self.assertEqual(p[0]['phrase'],'futurepad m5')
        self.assertEqual(p[0]['supplier_id'],17)
        self.assertEqual(p[0]['support_count'],2)
        self.assertEqual(p[0]['distinct_names'],2)
        self.assertNotEqual(p[0]['id'],a.generate([self.rows[0],dict(self.rows[1],revision=2)],MODELS,[])[0][0]['id'])

    def test_same_name_repeated_is_not_independent_support(self):
        p,_=a.generate([self.rows[0],review('b','FuturePad M5 256GB')],MODELS,[])
        self.assertEqual(p,[])

    def test_negative_or_ambiguous_evidence_blocks(self):
        for label,mid in [('different_model','aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'),('uncertain','aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'),('same_variant','bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb')]:
            p,blocked=a.generate(self.rows+[review('c','FuturePad M5 1024GB',label,mid)],MODELS,[])
            self.assertFalse(any(x['model_id']=='aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa' for x in p))
            self.assertGreater(blocked.get('review_conflict',0),0)

    def test_supplier_scope_and_existing_rule(self):
        p,_=a.generate(self.rows+[review('c','FuturePad M5 1024GB','different_model',sid=18)],MODELS,[])
        self.assertEqual(len(p),1)
        p,_=a.generate(self.rows,MODELS,[dict(kind='model_alias',supplier_id=0,phrase='futurepad m5')])
        self.assertEqual(p,[])

    def test_manager_cannot_approve(self):
        with patch.object(a,'approve') as approve:
            with self.assertRaises(PermissionError):
                web.dispatch('/api/learning/approve_proposal',{},'42',False)
            approve.assert_not_called()

    def test_approval_revalidates_current_proposal(self):
        connect=MagicMock()
        p=a.generate(self.rows,MODELS,[])[0][0]
        with patch.object(a,'current_rows',return_value=(self.rows,False)),patch.object(a,'build',return_value=({},{})),patch.object(a.knowledge,'accept_in_transaction') as accept:
            with self.assertRaises(ValueError):
                a.approve(p['id'],'Проверено по каталогу',42,connect=connect)
            accept.assert_not_called()
        with patch.object(a,'current_rows',return_value=(self.rows,False)),patch.object(a,'build',return_value=([p],{})),patch.object(a.knowledge,'accept_in_transaction',return_value={'id':5}) as accept:
            self.assertEqual(a.approve(p['id'],'Проверено по каталогу',42,connect=connect)['id'],5)
            self.assertEqual(accept.call_args.args[1]['supplier_id'],17)
            self.assertIn(p['id'],accept.call_args.args[1]['evidence'])
