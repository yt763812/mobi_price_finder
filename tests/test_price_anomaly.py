import unittest
from datetime import date
from price_anomaly import discount, mark_search, mark_history

class PriceAnomalyTests(unittest.TestCase):
    def test_threshold(self):
        self.assertAlmostEqual(discount(780,[1750,1790,1800]),56.42458,places=4)
        self.assertEqual(discount(500,[1000,1000]),50)
        self.assertIsNone(discount(501,[1000,1000]))
        self.assertIsNone(discount(780,[1800]))
        self.assertIsNone(discount(1000,[1200,1200]))

    def test_search_distinct_suppliers_and_currency(self):
        offers=[dict(original_name='iPhone 17 Pro 256GB Black',supplier_id=i,price=p,currency=c)
                for i,p,c in [(1,780,'USD'),(2,1750,'USD'),(3,5370,'BYN'),(4,1800,'USD')]]
        mark_search(offers,3)
        self.assertAlmostEqual(offers[0]['suspect_discount'],56.42458,places=4)
        self.assertNotIn('suspect_discount',offers[1])
        offers[2]['supplier_id']=2
        offers[3]['supplier_id']=2
        mark_search(offers,3)
        self.assertNotIn('suspect_discount',offers[0])

    def test_history_same_date_only(self):
        events=[dict(local_day=date(2026,11,30),supplier_id=i,status='present',price_usd=p,currency='USD')
                for i,p in [(1,780),(2,1750),(3,1790),(4,1800)]]
        mark_history(events)
        self.assertIn('suspect_discount',events[0])
        events[1]['local_day']=events[2]['local_day']=date(2026,11,29)
        mark_history(events)
        self.assertNotIn('suspect_discount',events[0])
