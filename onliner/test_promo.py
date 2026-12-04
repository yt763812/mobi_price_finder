import unittest
from decimal import Decimal as D
from onliner.promo import parse_settings,tier,promo_quote
from onliner.publication import build_payload,batch_digest,payload_matches

class PromoTests(unittest.TestCase):
    def item(self):
        return {'id':1,'status':'approved','model':'Apple iPhone 18 Pro','catalog_lookup':{'status':'exact','product_id':'123','title':'iPhone 18 Pro','manufacturer_name':'Apple','section_id':'181'},'pricing':{'status':'ok','recommended_byn':'6464.76','cost_byn':'5535.75','raw_usd':'1525.00'}}
    def test_tiers(self):
        self.assertEqual([tier(D(x)) for x in ('200','200.01','400','400.01','799.99','800')],[0,1,1,2,2,3])
    def test_promo(self):
        x=self.item(); settings=parse_settings(['5','4','3','3'])
        p=build_payload(x,settings)
        self.assertEqual(p['pricePromo'],'6270.82')
        self.assertTrue(payload_matches(x,p))
        self.assertNotEqual(batch_digest([x],settings),batch_digest([x]))
        with self.assertRaises(ValueError):build_payload(x,parse_settings(['5','4','3','50']))
    def test_inputs(self):
        for bad in ('-1','100','NaN','1.001'):
            with self.assertRaises(ValueError):parse_settings(['0','0','0',bad])
