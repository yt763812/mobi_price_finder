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


# Regression coverage for the large-CSV transport and encoding.
class LargeCsvRegressionTest(unittest.TestCase):
    def test_local_api_configuration(self):
        from unittest.mock import Mock, patch
        from csv_telegram import configure_bot_api
        builder = Mock()
        builder.base_url.return_value = builder
        builder.base_file_url.return_value = builder
        builder.local_mode.return_value = builder
        with patch.dict('os.environ', {'TELEGRAM_LOCAL_API_URL': 'http://127.0.0.1:8081/'}):
            self.assertIs(configure_bot_api(builder), builder)
        builder.base_url.assert_called_once_with('http://127.0.0.1:8081/bot')
        builder.base_file_url.assert_called_once_with('http://127.0.0.1:8081/file/bot')
        builder.local_mode.assert_called_once_with(True)
        cloud_builder = Mock()
        with patch.dict('os.environ', {'TELEGRAM_LOCAL_API_URL': ''}):
            self.assertIs(configure_bot_api(cloud_builder), cloud_builder)
        cloud_builder.base_url.assert_not_called()

    def test_local_path_validation(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from csv_telegram import local_csv_path
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / 'api'
            root.mkdir()
            path = root / 'price.csv'
            path.write_bytes(b'123')
            outside = Path(tmp) / 'outside.csv'
            outside.write_bytes(b'123')
            with patch.dict('os.environ', {'TELEGRAM_API_FILES_ROOT': str(root)}):
                self.assertEqual(local_csv_path(str(path), 3), path)
                with self.assertRaises(ValueError):
                    local_csv_path(str(path), 4)
                with self.assertRaises(ValueError):
                    local_csv_path(str(outside), 3)
                with self.assertRaises(ValueError):
                    local_csv_path('price.csv', 3)

    def test_local_import_does_not_download_to_memory(self):
        import asyncio
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import AsyncMock, Mock, patch
        from csv_telegram import download_and_import
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'price.csv'
            # Sparse file: exercise the >300 MiB path without allocating RAM.
            with path.open('wb') as stream:
                stream.truncate(301 * 1024 * 1024)
            file = Mock(file_path=str(path))
            file.download_to_drive = AsyncMock()
            doc = Mock(file_size=path.stat().st_size)
            doc.get_file = AsyncMock(return_value=file)
            with patch.dict('os.environ', {'TELEGRAM_API_FILES_ROOT': tmp}), \
                 patch('csv_telegram.import_large_csv', return_value={'saved': 1}) as importer:
                result = asyncio.run(download_and_import(doc, 7, 'with_vat', True))
                self.assertEqual(result, {'saved': 1})
                importer.assert_called_once_with(path, 7, 'with_vat')
                file.download_to_drive.assert_not_called()
            self.assertTrue(path.exists())

    def test_large_cloud_csv_rejected_before_download(self):
        import asyncio
        from unittest.mock import AsyncMock, Mock
        from csv_telegram import download_and_import
        doc = Mock(file_size=301 * 1024 * 1024)
        doc.get_file = AsyncMock()
        with self.assertRaises(ValueError):
            asyncio.run(download_and_import(doc, 7, 'with_vat', False))
        doc.get_file.assert_not_called()

    def test_csv_encodings(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from large_csv_importer import _rows
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'price.csv'
            for encoding in ('utf-8-sig', 'cp1251'):
                path.write_bytes('Модель;Розничная цена\nТелефон;10,50\n'.encode(encoding))
                self.assertEqual(list(_rows(path)), [{'Модель': 'Телефон', 'Розничная цена': '10,50'}])
