import unittest
from unittest.mock import Mock, patch

from product_matching import ProductIdentity, Candidate, CandidateIndex, compare, model_key
from onliner import catalog_lookup as cat
from onliner import matching_shadow


def phone(base='Acme Nova 42 Pro', **kwargs):
    values = dict(storage=256, ram=8, color='black', radio='5g')
    values.update(kwargs)
    return ProductIdentity.from_fields('smartphone', base, **values)


class MatchingCoreTests(unittest.TestCase):
    def test_unknown_models_and_spelling(self):
        self.assertEqual(compare(phone('Acme Z99 Pro'),phone('Acme Z 99 Pro',color='чёрный')).status,'exact')
        self.assertNotEqual(model_key('Acme Z99 Pro'),model_key('Acme Z99 Pro+'))

    def test_conflicts_never_match(self):
        for other, field in (
            (phone('Acme Nova 42 Pro Max'),'model'),
            (phone('Acme Nova 43 Pro'),'model'),
            (phone(storage=128),'storage'), (phone(ram=12),'ram'),
            (phone(radio='4g'),'radio'), (phone(color='graphite'),'color'),
            (phone(blocked=True),'condition_or_type'),
        ):
            with self.subTest(field=field):
                evidence = compare(phone(),other)
                self.assertEqual(evidence.status,'conflict')
                self.assertIn(field,evidence.conflicts)
        self.assertIn('factory_code',compare(phone(codes=['SM-A123']),phone(codes=['SM-A124'])).conflicts)

    def test_missing_is_not_conflict_or_match(self):
        result = compare(phone(),phone(ram=None,radio=None))
        self.assertEqual(result.status,'uncertain')
        self.assertEqual(set(result.missing),{'ram','radio'})

    def test_candidate_index_and_ambiguity(self):
        idx = CandidateIndex()
        idx.add(Candidate('1','Nova 42 Pro',phone()))
        idx.add(Candidate('2','Nova 42 Pro Max',phone('Acme Nova 42 Pro Max')))
        idx.add(Candidate('3','Nova 42 Pro 128',phone(storage=128)))
        self.assertEqual(idx.find(phone())['product_id'],'1')
        idx.add(Candidate('4','Nova 42 Pro unknown RAM',phone(ram=None)))
        self.assertEqual(idx.find(phone())['status'],'ambiguous')
        self.assertNotIn('product_id',idx.find(phone()))

    def test_fuzzy_is_diagnostic_only(self):
        idx = CandidateIndex()
        idx.add(Candidate('1','Nova 42 Pro',phone()))
        result = idx.find(phone('Acme Nvoa 42 Pro'))
        self.assertEqual(result['status'],'not_found')
        self.assertEqual(result['options'][0]['product_id'],'1')
        self.assertIn('model',result['options'][0]['conflicts'])

    def test_no_truncation_of_exact_variants(self):
        idx = CandidateIndex()
        for i in range(50):
            idx.add(Candidate(str(i),str(i),phone(storage=128)))
        idx.add(Candidate('a','match',phone()))
        idx.add(Candidate('b','second match',phone()))
        self.assertEqual(idx.find(phone(),limit=1)['exact_count'],2)
        self.assertEqual(idx.find(phone(),limit=1)['status'],'ambiguous')

    def test_sim_and_region_are_not_guessed(self):
        p = matching_shadow.from_catalog_attrs('Apple iPhone 99 256GB',{'base':'apple iphone 99','storage':256,'sim':'physical','region':'global'},'black')
        self.assertIsNone(p.sim)
        self.assertIsNone(p.region)
        self.assertEqual(compare(p,p,required=matching_shadow.required_fields(p)).status,'uncertain')

    def test_shadow_does_not_change_legacy_result(self):
        session=Mock()
        responses=[{'1':'Мобильные телефоны'},{'2':'Acme'},{'3':'Nova 42 Pro 8GB/256GB 5G (black)'}]
        session.get.side_effect=[Mock(json=Mock(return_value=x)) for x in responses]
        with patch.dict('os.environ',{'ONLINER_MATCHING_SHADOW':'1'}):
            result=cat.Catalog(session).resolve('Мобильные телефоны','Acme Nova 42 Pro 8GB/256GB 5G','black')
        self.assertEqual(result['status'],'exact')
        self.assertEqual(result['product_id'],'3')
        self.assertEqual(result['matching_shadow']['product_id'],'3')

    def test_summary_separates_disagreement(self):
        rows=[['category','model','color','Результат поиска в каталоге'],
              ['Мобильные телефоны','Acme X99','black',{'status':'exact','product_id':'1','matching_shadow':{'status':'ambiguous','options':[{'missing':['ram']}]}}]]
        counts,reasons,examples=matching_shadow.summarize([('Проверить',rows)])
        self.assertEqual(counts['old_exact_needs_review'],1)
        self.assertEqual(reasons,{'ram':1})
        self.assertEqual(len(examples),1)
