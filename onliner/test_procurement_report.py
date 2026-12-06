import io
import unittest
try:
    from openpyxl import load_workbook
except ImportError:
    raise unittest.SkipTest('openpyxl required')
from onliner.procurement_report import workbook

class ProcurementReportTests(unittest.TestCase):
    def test_report_contains_diagnostics_and_safe_strings(self):
        item={'id':1,'model':'=example','color':'black','catalog_lookup':{'product_id':'123'},'pricing':{'status':'no_offer','failure_stage':'variant','rejection_reasons':{'цвет':2},'rejection_examples':[{'name':'=supplier','reason':'цвет'}]}}
        wb=load_workbook(io.BytesIO(workbook(53,[item])))
        self.assertEqual(wb['Товары без цены']['E2'].data_type,'s')
        self.assertEqual(wb['Примеры поставщиков']['G2'].data_type,'s')
        self.assertEqual(wb['Причины несовпадений']['G2'].value,2)
        self.assertEqual(wb['Сводка']['D2'].value,1)
