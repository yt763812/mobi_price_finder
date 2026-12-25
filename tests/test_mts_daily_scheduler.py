import os
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import patch, MagicMock

from mts_daily_scheduler import due_slot, run_worker


class ScheduleTests(unittest.TestCase):
    def test_before_seven_minsk(self):
        self.assertIsNone(due_slot(datetime(2026,10,24,3,59,tzinfo=timezone.utc)))
    def test_at_seven_minsk(self):
        day,slot=due_slot(datetime(2026,10,24,4,0,tzinfo=timezone.utc))
        self.assertEqual((str(day),slot),('2026-10-24','morning'))
    def test_at_fifteen_minsk(self):
        day,slot=due_slot(datetime(2026,10,24,12,0,tzinfo=timezone.utc))
        self.assertEqual((str(day),slot),('2026-10-24','afternoon'))
    def test_after_seven_utc_day_boundary(self):
        self.assertIsNone(due_slot(datetime(2026,10,24,22,30,tzinfo=timezone.utc)))
    def test_grace_window(self):
        with patch.dict(os.environ,{'MTS_SCHEDULE_GRACE_MINUTES':'90'}):
            self.assertIsNotNone(due_slot(datetime(2026,10,24,5,30,tzinfo=timezone.utc)))
            self.assertIsNone(due_slot(datetime(2026,10,24,5,31,tzinfo=timezone.utc)))

    def test_no_false_success_if_import_timestamp_did_not_advance(self):
        ts=datetime(2026,10,24,4,0,tzinfo=timezone.utc)
        for result,after,expected in [(0,ts,5),(0,ts+timedelta(seconds=1),0),(4,ts,4),(2,ts,2),(5,ts,5)]:
            with self.subTest(result=result), patch('web_worker.run',return_value=result), patch(
                'mts_daily_scheduler.snapshot_status',side_effect=[{'last_price_import_at':ts},{'last_price_import_at':after}]
            ),patch('mts_daily_scheduler.finish_slot') as finish:
                self.assertEqual(run_worker(ts.date(),'morning'),expected)
                finish.assert_called_once_with(ts.date(),'morning',expected==0,f'exit_code={expected}')


if __name__ == '__main__': unittest.main()
