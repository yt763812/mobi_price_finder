import os
import unittest
from unittest.mock import patch, MagicMock

import a1_bot_integration as a1


class A1TransportTests(unittest.TestCase):
    def test_classification(self):
        for message in ("RemoteDisconnected: Remote end closed connection without response",
                        "HTTP hard timeout after 17s", "URLError: timed out"):
            self.assertEqual(a1.transport_failure(RuntimeError(message))[0],4)
        self.assertEqual(a1.transport_failure(RuntimeError("HTTP Error 429: Too Many Requests"))[0],2)
        self.assertIsNone(a1.transport_failure(ValueError("ItemList incomplete")))

    @patch.dict(os.environ,{"DATABASE_URL":"mock"})
    @patch("a1_supplier_worker.save_supplier")
    @patch("a1_catalog_dryrun.crawl",side_effect=RuntimeError("RemoteDisconnected"))
    @patch("psycopg.connect")
    def test_transport_failure_preserves_existing_snapshot(self,connect,crawl,save):
        lock=connect.return_value.__enter__.return_value
        lock.execute.return_value.fetchone.return_value=[True]
        code,detail=a1.collect_and_save()
        self.assertEqual(code,4)
        self.assertIn("старый прайс сохранён",detail)
        self.assertEqual(crawl.call_count,1)
        save.assert_not_called()
        self.assertIn("pg_advisory_unlock",lock.execute.call_args.args[0])


if __name__=="__main__":
    unittest.main()
