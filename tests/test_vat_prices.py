import unittest
from io import BytesIO
from decimal import Decimal
from openpyxl import Workbook
from excel_importer import inspect_xlsx, extract_xlsx, vat_columns

class VatTest(unittest.TestCase):
    def test_retail_pair(self):
        wb = Workbook()
        ws = wb.active
        ws.append(['Наименование', 'Розница без НДС', 'Розница с НДС', 'Опт без НДС', 'Опт с НДС'])
        ws.append(['Blackview AceBook 5', 1463.82, 1756.58, 1436.2, 1723.44])
        buf = BytesIO()
        wb.save(buf)
        data = buf.getvalue()
        item = inspect_xlsx(data)[0]
        self.assertEqual(item['mapping']['price'], 1)
        self.assertEqual(item['mapping']['price_with_vat'], 2)
        rows, _ = extract_xlsx(data, item['sheet'], item['mapping'], item['header_row'])
        self.assertEqual(rows[0][1:], (Decimal('1463.82'), None, Decimal('1756.58'), 'without_vat'))
    def test_labels(self):
        self.assertEqual(vat_columns(['Price excl. VAT', 'Price incl. VAT', 'Опт с НДС']), {'without_vat':[0], 'with_vat':[1]})
