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
