import unittest
from unittest.mock import patch
from manufacturer_facts import Facts
from onliner import bulk_procurement as b


def offer(name='OnePlus Watch Lite OPWWE999 Black',sid=1):
    return dict(original_name=name,supplier_id=sid,supplier_name='Supplier',price=100,
                currency='USD',tax_status='with_vat',condition_tags=[],delivery_workdays=1,legacy_reason='модель/дополнительные обозначения')


def target():
    return dict(category='Умные часы',model='OnePlus Watch Lite',color='черный',
                lookup=dict(product_id='1',section_id='140',manufacturer_id='2',title='OnePlus Watch Lite (черный)',status='exact'),
                legacy_stage='variant',samples=[offer()])


class BulkTests(unittest.TestCase):
    def test_samples_prefer_comparable_variant_and_distinct_suppliers(self):
        s=b.Samples()
        for sid,storage in [(1,128),(2,512),(3,256),(4,256)]:
            s.add(0,'reason',offer('name '+str(sid),sid),{'storage':storage},{'storage':256})
        self.assertEqual({x['supplier_id'] for x in s.get(0)},{3,4})
        s.add(0,'another',offer('name 5',5),None,None)
        self.assertEqual(len(s.get(0)),3)

    def test_code_hypothesis_requires_full_strict_recheck(self):
        t=target()
        result=b.hypothesis(t,offer(),'OPWWE999',None,{},Facts([]))
        self.assertIsNotNone(result)
        self.assertEqual(result[0]['field'],'model_code')
        self.assertIsNone(b.hypothesis(t,offer('OnePlus Watch Lite OPWWE999 Silver'),'OPWWE999',None,{},Facts([])))
        self.assertIsNone(b.hypothesis(t,offer('OnePlus Watch Lite OPWWE999 OPWWE999 Black'),'OPWWE999',None,{},Facts([])))

    def test_all_targets_counted_and_conflicts_not_proposed(self):
        a=target()
        c=dict(a,color='серебристый',lookup=dict(a['lookup'],product_id='2'))
        z=dict(a,samples=[],lookup=dict(a['lookup'],product_id='3'))
        summary,groups,proposals=b.analyze([a,c,z],{}, {},Facts([]),3)
        self.assertEqual(summary['targets'],3)
        self.assertEqual(summary['cards_analyzed'],3)
        self.assertEqual(summary['without_samples'],1)
        self.assertEqual(summary['proposal_cards'],1)
        self.assertEqual(len(proposals),1)
        self.assertEqual(proposals[0]['cards'],1)
        self.assertEqual(sum(g['pairs'] for g in groups),2)

    def test_batch_payload_requires_each_source_and_unique_id(self):
        with self.assertRaises(ValueError):b.approve_batch(1,[{'id':'a'*64}],1)
        x=dict(id='a'*64,source_url='https://example.org',evidence='test evidence')
        with self.assertRaises(ValueError):b.approve_batch(1,[x,x],1)
