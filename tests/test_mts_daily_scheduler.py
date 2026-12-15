import unittest
from datetime import datetime, timezone
from mts_daily_scheduler import due_slot


class ScheduleTests(unittest.TestCase):
    def test_before_seven_minsk(self):
        self.assertIsNone(due_slot(datetime(2026, 10, 24, 3, 59, tzinfo=timezone.utc)))

    def test_at_seven_minsk(self):
        self.assertEqual(
            due_slot(datetime(2026, 10, 24, 4, 0, tzinfo=timezone.utc)),
            (datetime(2026, 10, 24).date(), 'morning'),
        )

    def test_at_fifteen_minsk(self):
        self.assertEqual(
            due_slot(datetime(2026, 10, 24, 12, 0, tzinfo=timezone.utc)),
            (datetime(2026, 10, 24).date(), 'afternoon'),
        )

    def test_after_grace_window(self):
        self.assertIsNone(due_slot(datetime(2026, 10, 24, 22, 30, tzinfo=timezone.utc)))


if __name__ == '__main__':
    unittest.main()
