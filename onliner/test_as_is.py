import unittest
from decimal import Decimal as D
from product_parser import detect_condition,is_as_is
from . import availability,pricing,product_identity

MODEL='Apple iPhone 17 eSim 512GB'
COLOR='голубой'
CATEGORY='Мобильные телефоны'
LOOKUP=dict(status='exact',product_id='4944658',section_id='181',manufacturer_name='Apple',
            title='iPhone 17 Dual eSIM 512GB (голубой)',publication_intent='new')

def offer(name,price=872,sid=1):
    return dict(original_name=name,price=price,currency='USD',tax_status='without_vat',
                delivery_workdays=1,condition_tags=[],supplier_id=sid,supplier_name='USA прайс')

class AsIsTests(unittest.TestCase):
    def test_existing_rows_and_future_imports(self):
        for suffix in ('ASIS','as is','AS-IS','AS‑IS','As_Is','ASSISST','ASISST'):
            row=offer('Apple iPhone 17 512 Blue eSim '+suffix)
            self.assertTrue(product_identity.is_assisst(row['original_name']))
            self.assertIn('as_is',detect_condition(row['original_name']))
            self.assertFalse(availability.eligible_offer(row))
            self.assertIsNone(availability.variant(row['original_name']))
            self.assertIsNone(pricing.purchase(row,D('3.01')))
            self.assertIsNotNone(pricing.offer_mismatch(row,MODEL,COLOR,CATEGORY,LOOKUP))
        for name in ('Oasis','Basis','ASIS123','ASISST100','Apple iPhone 17 512 Blue eSim','Voice Assist'):
            self.assertFalse(is_as_is(name),name)
        tagged=dict(offer('Apple iPhone 17 512 Blue eSim'),condition_tags=['as_is'])
        self.assertFalse(availability.eligible_offer(tagged))
        self.assertIsNone(pricing.purchase(tagged,D('3.01')))
    def test_actual_case_selects_next_supplier(self):
        from .test_combined_scan import CombinedScanTests,sheets
        report=sheets()
        for _,lines in report:del lines[1:]
        report[0][1].append([CATEGORY,MODEL,COLOR,4000,'test',LOOKUP])
        rows=[offer('Apple iPhone 17 512 Blue eSim ASIS',872,1),
              offer('Apple iPhone 17 512 Blue eSim',1148,1),
              offer('Apple iPhone 17 512 Blue 1Sim+eSim',1153,3)]
        # Production already accepted Blue -> голубой for this exact card.
        # Supply the confirmed color rule in the mock, not a new global alias.
        from unittest.mock import patch
        from . import learning
        rules={learning.scope(LOOKUP,CATEGORY,MODEL,COLOR):{'blue'}}
        with patch.object(learning,'load_rules',return_value=(rules,{})):
            CombinedScanTests().run_scan(report,True,D('3.01'),rows)
        row=next(row for _,lines in report for row in lines[1:])
        self.assertEqual(row[-1]['status'],'ok')
        self.assertEqual(row[-1]['raw'],'1148.00')
        self.assertEqual(row[-1]['cost_byn'],'4146.58')
        self.assertEqual(row[-1]['recommended_byn'],'4840.00')
    def test_old_approved_quote_is_blocked_before_sending(self):
        from . import publication
        item=dict(model=MODEL,color=COLOR,category=CATEGORY,status='approved',catalog_lookup=LOOKUP,
                  pricing=dict(status='ok',original_name='Apple iPhone 17 512 Blue eSim ASIS',
                               cost_byn='3149.66',recommended_byn='3670.00'))
        self.assertTrue(publication.used_item(item))
        with self.assertRaisesRegex(ValueError,'ASIS'):
            publication.build_payload(item)
        with self.assertRaisesRegex(ValueError,'ASIS'):
            publication.verify_purchase(item)
