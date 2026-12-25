from decimal import Decimal
import copy
import unittest
from unittest.mock import patch

from product_parser import parse_product
from . import color_audit, pricing, test_combined_scan as scan

MODEL = 'Google Pixel 10 Pro Fold 256GB'
COLOR = 'лунный камень'
CATEGORY = 'Мобильные телефоны'
LOOKUP = dict(title='Pixel 10 Pro Fold 16GB/256GB (лунный камень)',
              product_id='4903021', section_id='181', status='exact')
NAMES = ['Google Pixel 10 Pro 16Gb 256Gb (Moonstone) CA',
         'Google Pixel 10 Pro Fold 16Gb 256Gb (Moonstone) US',
         'Google Pixel 10 Pro 16GB/256GB (лунный камень)',
         'Google Pixel 10 Pro Fold 16GB/256GB (лунный камень)']


def offers():
    return [dict(original_name=name, supplier_id=i+1, supplier_name='test',
                 delivery_workdays=1 if i < 2 else 3, price=100 if i == 1 else 50,
                 currency='USD', tax_status='without_vat', condition_tags=[])
            for i, name in enumerate(NAMES)]


class PixelColorTests(unittest.TestCase):
    def test_parser(self):
        for i, name in enumerate(NAMES):
            parsed = parse_product(name)
            self.assertEqual(parsed['model'], 'PIXEL 10 PRO FOLD' if i % 2 else 'PIXEL 10 PRO')
            self.assertEqual(parsed['color'], 'moonstone')
        self.assertEqual(parse_product('Google Pixel 10 Pro XL')['model'], 'PIXEL 10 PRO XL')
        self.assertEqual(parse_product('Pixel 11 Pro Fold')['model'], 'PIXEL 11 PRO FOLD')

    def test_purchase(self):
        report = scan.sheets()
        report[0][1][1:] = [[CATEGORY, MODEL, COLOR, 1000, 'test', LOOKUP.copy()]]
        with patch.object(scan, 'offers', offers):
            scan.CombinedScanTests().run_scan(report, True, Decimal('3'))
        row = next(r for _, rows in report for r in rows[1:] if r[1] == MODEL)
        self.assertEqual(row[-1]['status'], 'ok')
        self.assertEqual(row[-1]['supplier_id'], 2)

    def test_conflicts(self):
        for token, other in [('Fold', 'XL'), ('Fold', ''), ('256Gb', '512Gb'),
                             ('16Gb', '12Gb'), ('Moonstone', 'Jade'),
                             ('Moonstone', 'Moonstone Jade')]:
            name = NAMES[1].replace(token, other)
            self.assertIsNotNone(pricing.offer_mismatch(dict(original_name=name),
                                 MODEL, COLOR, CATEGORY, LOOKUP), name)
        self.assertFalse(pricing.identity.color_matches('google pixel 9 pro fold', COLOR, 'moonstone'))

    def test_read_only(self):
        row = dict(model=MODEL, color=COLOR, category=CATEGORY, catalog_lookup=LOOKUP,
                   pricing=dict(status='no_offer', rejection_reasons={'цвет не подтверждён': 1}))
        before = copy.deepcopy(row)
        result = color_audit.audit([row], offers(), ({}, {}), Decimal('3'), float('inf'), '4903021')
        self.assertEqual(row, before)
        self.assertEqual(result['focus'], dict(identity_ok=2, eligible_now=1, ineligible=1))
        self.assertEqual(result['eligible_cards'], 1)
        self.assertEqual(result['review_cards'], 0)

    def test_unknown_finish_is_only_a_hypothesis(self):
        row = dict(model=MODEL, color=COLOR, category=CATEGORY, catalog_lookup=LOOKUP,
                   pricing=dict(status='no_offer', rejection_reasons={'цвет не подтверждён': 1}))
        offer = dict(offers()[1], original_name=NAMES[1].replace('Moonstone', 'Lunar Mist'))
        result = color_audit.audit([row], [offer], ({}, {}), Decimal('3'), float('inf'))
        self.assertEqual(result['review_cards'], 1)
        self.assertEqual(result['eligible_cards'], 0)
        self.assertEqual(result['unverified_phrase'], 1)
