import os
import unittest
from unittest.mock import patch, Mock
from onliner import retail_stock
import retail_robots
import retail_worker

class WorkerTests(unittest.TestCase):
    def test_remote_stock_only_when_configured(self):
        offer={'supplier_name':'shop.a1.by','source_url':'https://shop.a1.by/catalog/p/test_1'}
        with patch.dict(os.environ,{'RETAIL_WORKER_URL':'http://retail-worker.railway.internal:8080'}), patch('retail_worker_client.read_stock',return_value={'proof':1}) as remote:
            self.assertEqual(retail_stock.read_live(offer),{'proof':1})
            remote.assert_called_once_with(offer)

    def test_invalid_stock_request_never_fetches(self):
        with patch('retail_worker.read_live') as fetch:
            self.assertIsNone(retail_worker.stock({'supplier_name':'shop.a1.by','currency':'BYN','source_url':'https://example.com/catalog/p/test'}))
            fetch.assert_not_called()

    def test_robots_rejects_non_catalogue(self):
        with self.assertRaises(PermissionError):
            retail_robots.authorize('https://example.com/catalog/p/test')

    def test_robots_unavailable_fail_closed(self):
        with patch.multiple(retail_robots,_rules=None,_blocked_until=0), patch('retail_robots.build_opener',side_effect=OSError):
            with self.assertRaises(PermissionError):
                retail_robots.authorize('https://shop.a1.by/catalog/p/test')

if __name__=='__main__': unittest.main()
