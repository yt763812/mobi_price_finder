import unittest
from onliner.publication import build_payload, check_absent

class PublicationTests(unittest.TestCase):
    def item(self):
        return {'status':'approved','model':'Apple iPhone 17','catalog_lookup':{'status':'exact','product_id':'123','title':'iPhone 17 (black)','manufacturer_name':'Apple','section_id':'181'},'pricing':{'status':'ok','recommended_byn':'2000.00'},'manager_price_byn':'1999.00'}
    def test_payload(self):
        p=build_payload(self.item())
        self.assertEqual(p['price'],'1999.00')
        self.assertEqual(p['deliveryTownTime'],1)
        self.assertEqual(p['deliveryCountryTime'],3)
        self.assertEqual(p['hasOnlinerPrime'],'нет')
    def test_existing(self):
        p=build_payload(self.item())
        with self.assertRaises(ValueError):check_absent([{'productId':123}],p)
        with self.assertRaises(ValueError):check_absent([],p)
        check_absent([{'productId':456,'id':'other'}],p)
    def test_not_approved(self):
        x=self.item();x['status']='pending'
        with self.assertRaises(ValueError):build_payload(x)
