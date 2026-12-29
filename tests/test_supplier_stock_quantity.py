import io
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import MagicMock, patch

from openpyxl import Workbook
from stock_quantity import parse_stock_quantity, stock_quantity_text, stock_label
from excel_importer import inspect_xlsx, inspect_mapping, extract_xlsx
import database
from product_parser import parse_product
from onliner import pricing, publication_webapp
from large_csv_importer import import_large_csv


def workbook(rows):
    wb = Workbook()
    ws = wb.active
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), ws.title


class StockQuantityTests(unittest.TestCase):
    def test_quantity_states_and_safe_formatting(self):
        for value in (None, '', True, 'шт', 'да', '>10', 'NaN', 'Infinity', D('1e-1000000')):
            with self.subTest(value=value):
                self.assertIsNone(parse_stock_quantity(value))
        self.assertEqual(parse_stock_quantity('1,5'), D('1.5'))
        self.assertEqual(parse_stock_quantity(0), D(0))
        self.assertEqual(stock_quantity_text(D('10.000')), '10')
        self.assertEqual(stock_label(None), 'Количество не указано')
        self.assertIn('мало', stock_label(2))
        self.assertEqual(stock_label(0), 'Нет в наличии')

    def test_generic_excel_keeps_unknown_excludes_known_nonpositive(self):
        data, sheet = workbook([
            ['Наименование', 'Цена', 'Остаток'],
            ['Наушники Example A1', 100, 4], ['Наушники Example A2', 110, None],
            ['Наушники Example A3', 120, 0], ['Наушники Example A4', 130, -1],
            ['Наушники Example A5', 140, 'под заказ'],
        ])
        p = inspect_xlsx(data)[0]
        self.assertEqual((p['valid'], p['known_stock'], p['no_stock']), (3, 1, 2))
        for m in (p['mapping'], {k:v for k,v in p['mapping'].items() if k != 'stock'}):
            chk = inspect_mapping(data, sheet, m, 1)
            self.assertEqual((chk['valid'], chk['known_stock'], chk['no_stock']), (3, 1, 2))
            rows, skipped = extract_xlsx(data, sheet, m, 1)
            self.assertEqual([r[1] for r in rows], [D(100), D(110), D(140)])
            self.assertEqual(rows[0][5], D(4))
            self.assertEqual(len(rows[1]), 2)
            self.assertEqual(skipped, 0)

    def test_manual_quantity_and_ambiguous_units(self):
        data, sheet = workbook([['Наименование', 'Цена', 'Кол-во'],
                                ['Наушники Example A1', 100, 0],
                                ['Наушники Example A2', 110, 3]])
        p = inspect_xlsx(data)[0]
        self.assertEqual(p['valid'], 2)  # Not an unambiguous inventory heading.
        rows, _ = extract_xlsx(data, sheet, dict(p['mapping'], stock=2), 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][5], D(3))
        with self.assertRaises(ValueError):
            extract_xlsx(data, sheet, dict(p['mapping'], stock=1), 1)

    def test_database_import_parameter_is_nullable_and_unchanged_price_tax(self):
        known = (parse_product('Наушники Example A1'), D(100), None, None, 'with_vat', D(3))
        unknown = (parse_product('Наушники Example A2'), D(110))
        zero = (parse_product('Наушники Example A3'), D(120), None, None, 'with_vat', D(0))
        conn = MagicMock()
        cur = conn.__enter__.return_value.cursor.return_value.__enter__.return_value
        cur.fetchone.return_value = {'name': 'Example', 'currency': 'BYN', 'tax_status': 'with_vat'}
        with patch.object(database, '_connect', return_value=conn), patch.object(database, 'get_bsb_usd_sale_rate', return_value=D(3)), patch.object(database, 'record_supplier_snapshot_history'):
            report = database.save_excel_rows(1, [known, unknown, zero], 'BYN', 'with_vat')
        self.assertEqual((report['saved'], report['skipped']), (2, 1))
        query, batch = cur.executemany.call_args.args
        self.assertIn('stock_quantity', query)
        self.assertEqual(query.count('%s'), len(batch[0]))
        self.assertEqual([r[-1] for r in batch], [D(3), None])
        self.assertEqual([r[12] for r in batch], [D(100), D(110)])
        self.assertEqual([r[14] for r in batch], ['with_vat', 'with_vat'])

    def test_webapp_snapshot_keeps_quantity_but_price_identical(self):
        offer = dict(original_name='iPhone 17 Black',price='1000',currency='BYN',tax_status='with_vat',delivery_workdays=1)
        with_stock = pricing.quote(pricing.purchase(dict(offer,stock_quantity=D(2)),D(3)),181,D(3))
        old = pricing.quote(pricing.purchase(offer,D(3)),181,D(3))
        self.assertIsNone(pricing.purchase(dict(offer,stock_quantity=0),D(3)))
        self.assertEqual(with_stock['stock_quantity'], '2')
        self.assertEqual(with_stock['recommended_byn'], old['recommended_byn'])
        candidate=dict(id=1,status='approved',model='Apple iPhone 17',category='Мобильные телефоны',color='черный',
                       catalog_lookup=dict(status='exact',product_id='123',title='iPhone 17 (black)',manufacturer_name='Apple',section_id='181'),pricing=with_stock)
        self.assertEqual(publication_webapp.item_view(candidate,{})['stock_quantity'], '2')
        candidate['pricing']=old
        self.assertIsNone(publication_webapp.item_view(candidate,{})['stock_quantity'])

    def test_csv_import_copies_known_and_unknown_without_zero(self):
        conn = MagicMock()
        cur = conn.__enter__.return_value.cursor.return_value.__enter__.return_value
        cur.fetchone.return_value = {'currency':'BYN','tax_status':'with_vat'}
        cur.rowcount = 2
        copier = cur.copy.return_value.__enter__.return_value
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'stock.csv'
            path.write_text('Модель;Розничная цена;Остаток\nНаушники Example A1;100;5\nНаушники Example A2;110;\nНаушники Example A3;120;0\n',encoding='utf-8')
            with patch.object(database,'_connect',return_value=conn),patch.object(database,'analyze_offers'):
                report=import_large_csv(path,1,'with_vat')
        self.assertEqual(report,dict(total=3,saved=2,skipped=1,duplicates=0))
        self.assertEqual([x.args[0][-1] for x in copier.write_row.call_args_list],[D(5),None])
        self.assertTrue(any('stock_quantity=EXCLUDED.stock_quantity' in c.args[0] for c in cur.execute.call_args_list))


if __name__ == '__main__':
    unittest.main()
