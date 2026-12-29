import os
import unittest
from unittest.mock import patch, Mock
from onliner import retail_stock
import retail_robots
import retail_worker
import retail_worker_client

class WorkerTests(unittest.TestCase):
    def test_remote_stock_only_when_configured(self):
        offer={'supplier_name':'shop.a1.by','source_url':'https://shop.a1.by/catalog/p/test_1'}
        with patch.dict(os.environ,{'RETAIL_WORKER_URL':'http://retail-worker.railway.internal:8080'}), patch('retail_worker_client.read_stock',return_value={'proof':1}) as remote:
            self.assertEqual(retail_stock.read_live(offer),{'proof':1})
            remote.assert_called_once_with(offer)

    @patch("retail_worker_client.requests.Session")
    def test_actual_private_endpoint_and_token(self,session):
        post=session.return_value.__enter__.return_value.post
        post.return_value.status_code=200
        post.return_value.json.return_value={"ok":True}
        url="http://retail-network-diagnostic.railway.internal:8080"
        with patch.dict(os.environ,{"RETAIL_WORKER_URL":url,"RETAIL_EXTERNAL_WORKER_URL":url,"RETAIL_WORKER_TOKEN":"test"}):
            self.assertEqual(retail_worker_client.call("/health"),{"ok":True})
            self.assertEqual(retail_worker_client.call("/health",external=True),{"ok":True})
        self.assertEqual(post.call_count,2)
        self.assertEqual(post.call_args.args[0],url+"/health")
        self.assertEqual(post.call_args.kwargs["headers"],{"Authorization":"Bearer test"})
        self.assertFalse(post.call_args.kwargs["allow_redirects"])

    @patch("retail_worker_client.requests.Session")
    def test_unknown_endpoint_never_receives_token(self,session):
        for url in ("https://example.com","http://other.railway.internal:8080","http://retail-network-diagnostic.railway.internal:8080@bad.example"):
            with patch.dict(os.environ,{"RETAIL_WORKER_URL":url,"RETAIL_WORKER_TOKEN":"test"}):
                with self.assertRaises(ValueError):retail_worker_client.call("/health")
        session.assert_not_called()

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
