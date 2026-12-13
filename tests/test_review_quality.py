import unittest
from unittest.mock import patch,MagicMock
import review_quality as q
import learning_analytics as a
import learning_webapp as web


def case(name,**kwargs):
    return dict(dict(target='Samsung Galaxy Tab A11 4/64GB',target_color='серебристый',
        category='Планшеты',supplier='Shop',supplier_id=17,target_model_id='a'*64,
        scope='284/1',pid='123',legacy_reason='цвет не подтверждён',days=1,
        name=name,official_title='Samsung Galaxy Tab A11 Wi-Fi SM-X130 4GB/64GB'),**kwargs)


def row(key,c,label='same_variant'):
    return dict(case_key=key,label=label,revision=1,snapshot=c)


class ReviewQualityTests(unittest.TestCase):
    def test_wifi_lte_conflict_with_full_title(self):
        c=case('Samsung Galaxy Tab A11 4/64Gb LTE Gray')
        self.assertEqual([x['field'] for x in q.compare(c)['conflicts']],['connectivity'])
        self.assertEqual(q.compare(case('Samsung Galaxy Tab A11 4/64Gb WiFi Gray'))['conflicts'],[])
        self.assertEqual(q.compare(case('Samsung Galaxy Tab A11 4/64Gb Gray'))['conflicts'],[])

    def test_explicit_memory_radio_code_region(self):
        c=case('Samsung Galaxy Tab A11 8/128Gb LTE SM-X135 China',
               official_title='Samsung Galaxy Tab A11 Wi-Fi SM-X130 4GB/64GB Global')
        self.assertEqual({x['field'] for x in q.compare(c)['conflicts']},
                         {'storage','ram','connectivity','code','region'})
        self.assertEqual(q.memory('Pad 1TB'),(None,1024))
        self.assertEqual(q.memory('Pad 2025 256'),(None,None))
        self.assertEqual(q.compare(case('Pad 2024',official_title='Pad 2025'))['conflicts'],[])
        self.assertEqual(q.compare(case('Pad 2024',official_title='Pad 2025'))['warnings'][0]['field'],'year')

    def test_bad_pair_cannot_support_color_rule(self):
        models={'a'*64:dict(model='galaxy tab a11 wi-fi sm-x130 4gb/64gb',brand='Samsung')}
        rows=[row('a',case('Samsung Galaxy Tab A11 4/64Gb WiFi Gray')),
              row('b',case('Samsung Galaxy Tab A11 4/64Gb LTE Gray'))]
        self.assertEqual(a.generate(rows,models,[])[0],[])

    def test_quality_report_does_not_claim_purchase(self):
        rows=[row('a',case('Galaxy Tab A11 4/64Gb LTE Gray')),
              row('b',case('Galaxy Tab A11 4/64Gb WiFi Gray')),
              row('c',case('Galaxy Tab A11 4/64Gb WiFi Gray',days=3)),
              row('d',case('Galaxy Tab A11 4/64Gb WiFi Gray',days=None)),
              row('e',case('Galaxy Tab A11 4/64Gb WiFi Gray'),'same_model')]
        r=q.report(rows)
        self.assertEqual(r['counts']['same_variant'],4)
        self.assertEqual(r['counts']['bucket_conflict'],1)
        self.assertEqual(r['counts']['bucket_identity_review'],1)
        self.assertEqual(r['counts']['bucket_delivery_slow'],1)
        self.assertEqual(r['counts']['bucket_delivery_unknown'],1)

    def test_server_rejects_conflict_before_saving(self):
        connect=MagicMock()
        c=case('Galaxy Tab A11 4/64Gb LTE Gray')
        with patch.object(web,'get_card',return_value=c),patch.object(web,'init') as init:
            with self.assertRaises(ValueError):
                web.decide(1,0,'key','same_variant',0,17,connect=connect)
            init.assert_not_called()
