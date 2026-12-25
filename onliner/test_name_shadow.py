import copy
from decimal import Decimal
import os
import unittest
from unittest.mock import patch

from . import name_shadow, test_combined_scan as scan


def report(model, pid='501'):
    sheets = scan.sheets()
    rows = sheets[0][1]
    rows[1:] = [['Мобильные телефоны', model, 'черный', 2500, 'test',
                 dict(status='exact', section_id='181', product_id=pid,
                      title=model.split(' ', 1)[1] + ' (черный)')]]
    return sheets


class NameTests(unittest.TestCase):
    def compare(self, model, name, **changes):
        rows = report(model)
        original = copy.deepcopy(rows)
        offer = dict(scan.offers()[0], original_name=name, **changes)
        runner = scan.CombinedScanTests()
        with patch.object(scan, 'offers', return_value=[offer]), patch.dict(os.environ, {'ONLINER_NAME_SHADOW':'0'}):
            before, queries = runner.run_scan(original, True, Decimal('3'))
            os.environ['ONLINER_NAME_SHADOW'] = '1'
            after, calls = runner.run_scan(rows, True, Decimal('3'))
        self.assertEqual(queries, calls)
        self.assertEqual(original, rows)
        self.assertEqual(before['pricing'], after['pricing'])
        return after['supplier_scan']['name_shadow']

    def test_dynamic_models(self):
        for model, short in [('Samsung Galaxy A56','Galaxy A56'), ('Samsung Galaxy A56','Samsung A 56'),
                             ('Xiaomi Redmi Note 14','Redmi Note14'), ('Xiaomi Redmi Note 14','RedmiNote 14'),
                             ('Samsung Galaxy S28 Ultra','Samsung S28Ultra')]:
            with self.subTest(short=short):
                result = self.compare(model+' 5G 8/256GB', short+' 5G 8/256 Black')
                self.assertEqual(result['sample_ids'], ['501'], result)

    def test_conflicts(self):
        model = 'Samsung Galaxy A56 5G 8/256GB'
        for suffix in ['4G 8/256 Black', '5G 8/128 Black', '5G 12/256 Black',
                       '5G 8/256 White', 'Pro 5G 8/256 Black', '5G 8/256 Black assisst']:
            with self.subTest(suffix=suffix):
                self.assertEqual(self.compare(model, 'Galaxy A56 '+suffix)['additional_cards'], 0)
        for changes in [dict(delivery_workdays=3), dict(condition_tags=['used']), dict(price=0)]:
            self.assertEqual(self.compare(model, 'Galaxy A56 5G 8/256 Black', **changes)['additional_cards'], 0)

    def test_existing_match(self):
        self.assertEqual(self.compare('Samsung Galaxy A56 5G 8/256GB',
                                     'Samsung A56 5G 8/256 Black')['additional_cards'], 0)

    def test_error_isolated(self):
        with patch.object(name_shadow.NameShadow, '_observe', side_effect=ValueError):
            result = self.compare('Samsung Galaxy A56 5G 8/256GB', 'Galaxy A56 5G 8/256 Black')
            self.assertTrue(result['partial'])
            self.assertEqual(result['error_ValueError'], 1)

    def test_multiple_product_ids_and_limit(self):
        sheets = report('Samsung Galaxy A56 5G 8/256GB')
        rows = sheets[0][1][1:]
        rows.append(copy.deepcopy(rows[0]))
        rows[1][-1]['product_id'] = '502'
        trial = name_shadow.NameShadow(rows, [r[-1] for r in rows], Decimal('3'), {})
        offer = dict(scan.offers()[0], original_name='Galaxy A56 5G 8/256 Black')
        trial.observe(offer)
        self.assertEqual(trial.counts['ambiguous_card'], 1)
        self.assertFalse(trial.winners)
        with patch.object(name_shadow, 'MAX_CHECKS', 3):
            trial.observe(offer)
        self.assertTrue(trial.stopped)
        self.assertFalse(trial.winners)

    def test_duplicate_offers_and_late_pricing(self):
        row = report('Samsung Galaxy A56 5G 8/256GB')[0][1][1]
        trial = name_shadow.NameShadow([row], [row[-1]], Decimal('3'), {})
        for _ in range(2):
            trial.observe(dict(scan.offers()[0], original_name='Galaxy A56 5G 8/256 Black'))
        row.append({'status':'no_offer'})
        self.assertEqual(trial.summary()['additional_cards'], 1)
        row[-1]['status'] = 'ok'
        self.assertEqual(trial.summary()['additional_cards'], 0)

    def test_supplier_separators_and_brands(self):
        for short in ['Самсунг А56', 'SAMSUNG-A56', 'Смартфон: Galaxy A-56',
                      'Mobile phone Samsung Galaxy A56', 'Смартфон Самсунг A56']:
            with self.subTest(short=short):
                result = self.compare('Samsung Galaxy A56 5G 8/256GB', short+' 5G 8/256 Black')
                expected = 0 if short in ('SAMSUNG-A56', 'Mobile phone Samsung Galaxy A56') else 1
                self.assertEqual(result['additional_cards'], expected, result)
        result = self.compare('Xiaomi Redmi Note 14 5G 8/256GB', 'Редми Note-14 5G 8/256 Black')
        self.assertEqual(result['additional_cards'], 1)

    def test_bad_prefixes_and_variants(self):
        for short in ['Чехол Samsung-A56', 'Samsung/A56', 'Galaxy A56+', 'Galaxy A56 Pro',
                      'Galaxy A56 FE', 'Samsung-A56 assisst', 'Galaxy A56 Ultra']:
            with self.subTest(short=short):
                result = self.compare('Samsung Galaxy A56 5G 8/256GB', short+' 5G 8/256 Black')
                self.assertEqual(result['additional_cards'], 0)
