import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from . import retail_opportunities_webapp as web

class DashboardTests(unittest.TestCase):
    def setUp(self):
        web._state.clear()
        web._state.update(state="idle")
        web._last_started=0
        self.admin=SimpleNamespace(launch_ids=lambda:{1,2},approval_ids=lambda:{1,2})

    def test_feature_flag_and_admin_intersection(self):
        with patch.dict(os.environ,{"RETAIL_OPPORTUNITIES_ENABLED":"0"}):
            with self.assertRaises(PermissionError):
                web.dispatch("/api/retail-opportunities/status",{},1)
        with patch.dict(os.environ,{"RETAIL_OPPORTUNITIES_ENABLED":"1","ONLINER_LAUNCH_ADMIN_IDS":"1,2","ONLINER_APPROVAL_ADMIN_IDS":"2"}):
            limited=SimpleNamespace(launch_ids=lambda:{1,2},approval_ids=lambda:{2})
            with self.assertRaises(PermissionError):
                web.dispatch("/api/retail-opportunities/status",{},1,admin_store=limited)
            self.assertEqual(web.dispatch("/api/retail-opportunities/status",{},2,admin_store=limited),{"state":"idle"})

    def test_fee_and_profit_explicit_and_validated(self):
        for bad in ({},{"halva":-1},{"halva":10,"min_margin_percent":80},{"halva":5,"acquiring":5}):
            with self.assertRaises(ValueError):web._settings(bad)
        self.assertEqual(web._settings({"halva":"6.5"})["halva"],"6.5")

    @patch("onliner.retail_opportunities_webapp.threading.Thread")
    def test_single_manual_job_and_private_results(self,thread):
        with patch.dict(os.environ,{"RETAIL_OPPORTUNITIES_ENABLED":"1","ONLINER_LAUNCH_ADMIN_IDS":"1,2",
                                   "ONLINER_APPROVAL_ADMIN_IDS":"1,2","RETAIL_OWN_SHOP_IDS":"777"}):
            data={"halva":"6"}
            self.assertEqual(web.dispatch("/api/retail-opportunities/run",data,1,admin_store=self.admin)["state"],"running")
            self.assertEqual(web.dispatch("/api/retail-opportunities/run",data,2,admin_store=self.admin),{"state":"busy"})
            self.assertEqual(thread.call_count,1)
            with web._lock:
                web._state.update(state="completed",rows=[{"purchase":"109"}])
            self.assertEqual(web.dispatch("/api/retail-opportunities/status",{},2,admin_store=self.admin),{"state":"idle"})
            self.assertEqual(web.dispatch("/api/retail-opportunities/status",{},1,admin_store=self.admin)["rows"],[{"purchase":"109"}])

    @patch("onliner.retail_opportunities_webapp.ro.scan")
    @patch("onliner.retail_opportunities_webapp.ro.discover")
    @patch("onliner.retail_opportunities_webapp.ro.snapshot")
    def test_completed_summary(self,snapshot,discover,scan):
        snapshot.return_value=({"id":123,"exchange_rate":"3.1","rate_date":"2026-12-28"},[{}],[{}],{})
        discover.return_value=({"123":[({}, {})]},{"matched_products":1,"matched_offers":1})
        scan.return_value=[{"status":"opportunity"}]
        web._state.update(state="running",owner=1)
        web._run(1,["777"],"Mobistore",{"halva":6})
        self.assertEqual(web._state["summary"]["results"],{"opportunity":1})
        self.assertEqual(web._state["summary"]["job_id"],123)
        self.assertEqual(web._state["state"],"completed")


    @patch("onliner.retail_catalog_search.resolve_batch")
    @patch("onliner.retail_catalog_search.snapshot")
    @patch("onliner.retail_opportunities_webapp.ro.scan")
    def test_full_scan_and_partial_report(self,scan,snapshot,resolve):
        snapshot.return_value=({"id":None,"sources":[],"exchange_rate":"3.1","rate_date":"2026-12-29"},[{}]*125,{})
        groups={str(i):[({}, {})] for i in range(1,56)}
        resolve.return_value=(groups,{"matched_products":55,"batch_offers":125,"catalog_attempted":125})
        scan.return_value=[{"status":"market_error"}]*3+[{"status":"not_checked"}]*52
        web._state.update(state="running",owner=1)
        web._run(1,["777"],"Mobistore",{"mode":"catalog","halva":"3.5","offset":0})
        self.assertGreater(resolve.call_args.kwargs["limit"],40)
        self.assertGreater(scan.call_args.kwargs["limit"],40)
        summary=web._state["summary"]
        self.assertTrue(summary["partial"])
        self.assertEqual(summary["market_attempted"],3)
        self.assertEqual(summary["market_unchecked"],52)
        self.assertEqual(len(web._state["rows"]),3)
