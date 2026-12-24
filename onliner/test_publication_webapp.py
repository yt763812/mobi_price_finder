import unittest
from unittest.mock import patch
from onliner import publication_webapp as web,publication as pub

def item(cid=1,pid='123',price='2000.00'):
    return dict(id=cid,last_job_id=10,status='approved',model='Apple iPhone 17',category='Мобильные телефоны',color='черный',
        catalog_lookup=dict(status='exact',product_id=pid,title='iPhone 17 (black)',manufacturer_name='Apple',section_id='181'),
        pricing=dict(status='ok',recommended_byn=price,cost_byn='1000.00',commission_percent='10',supplier_name='S',delivery_workdays=1))

class PublicationWebTests(unittest.TestCase):
    def test_catalog_presence(self):
        from .publication_webapp import catalog_presence
        for lookup, expected in [
            ({'status':'exact','product_id':'123'},'found'),
            ({'status':'exact','product_id':''},'unknown'),
            ({'status':'not_found'},'not_found'),
            ({'status':'ambiguous','product_id':'123'},'unknown'),
            ({'status':'api_error'},'unknown'),
            ({},'unknown'),
        ]:
            with self.subTest(lookup=lookup):
                self.assertEqual(catalog_presence({'catalog_lookup':lookup}),expected)

    def setUp(self):
        web._previews.clear()
        a=patch('onliner.store.approval_ids',return_value={1,2});a.start();self.addCleanup(a.stop)
        b=patch('onliner.store.launch_ids',return_value={1,2});b.start();self.addCleanup(b.stop)

    def test_require_and_bounds(self):
        with self.assertRaises(PermissionError):web.dispatch('/api/publication/list',{},'3')
        for v in ([],[1,1],[True],[0],list(range(1,202))):
            with self.assertRaises(ValueError):web.ids(v)

    def test_preview_selects_only_changed_and_excludes_blocked(self):
        good=item();same=item(2,'124');bad=item(3,'125','500.00')
        old=pub.build_payload(same)
        with patch.object(pub,'publication_snapshot',return_value=dict(job={'id':10,'state':'completed'},eligible=[good,same,bad])), \
             patch('onliner.promo.get_settings',return_value=(0,0,0,0)),patch.object(pub,'authorize'), \
             patch.object(pub,'read_positions',side_effect=[[old],[old]]) as read,patch.object(pub,'enqueue_many',return_value=[12]) as enqueue:
            result=web.preview(1,10,[1,2,3])
            self.assertEqual(read.call_count,2)
            self.assertEqual([x['mode'] for x in result['rows']],['new','same','blocked'])
            self.assertEqual(result['count'],1)
            enqueue.assert_not_called()
            with self.assertRaises(ValueError):web.confirm(2,result['token'])
            ok=web.confirm(1,result['token'])
            self.assertEqual(ok['count'],1)
            self.assertEqual(enqueue.call_args.args[0],[1])
            self.assertEqual(enqueue.call_args.kwargs['batch_id'],ok['batch_id'])
            with self.assertRaises(ValueError):web.confirm(1,result['token'])
            enqueue.assert_called_once()

    def test_stale_selection_and_duplicate_product_ids(self):
        with patch.object(pub,'publication_snapshot',return_value=dict(job={'id':10,'state':'completed'},eligible=[item(),item(2)])), \
             patch('onliner.promo.get_settings',return_value=(0,0,0,0)),patch.object(pub,'authorize'), \
             patch.object(pub,'read_positions',side_effect=[[{'productId':999}],[{'productId':999}]]) as read:
            with self.assertRaises(ValueError):web.preview(1,9,[1])
            with self.assertRaises(ValueError):web.preview(1,10,[9])
            self.assertEqual(read.call_count,0)
            r=web.preview(1,10,[1,2])
            self.assertEqual(r['count'],0)
            self.assertIsNone(r['token'])

    def test_digest_binds_purchase_and_job(self):
        x=item()
        digest=pub.batch_digest([x])
        self.assertNotEqual(digest,pub.batch_digest([dict(x,pricing=dict(x['pricing'],cost_byn='1001.00'))]))
        self.assertNotEqual(digest,pub.batch_digest([dict(x,last_job_id=11)]))

    def test_expired_preview(self):
        token=web.remember(1,10,[1],'digest',{})
        with patch('onliner.publication_webapp.time.monotonic',return_value=web._previews[token]['expires']+1):
            with self.assertRaises(ValueError):web.consume(1,token)


    def test_competitor_view_only_verified_shop_and_price(self):
        x=item()
        self.assertEqual(web.competitor_view(x)['status'],'not_checked')
        x['pricing']['competitor']=dict(shop_id='19936',status='found',price='1800',promo='1750',checked_at='2026-12-16T10:00:00+00:00',complete=False)
        v=web.item_view(x,(0,0,0,0))
        self.assertEqual(v['competitor']['price'],'1800.00')
        self.assertEqual(v['competitor']['promo'],'1750.00')
        self.assertFalse(v['competitor']['complete'])
        self.assertEqual(v['price'],'2000.00')
        digest=pub.batch_digest([x])
        x['pricing']['competitor']['price']='1850'
        self.assertEqual(pub.batch_digest([x]),digest)
        x['pricing']['competitor']['shop_id']='123'
        self.assertIsNone(web.competitor_view(x)['price'])

    def test_competitor_page_uses_existing_cache_only_for_current_eligible_rows(self):
        x=item()
        s=dict(job={'id':10,'state':'completed'},eligible=[x],excluded=[])
        def fill(items,max_seconds):
            self.assertEqual(max_seconds,15)
            items[0]['pricing']['competitor']=dict(shop_id='19936',status='found',price='1800')
        with patch.object(pub,'publication_snapshot',return_value=s),patch.object(web.competitor,'page_prices',side_effect=fill) as prices:
            with self.assertRaises(ValueError):web.competitor_page(1,9,[1])
            with self.assertRaises(ValueError):web.competitor_page(1,10,[2])
            prices.assert_not_called()
            self.assertEqual(web.competitor_page(1,10,[1])['rows'][0]['competitor']['price'],'1800.00')
            prices.assert_called_once()


    def test_pending_ready_only_and_digest(self):
        x=dict(item(),status='pending',review_kind='candidate')
        v=web.pending_view(x,(0,0,0,0))
        self.assertTrue(v['approval_digest'])
        for bad in (dict(x,status='needs_review'),dict(x,review_kind='uncertain'),dict(x,pricing=dict(x['pricing'],status='no_offer'))):
            self.assertIsNone(web.pending_view(bad,(0,0,0,0))['approval_digest'])
        self.assertNotEqual(v['approval_digest'],web.pending_view(dict(x,manager_price_byn='2100'),(0,0,0,0))['approval_digest'])


    def test_lock_and_used_item_are_not_approvable(self):
        x=dict(item(),status='pending',review_kind='candidate',publication_locked=True)
        v=web.pending_view(x,(0,0,0,0))
        self.assertTrue(v['locked'])
        self.assertTrue(v['can_lock'])
        self.assertIsNone(v['approval_digest'])
        x=dict(item(),pricing=dict(item()['pricing'],original_name='iPhone 17 ASSISST'))
        with self.assertRaisesRegex(ValueError,'assisst'):pub.build_payload(x)

    def test_manual_price_exact(self):
        x=dict(item(),manager_price_byn='2013.47')
        v=web.item_view(x,(0,0,0,0))
        self.assertEqual(v['price'],'2013.47')
        self.assertEqual(v['manager_price'],'2013.47')
        self.assertTrue(v['editable'])
        self.assertFalse(web.item_view(dict(x,publication_state='queued'),(0,0,0,0))['editable'])


    def test_generic_new_and_existing_manual_only(self):
        x=item()
        x.update(model='Samsung Galaxy S25 256GB',category='Мобильные телефоны')
        x['catalog_lookup'].update(manufacturer_name='Samsung',manufacturer_id='19',
            title='Galaxy S25 256GB (black)',publication_intent='update',existing_price='2200.00',
            existing_promo='0',existing_count=1)
        p=pub.build_payload(x)
        self.assertNotIn('producer',p)
        self.assertEqual(p['vendor'],'Samsung')
        self.assertEqual(web.item_view(x,(0,0,0,0))['old_price'],'2200.00')
        self.assertTrue(web.pending_view(dict(x,status='pending',review_kind='candidate'),(0,0,0,0))['approval_digest'])
        with self.assertRaises(ValueError):pub.ensure_intent(x,{'mode':'new'})
        x['catalog_lookup']['publication_intent']='new'
        with self.assertRaises(ValueError):pub.build_payload(x)
        self.assertTrue(web.item_view(x,(0,0,0,0))['can_profile'])
        x['catalog_lookup']['publication_profile']={'producer':'Verified factory','importer':'Verified importer','serviceCenters':'Verified service','warranty':24}
        p=pub.build_payload(x)
        self.assertEqual(p['producer'],'Verified factory')
        self.assertNotEqual(p['importer'],pub.PROFILE['importer'])
        self.assertEqual(p['warranty'],24)
        with self.assertRaises(ValueError):pub.ensure_intent(x,{'mode':'update'})
        x['publication_duplicate']=True
        with self.assertRaises(ValueError):pub.build_payload(x)


    def test_supplier_price_dates_and_scoped_template(self):
        x=item()
        x['catalog_lookup'].update(manufacturer_id='12',manufacturer_name='Samsung',publication_intent='new')
        x['pricing'].update(supplier_id=7,offer_updated_at='2026-12-23T09:30:00+00:00')
        x['supplier_last_import_at']='2026-12-23T09:40:00+00:00'
        x['brand_profile']={'producer':'Example producer','importer':'Example importer','serviceCenters':'Example service','warranty':24}
        v=web.item_view(x,(0,0,0,0))
        self.assertEqual(v['supplier'],'S')
        self.assertEqual(v['supplier_updated'],x['supplier_last_import_at'])
        self.assertEqual(v['offer_updated'],x['pricing']['offer_updated_at'])
        self.assertEqual(v['profile_scope'],('181','12','7'))
        self.assertEqual(v['suggested_profile'],x['brand_profile'])
        self.assertIsNone(v['profile'])
