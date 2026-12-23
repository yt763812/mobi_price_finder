import unittest
from unittest.mock import patch
from onliner import autopilot as auto, publication as pub
from onliner.test_publication_webapp import item


def candidate(cid=1,pid='123',intent='new',price='2000.00'):
    row=item(cid,pid,price)
    row.update(status='pending',review_kind='candidate',assortment_priority='normal')
    row['catalog_lookup']['autopilot_intent']=intent
    return row


class AutopilotTests(unittest.TestCase):
    def test_ready_only_no_manual_override_or_other_category(self):
        row=candidate()
        digest,payload=auto.auto_payload(row,(0,0,0,0))
        self.assertEqual(payload['price'],'2000.00')
        self.assertEqual(row['status'],'pending')
        for change in ({'review_kind':'uncertain'},{'status':'rejected'},
                       {'status':'approved'},{'manager_price_byn':'1999.00'},
                       {'assortment_priority':'old_review'},{'publication_locked':True},
                       {'model':'Apple iPhone 13'},
                       {'model':'Apple iPad'}):
            with self.assertRaises(ValueError):
                auto.auto_payload(dict(row,**change),(0,0,0,0))
        with self.assertRaises(ValueError):
            auto.auto_payload(candidate(price='1000.00'),(0,0,0,0))

    def test_plan_new_update_same_and_price_guard(self):
        row=candidate()
        _,payload=auto.auto_payload(row,(0,0,0,0))
        other={'productId':999,'id':'999'}
        self.assertEqual(auto.guarded_plan(row,payload,[other],[other])['mode'],'new')
        old=dict(payload,price='2100.00')
        with self.assertRaises(ValueError):
            auto.guarded_plan(row,payload,[old],[old])
        row['catalog_lookup']['autopilot_intent']='update'
        self.assertEqual(auto.guarded_plan(row,payload,[old],[old])['mode'],'update')
        self.assertEqual(auto.guarded_plan(row,payload,[payload],[payload])['mode'],'same')
        for invalid in (dict(payload,price='3000.00'),dict(payload,price='1500.00'),
                        dict(old,inStock='нет'),dict(old,unexpected='field')):
            with self.assertRaises(ValueError):
                auto.guarded_plan(row,payload,[invalid],[invalid])
        with self.assertRaises(ValueError):
            auto.guarded_plan(row,payload,[other],[other])
        # Ordinary price is unchanged but the effective promotional price jumps.
        promo_old=dict(payload,pricePromo='1700.00')
        promo_new=dict(payload,pricePromo='1950.00')
        with self.assertRaises(ValueError):
            auto.guarded_plan(row,promo_new,[promo_old],[promo_old])

    def test_requires_explicit_tax_evidence(self):
        self.assertFalse(pub.explicit_purchase_tax({'tax_status':'unknown','price':10}))
        self.assertTrue(pub.explicit_purchase_tax({'tax_status':'without_vat'}))
        self.assertTrue(pub.explicit_purchase_tax({'tax_status':'unknown','price_with_vat':12}))
        self.assertTrue(pub.explicit_purchase_tax({'supplier_name':'shop.mts.by'}))

    def test_consent_revocation_and_worker_mode(self):
        config={'enabled':True,'revision':1,'actor_id':7}
        row={'autopilot_revision':1,'actor_id':7}
        with patch.object(auto,'get_settings',return_value=config), \
             patch.object(auto,'authorized',return_value=True), \
             patch.object(pub,'publication_mode',return_value='iphone'):
            auto.check_consent(None,row)
            with self.assertRaises(ValueError):
                auto.check_consent(None,dict(row,autopilot_revision=0))
            with self.assertRaises(ValueError):
                auto.check_consent(None,dict(row,actor_id=8))
            config['enabled']=False
            with self.assertRaises(ValueError):
                auto.check_consent(None,row)
        with patch.object(auto,'get_settings',return_value=dict(config,enabled=True)), \
             patch.object(auto,'authorized',return_value=True), \
             patch.object(pub,'publication_mode',return_value='pilot'):
            self.assertFalse(auto.sync_settings()['enabled'])
