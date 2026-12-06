import unittest
from onliner.competitor import exact_key,parse_positions,labels

class CompetitorTests(unittest.TestCase):
    def test_exact_key(self):
        data={'products':[{'id':1,'key':'wrong'},{'id':2,'key':'right'}]}
        self.assertEqual(exact_key(data,'2'),'right')
        self.assertIsNone(exact_key(data,'3'))

    def test_only_target_shop(self):
        def row(s,p):return {'shop':{'id':s},'price':{'currency':'BYN','amount':p}}
        data={'positions':[row(1,'100'),row(19936,'150')],'total':2}
        self.assertEqual(parse_positions(data,2)['price'],'150')
        self.assertEqual(parse_positions({'positions':[row(1,'100')],'total':1},2)['status'],'not_found')
        self.assertEqual(parse_positions({'positions':[row(1,'100')]},2)['status'],'unverified')
        with self.assertRaises(ValueError):parse_positions({'positions':[{'price':{'amount':'100','currency':'BYN'}}]},2)
    def test_label(self):
        item={'catalog_lookup':{'status':'exact','manufacturer_name':'Apple'},'pricing':{'recommended_byn':'200','competitor':{'shop_id':'19936','status':'found','price':'150'}}}
        self.assertIn('50.00 BYN',labels(item)[1])

    def test_list_and_shop_groups(self):
        row={'shop':{'id':19936},'price':{'currency':'BYN','amount':'123'}}
        self.assertEqual(parse_positions([row],2)['price'],'123')
        self.assertEqual(parse_positions({'shops':[{'id':19936,'positions':[{'price':row['price']}]}]},2)['price'],'123')
        self.assertEqual(parse_positions({'data':{'offers':[row]}},2)['price'],'123')
        with self.assertRaises(ValueError):parse_positions({'shops':[{'id':19936,'positions':[{'shop_id':2,'price':row['price']}]}]},2)

    def test_primary_extra_positions(self):
        def row(i,s,p):
            return {'id':i,'shop':{'id':s},'price':{'currency':'BYN','amount':p}}
        other=row(1,2,'100')
        target=row(2,19936,'150')
        data={'positions':{'primary':[other],'extra':[target],'original_positions_count':2,
                           'preview_limit':1,'min_price':{'currency':'BYN','amount':'100'}}}
        result=parse_positions(data,2)
        self.assertEqual(result['price'],'150')
        self.assertTrue(result['complete'])
        data['positions']['extra']=[]
        self.assertEqual(parse_positions(data,2)['status'],'unverified')
        data['positions']['original_positions_count']=1
        self.assertEqual(parse_positions(data,2)['status'],'not_found')
        data['positions']['primary']=[other,other]
        data['positions']['original_positions_count']=2
        self.assertEqual(parse_positions(data,2)['status'],'unverified')

    def test_all_brands(self):
        from unittest.mock import patch
        from onliner.competitor import annotate
        header=['Рекомендация цены','Результат поиска в каталоге']
        rows=[[{'status':'ok','recommended_byn':'1083.68'},
               {'status':'exact','manufacturer_name':'Xiaomi','product_id':'5339750','title':'Redmi Note 17 6GB/256GB'}],
              [{'status':'ok','recommended_byn':'200'},
               {'status':'exact','manufacturer_name':'Apple','product_id':'123','title':'iPhone'}],
              [{'status':'ok'},{'status':'not_found','manufacturer_name':'Samsung'}]]
        with patch('onliner.competitor.lookup',return_value={'shop_id':'19936','status':'found','price':'1000'}) as lookup, patch('onliner.competitor.time.sleep'):
            self.assertEqual(annotate([('Можно добавить',[header]+rows)]),{'found':2})
            self.assertEqual(lookup.call_count,2)
        self.assertIn('83.68 BYN',labels({'pricing':rows[0][0],'catalog_lookup':rows[0][1]})[1])
        self.assertNotIn('competitor',rows[2][0])

    def test_transient_failures_do_not_stop_remaining_products(self):
        from unittest.mock import patch
        import requests
        from onliner.competitor import annotate
        header=['Рекомендация цены','Результат поиска в каталоге']
        rows=[[{'status':'ok'},{'status':'exact','product_id':str(i),'title':'Device '+str(i)}] for i in range(1,5)]
        found={'shop_id':'19936','status':'found','price':'1000'}
        with patch('onliner.competitor.lookup',side_effect=[requests.ConnectTimeout(),requests.ConnectTimeout(),requests.ConnectTimeout(),found,found,found,found]) as lookup, patch('onliner.competitor.time.sleep'):
            self.assertEqual(annotate([('Можно добавить',[header]+rows)]),{'found':4})
            self.assertEqual(lookup.call_count,7)

    def test_rate_limit_stops_without_retry(self):
        from unittest.mock import patch
        from onliner.competitor import annotate
        header=['Рекомендация цены','Результат поиска в каталоге']
        rows=[[{'status':'ok'},{'status':'exact','product_id':str(i),'title':'Device '+str(i)}] for i in range(1,3)]
        with patch('onliner.competitor.lookup',side_effect=PermissionError('HTTP 429')) as lookup, patch('onliner.competitor.time.sleep'):
            self.assertEqual(annotate([('Можно добавить',[header]+rows)]),{'api_error':1,'not_checked':1})
            self.assertEqual(lookup.call_count,1)

    def test_on_demand_cache(self):
        from datetime import datetime,timezone,timedelta
        from onliner.competitor import cached
        now=datetime.now(timezone.utc)
        item={'pricing':{'competitor':{'shop_id':'19936','status':'found'}}}
        self.assertTrue(cached(item,now))
        item['pricing']['competitor'].update(status='api_error',checked_at=(now-timedelta(seconds=30)).isoformat())
        self.assertTrue(cached(item,now))
        item['pricing']['competitor']['checked_at']=(now-timedelta(minutes=3)).isoformat()
        self.assertFalse(cached(item,now))
        item['pricing']['competitor']['status']='not_checked'
        self.assertFalse(cached(item,now))
