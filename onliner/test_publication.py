import unittest
from onliner.publication import build_payload, check_absent, position_verified, status_code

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

    def test_import_confirmation(self):
        p=build_payload(self.item())
        self.assertEqual(p['id'],'123')
        self.assertEqual(p['inStock'],'да')
        item={'productId':123,'id':'123','price':'1999.00','currency':'BYN','inStock':'да'}
        self.assertTrue(position_verified([item],p))
        self.assertFalse(position_verified([dict(item,price='2000.00')],p))
        self.assertFalse(position_verified([item,item],p))
        self.assertEqual(status_code({'status_code':'STATUS_OK'}),'STATUS_OK')
        self.assertEqual(status_code({'status':'STATUS_PROCESS_ERROR'}),'STATUS_PROCESS_ERROR')

    def test_batch_digest_changes_with_price(self):
        from onliner.publication import batch_digest
        x=self.item();x['id']=1
        before=batch_digest([x])
        x['manager_price_byn']='2001.00'
        self.assertNotEqual(before,batch_digest([x]))

    def test_mode(self):
        from unittest.mock import patch
        from onliner.publication import publication_mode
        with patch.dict('os.environ',{'ONLINER_PUBLISH_ENABLED':'1','ONLINER_PUBLISH_MODE':'iphone'},clear=True):
            self.assertEqual(publication_mode(),'iphone')
        with patch.dict('os.environ',{'ONLINER_PUBLISH_ENABLED':'1'},clear=True):
            self.assertEqual(publication_mode(),'pilot')
        with patch.dict('os.environ',{},clear=True):
            self.assertEqual(publication_mode(),'off')

    def test_position_diagnostics(self):
        from onliner.publication import position_differences
        p=build_payload(self.item())
        row={'productId':123,'id':123,'price':'1999,00','currency':'byn','inStock':True}
        self.assertEqual(position_differences([row],p),[])
        self.assertIn('наличие не подтверждено',position_differences([dict(row,inStock=False)],p))
        self.assertIn('id предложения отличается',position_differences([dict(row,id='other')],p))

    def test_verify_export_fallback(self):
        from unittest.mock import patch
        from onliner.publication import verify_export
        p=build_payload(self.item())
        row={'productId':123,'id':'123','price':'1999.00','currency':'BYN','inStock':'да'}
        with patch('onliner.publication.read_positions',side_effect=[[],[row]]) as read:
            self.assertEqual(verify_export(None,p),[])
            self.assertEqual(read.call_count,2)
        with patch('onliner.publication.read_positions',side_effect=[[],[]]):
            self.assertTrue(verify_export(None,p))

    def test_offer_plan(self):
        from onliner.publication import offer_plan
        p=build_payload(self.item())
        other={'productId':456,'id':'456'}
        self.assertEqual(offer_plan([other],[other],p)['mode'],'new')
        old=dict(p,price='2100.00')
        self.assertEqual(offer_plan([old],[old],p)['mode'],'update')
        self.assertEqual(offer_plan([p],[p],p)['mode'],'same')
        with self.assertRaises(ValueError):offer_plan([old],[other],p)
        with self.assertRaises(ValueError):offer_plan([old,old],[old,old],p)
        with self.assertRaises(ValueError):offer_plan([dict(old,unknown='x')],[dict(old,unknown='x')],p)
