import os
import unittest
from datetime import datetime
from unittest.mock import patch,MagicMock
from . import retail_daily_report as daily, retail_opportunities_webapp as web

class DailyTests(unittest.TestCase):
    def setUp(self):
        web._state.clear()
        web._state.update(state="idle")
        web._last_started=0

    def test_schedule_window(self):
        for hour,expected in [(9,False),(10,True),(21,True),(22,False)]:
            self.assertEqual(daily.due(datetime(2026,12,29,hour,tzinfo=daily.MINSK)),expected)

    def test_admin_owner_gate(self):
        with patch.dict(os.environ,{"OWNER_TELEGRAM_ID":"12","ONLINER_LAUNCH_ADMIN_IDS":"12","ONLINER_APPROVAL_ADMIN_IDS":"11"}):
            self.assertIsNone(daily.owner())
        with patch.dict(os.environ,{"OWNER_TELEGRAM_ID":"12","ONLINER_LAUNCH_ADMIN_IDS":"12","ONLINER_APPROVAL_ADMIN_IDS":"12"}):
            self.assertEqual(daily.owner(),12)

    @patch("onliner.retail_daily_report.store.connect")
    def test_claim_requires_rate_and_unique_day(self,connect):
        conn=connect.return_value.__enter__.return_value
        conn.execute.return_value.fetchone.return_value=None
        day=datetime(2026,12,29).date()
        self.assertFalse(daily.claim(day,1))
        self.assertEqual(conn.execute.call_count,2)
        conn.reset_mock()
        conn.execute.return_value.fetchone.side_effect=[{"usd_sale_byn":"3.1"},None]
        self.assertFalse(daily.claim(day,1))
        self.assertIn("ON CONFLICT(local_day) DO NOTHING",conn.execute.call_args.args[0])

    @patch("onliner.retail_daily_report.save")
    @patch("onliner.retail_daily_report.claim",return_value=True)
    @patch("onliner.retail_daily_report.owner",return_value=12)
    @patch("onliner.retail_opportunities_webapp._run")
    def test_run_once_with_explicit_settings(self,run,owner,claim,save):
        def simulate(actor,own,name,options):
            web._state.update(state="completed",summary={"results":{}},rows=[])
        run.side_effect=simulate
        with patch.dict(os.environ,{"RETAIL_DAILY_SCAN_ENABLED":"1","RETAIL_OPPORTUNITIES_ENABLED":"1","RETAIL_OWN_SHOP_IDS":"777"}):
            daily.tick(datetime(2026,12,29,10,tzinfo=daily.MINSK))
            daily.tick(datetime(2026,12,29,10,tzinfo=daily.MINSK))
        self.assertEqual(run.call_count,1)
        self.assertEqual(run.call_args.args[-1]["halva"],"3.5")
        self.assertEqual(run.call_args.args[-1]["source"],"all")
        self.assertEqual(save.call_args.args[-1]["state"],"completed")

    @patch("onliner.retail_daily_report.store.connect")
    @patch("onliner.retail_daily_report.owner",return_value=12)
    def test_other_admin_cannot_read(self,owner,connect):
        with patch.dict(os.environ,{"RETAIL_DAILY_SCAN_ENABLED":"1"}):
            self.assertEqual(daily.recent(13),{"state":"idle","scheduled":True})
        connect.assert_not_called()
