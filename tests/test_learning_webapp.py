import unittest
from unittest.mock import patch,MagicMock
import learning_webapp as app


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.example=dict(scope='1/2',pid='3',target_model_id='a'*64,target='FuturePad',
                          target_color='black',category='Tablets',supplier='shop',
                          name='FuturePad 256GB',legacy_reason='color',status='target_top8')
        self.run=dict(id=7,job_id=68,summary={},examples=[self.example])
        self.connect=MagicMock()
        self.conn=self.connect.return_value.__enter__.return_value

    def test_pair_key_separates_variants_and_supplier(self):
        key=app.case_key(self.example,17)
        self.assertNotEqual(key,app.case_key(dict(self.example,target_color='white'),17))
        self.assertNotEqual(key,app.case_key(self.example,18))
        self.assertNotEqual(key,app.case_key(dict(self.example,name='FuturePad 512GB'),17))

    def test_stale_card_and_forged_key(self):
        with patch.object(app,'latest',return_value=self.run),patch.object(app,'suppliers',return_value={'shop':17}):
            with self.assertRaises(ValueError):app.get_card(self.conn,6,0,'fake')
            with self.assertRaises(ValueError):app.get_card(self.conn,7,0,'fake')
            self.assertEqual(app.get_card(self.conn,7,0,app.case_key(self.example,17))['supplier_id'],17)

    def test_manager_cannot_write_rules(self):
        for path in ('/api/learning/rule','/api/learning/revoke'):
            with patch.object(app,'save_rule') as save,patch.object(app.knowledge,'revoke') as revoke:
                with self.assertRaises(PermissionError):app.dispatch(path,{},'17',False)
                save.assert_not_called();revoke.assert_not_called()

    def test_decision_is_atomic_and_undo_preserves_history(self):
        card=app.cards(self.run,{'shop':17})[0]
        self.conn.execute.return_value.fetchone.return_value=None
        with patch.object(app,'get_card',return_value=card),patch.object(app,'init'), \
             patch.object(app.quality,'inspect_cases',return_value=[{'conflicts':[]}]):
            result=app.decide(7,0,card['key'],'different_model',0,17,connect=self.connect)
            self.assertEqual(result['revision'],1)
            sql=[c.args[0] for c in self.conn.execute.call_args_list]
            self.assertTrue(any('INSERT INTO product_review_history' in x for x in sql))
            self.conn.execute.return_value.fetchone.return_value={'label':'different_model','revision':1}
            with self.assertRaises(ValueError):
                app.decide(7,0,card['key'],'same_variant',0,17,connect=self.connect)
            result=app.decide(7,0,card['key'],'pending',1,17,connect=self.connect)
            self.assertEqual(result['revision'],2)

    def test_no_auto_rule_on_decision(self):
        with patch.object(app,'decide',return_value={'label':'same_variant'}) as decide,patch.object(app,'save_rule') as save:
            app.dispatch('/api/learning/decide',dict(run_id=1,index=0,key='k',label='same_variant',revision=0),'17',False)
            decide.assert_called_once();save.assert_not_called()

    def test_empty_queue(self):
        with patch.object(app,'latest',return_value=None):
            self.assertEqual(app.queue(connect=self.connect)['cards'],[])
