import inspect
import unittest
from unittest.mock import MagicMock, patch

import database


class SupplierValidityTests(unittest.TestCase):
    def test_new_supplier_default_is_one_week(self):
        self.assertEqual(inspect.signature(database.add_supplier).parameters["validity_hours"].default, 168)

    def test_allowed_validity_periods(self):
        for hours in (168, 336, 720):
            conn = MagicMock()
            cursor = conn.__enter__.return_value.cursor.return_value.__enter__.return_value
            cursor.rowcount = 1
            with patch.object(database, "_connect", return_value=conn), \
                 patch.object(database, "get_supplier", return_value={"id": 7, "validity_hours": hours}):
                result = database.set_supplier_validity(7, hours)
            self.assertEqual(result["validity_hours"], hours)
            self.assertEqual(cursor.execute.call_args.args[1], (hours, 7))

    def test_unsupported_validity_is_rejected_before_database_access(self):
        with patch.object(database, "_connect") as connect:
            for hours in (72, 120, 240, 1000, True, "168"):
                with self.subTest(hours=hours):
                    with self.assertRaises(ValueError):
                        database.set_supplier_validity(7, hours)
            connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
