import unittest
from onliner.publication import build_payload, check_absent, position_verified, status_code

class PublicationTests(unittest.TestCase):
    def test_import_stock_warning_is_published(self):
        from onliner.publication import import_outcome
        diff=['весь прайс: наличие не подтверждено','раздел: наличие не подтверждено']
        self.assertEqual(import_outcome('STATUS_OK',diff)[0],'verified')
        self.assertIn('наличие требует проверки',import_outcome('STATUS_OK',diff)[1])
        self.assertEqual(import_outcome('STATUS_OK',diff+['цена отличается'])[0],'review_required')
        self.assertEqual(import_outcome('STATUS_ERROR',diff)[0],'import_error')
        self.assertEqual(import_outcome('STATUS_OK',diff[:1])[0],'review_required')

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



    def test_batch_single_patch_and_individual_block(self):
        from unittest.mock import patch, MagicMock
        from onliner import publication as pub
        import uuid
        rows=[dict(id=i,product_id=str(i)) for i in range(1,21)]
        payloads=[dict(productId=i,price='2000.00') for i in range(1,21)]
        prepared=list(zip(rows[1:],payloads[1:]))
        iid=str(uuid.uuid4())
        session=MagicMock()
        session.__enter__.return_value=session
        session.patch.return_value.status_code=202
        session.patch.return_value.json.return_value={'id':iid}
        with patch.object(pub,'claim_batch',return_value=rows), \
             patch.object(pub.requests,'Session',return_value=session), \
             patch.object(pub.exporter,'API_BASE','https://example.invalid',create=True), \
             patch.object(pub.cat,'Catalog',create=True),patch.object(pub,'authorize') as auth, \
             patch.object(pub,'read_positions',return_value=[]) as read, \
             patch('onliner.store.current_job',return_value={'id':1},create=True), \
             patch.object(pub,'prepare_one',side_effect=[ValueError('locked')]+payloads[1:]), \
             patch.object(pub,'finish') as finish,patch.object(pub,'mark_sending',return_value=prepared), \
             patch.object(pub,'update_outcomes') as outcome:
            self.assertTrue(pub.process_one())
            auth.assert_called_once()
            read.assert_called_once()
            finish.assert_called_once()
            self.assertEqual(finish.call_args.args[:2],(1,'blocked'))
            session.patch.assert_called_once()
            self.assertEqual(session.patch.call_args.kwargs['json'],payloads[1:])
            self.assertEqual(len(outcome.call_args.args[0]),19)
            self.assertTrue(all(x[1]=='accepted' and x[3]==iid for x in outcome.call_args.args[0]))

    def test_batch_ambiguous_patch_never_retried(self):
        from unittest.mock import patch, MagicMock
        from onliner import publication as pub
        rows=[dict(id=1),dict(id=2)];payloads=[{'productId':1},{'productId':2}]
        session=MagicMock()
        session.__enter__.return_value=session
        session.patch.side_effect=TimeoutError()
        with patch.object(pub,'claim_batch',return_value=rows), \
             patch.object(pub.requests,'Session',return_value=session), \
             patch.object(pub.exporter,'API_BASE','https://example.invalid',create=True), \
             patch.object(pub.cat,'Catalog',create=True),patch.object(pub,'authorize'), \
             patch.object(pub,'read_positions',return_value=[]), \
             patch('onliner.store.current_job',return_value={'id':1},create=True), \
             patch.object(pub,'prepare_one',side_effect=payloads), \
             patch.object(pub,'mark_sending',return_value=list(zip(rows,payloads))), \
             patch.object(pub,'update_outcomes') as outcome:
            self.assertTrue(pub.process_one())
            session.patch.assert_called_once()
            self.assertEqual([x[1] for x in outcome.call_args.args[0]],['uncertain','uncertain'])

    def test_batch_verify_each_item_and_cache_section(self):
        from unittest.mock import patch
        from onliner import publication as pub
        p=build_payload(self.item())
        other=dict(p,id='456',productId=456)
        third=dict(p,id='789',productId=789)
        row=lambda x: dict(x,currency='BYN',inStock='да')
        rows=[dict(id=i,payload=x,sent_payload=None,section_id=181) for i,x in enumerate((p,other,third),1)]
        with patch.object(pub,'read_positions',side_effect=[[row(p)],[row(other)]]) as read:
            result=pub.verify_many(None,rows)
            self.assertEqual(result[1],[])
            self.assertEqual(result[2],[])
            self.assertTrue(result[3])
            self.assertEqual(read.call_count,2)
