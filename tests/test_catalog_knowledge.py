import unittest
from catalog_knowledge import Knowledge,validate,groups
from supplier_recognition import Index,variant_evidence,evaluate_cases


def rule(mid='model',supplier=17,phrase='FuturePad M5',kind='model_alias',rid=1):
    return dict(id=rid,kind=kind,model_id=mid,supplier_id=supplier,phrase=phrase.casefold(),
                field='cpu',canonical_value='M5',evidence='verified source')


def row(mid,model):
    return dict(model_id=mid,model=model,brand='FutureBrand',category='Планшеты')


class KnowledgeTests(unittest.TestCase):
    def test_scope_and_boundaries(self):
        k=Knowledge([rule()])
        self.assertEqual(k.alias_target('FuturePad M5 256',17),('model',[1]))
        self.assertEqual(k.alias_target('FuturePad M5 256',18),(None,[]))
        self.assertEqual(k.alias_target('FuturePad M5 256'),(None,[]))
        self.assertEqual(k.alias_target('FuturePad M50',17),(None,[]))

    def test_overlapping_aliases_do_not_choose(self):
        k=Knowledge([rule(),rule('other',0,'FuturePad M5 256',rid=2)])
        self.assertEqual(k.alias_target('FuturePad M5 256',17),(None,[]))

    def test_alias_retrieves_model_without_claiming_variant(self):
        index=Index([row('model','FuturePad 2025'),row('other','FuturePad M5')],[rule()])
        normal,_=index.candidates('FuturePad M5 256GB')
        learned,_=index.candidates('FuturePad M5 256GB',supplier_id=17)
        self.assertEqual(normal[0]['model_id'],'other')
        self.assertEqual(learned[0]['model_id'],'model')
        self.assertEqual(learned[0]['knowledge_rule_ids'],[1])
        self.assertIn('2025',learned[0]['missing_model_tokens'])
        self.assertEqual(variant_evidence('FuturePad M5 256GB',learned[0],
                         {'capacity_gb_candidate':512})['status'],'conflict')

    def test_attribute_facts_not_aliases(self):
        k=Knowledge([rule(kind='attribute')])
        self.assertEqual(len(k.matches('FuturePad M5',17)),1)
        self.assertEqual(k.alias_target('FuturePad M5',17),(None,[]))

    def test_validation(self):
        mid='a'*64
        self.assertEqual(validate(mid,17,'model_alias',' FuturePad M5 ','checked source')['phrase'],'futurepad m5')
        for phrase in ('512','M5',''):
            with self.assertRaises(ValueError):validate(mid,17,'model_alias',phrase,'checked source')
        with self.assertRaises(ValueError):validate(mid,17,'attribute','M5','checked source')
        self.assertEqual(validate(mid,0,'attribute','M5','checked source',field='cpu',value='M5')['field'],'cpu')

    def test_grouping_is_not_confirmation(self):
        case=dict(target_model_id='model',supplier='shop',target='FuturePad',category='Планшеты',
                  name='FuturePad M5',legacy_reason='модель',status='target_not_retrieved')
        result=groups([case,dict(case,name='FuturePad M5 512')])
        self.assertEqual(len(result),1)
        self.assertEqual(len(result[0]['names']),2)
        self.assertEqual(result[0]['misses'],2)
        self.assertNotIn('active',result[0])

    def test_replay_without_supplier_does_not_apply_scoped_rule(self):
        index=Index([row('model','FuturePad 2025'),row('other','FuturePad M5')],[rule()])
        cases=[dict(scope='a',pid='1',name='FuturePad M5',supplier='shop')]
        a,_=evaluate_cases(index,cases,{('a','1'):'model'})
        b,_=evaluate_cases(index,cases,{('a','1'):'model'},{'shop':17})
        self.assertEqual(a.get('knowledge_used',0),0)
        self.assertEqual(b['knowledge_used'],1)
        self.assertEqual(b['target_top1'],1)
