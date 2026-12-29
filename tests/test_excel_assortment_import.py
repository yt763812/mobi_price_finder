import io
import re
import unittest
import zipfile
from decimal import Decimal

from openpyxl import Workbook
from excel_importer import inspect_xlsx, extract_xlsx, inspect_mapping, sheet_columns, sheet_fingerprint


def workbook(rows, omit_dimensions=False):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Основной'
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    if not omit_dimensions:
        return buf.getvalue()
    result = io.BytesIO()
    with zipfile.ZipFile(buf) as src, zipfile.ZipFile(result, 'w', zipfile.ZIP_DEFLATED) as dst:
        for path in src.namelist():
            data = src.read(path)
            if path == 'xl/worksheets/sheet1.xml':
                data = re.sub(rb'<dimension\b[^>]*/>', b'', data)
            dst.writestr(path, data)
    return result.getvalue()


class AssortmentImportTest(unittest.TestCase):
    def test_explicit_purchase_price_with_vat_without_dimensions(self):
        data = workbook([
            ['Гарантия', 'Страна производитель', 'Штрихкод', 'Бренд', 'Ассортимент', 'Кол-во', 'Остаток', 'ОПТ ЦЕНА С НДС', 'РРЦ', 'ТНВЭД', 'Артикул'],
            ['2 года', 'Китай', 1234567890123, 'Example', 'Наушники Example A1', 'шт', 5, 120, 180, 123456, 'AB1'],
            ['2 года', 'Китай', 1234567890124, 'Example', 'Наушники Example A2', 'шт', 3, 150, 210, 123456, 'AB2'],
        ], omit_dimensions=True)
        for tax_status in ('with_vat', 'without_vat'):
            with self.subTest(tax_status=tax_status):
                preview = inspect_xlsx(data, tax_status)[0]
                self.assertEqual(preview['status'], 'preview')
                self.assertFalse(preview['ambiguous'])
                self.assertEqual(preview['mapping']['name'], 4)
                self.assertEqual(preview['mapping']['price'], 7)
                self.assertEqual(preview['valid'], 2)
                extracted, skipped = extract_xlsx(data, 'Основной', preview['mapping'], 1)
                self.assertEqual(skipped, 0)
                self.assertEqual([x[1] for x in extracted], [Decimal('120.00'), Decimal('150.00')])
                self.assertTrue(all(x[4] == 'with_vat' for x in extracted))
                self.assertEqual(sheet_fingerprint(data, 'Основной', 1, preview['mapping'])['width'], 11)
        self.assertEqual(len(sheet_columns(data, 'Основной')), 11)

    def test_only_positive_numeric_stock_and_old_profiles(self):
        data = workbook([
            ['Ассортимент', 'Остаток', 'ОПТ ЦЕНА С НДС', 'РРЦ'],
            ['Наушники Example A1', 2, 100, 150],
            ['Наушники Example A2', '1,5', 110, 160],
            ['Наушники Example A3', 0, 120, 170],
            ['Наушники Example A4', None, 130, 180],
            ['Наушники Example A5', -1, 140, 190],
            ['Наушники Example A6', 'под заказ', 150, 200],
            ['Наушники Example A7', True, 160, 210],
            ['Наушники Example A8', 3, None, 220],
        ], omit_dimensions=True)
        preview = inspect_xlsx(data)[0]
        self.assertEqual((preview['valid'], preview['no_stock'], preview['no_price']), (2, 5, 1))
        old = dict(preview['mapping'])
        old.pop('stock')
        check = inspect_mapping(data, 'Основной', old, 1)
        self.assertEqual((check['valid'], check['no_stock'], check['no_price']), (2, 5, 1))
        for mapping in (preview['mapping'], old):
            rows, skipped = extract_xlsx(data, 'Основной', mapping, 1)
            self.assertEqual([x[1] for x in rows], [Decimal('100.00'), Decimal('110.00')])
            self.assertEqual(skipped, 1)

    def test_missing_or_duplicate_stock_column_cannot_be_imported(self):
        for headers in (['Ассортимент', 'ОПТ ЦЕНА С НДС'],
                        ['Ассортимент', 'ОПТ ЦЕНА С НДС', 'Остаток', 'Остаток']):
            with self.subTest(headers=headers):
                data = workbook([headers, ['Наушники Example A1', 120, 1, 2]])
                self.assertEqual(inspect_xlsx(data)[0]['status'], 'unknown')
                mapping = {'name': 0, 'price': 1}
                self.assertEqual(inspect_mapping(data, 'Основной', mapping, 1)['valid'], 0)
                with self.assertRaises(ValueError):
                    extract_xlsx(data, 'Основной', mapping, 1)

    def test_all_out_of_stock_is_not_a_valid_import(self):
        data = workbook([['Ассортимент', 'Остаток', 'ОПТ ЦЕНА С НДС'],
                         ['Наушники Example A1', 0, 120]])
        preview = inspect_xlsx(data)[0]
        self.assertEqual((preview['valid'], preview['no_stock']), (0, 1))
        self.assertEqual(extract_xlsx(data, 'Основной', preview['mapping'], 1)[0], [])

    def test_duplicate_explicit_purchase_headers_require_review(self):
        data = workbook([['Ассортимент', 'ОПТ ЦЕНА С НДС', 'ОПТ ЦЕНА С НДС'], ['Наушники Example A1', 120, 150]])
        self.assertEqual(inspect_xlsx(data)[0]['status'], 'unknown')

    def test_unrelated_dual_price_file_preserves_legacy_retail_and_bulk_columns(self):
        data = workbook([['Наименование', 'Опт', 'Розничная цена'], ['Наушники Example A1', 120, 180]])
        preview = inspect_xlsx(data)[0]
        self.assertEqual(preview['mapping']['price'], 2)
        self.assertEqual(preview['mapping']['wholesale_price'], 1)


if __name__ == '__main__':
    unittest.main()
