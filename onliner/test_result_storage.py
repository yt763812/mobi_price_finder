import unittest
from unittest.mock import MagicMock, patch

from onliner import store


HEADER = [
    'Категория магазина', 'Модель магазина', 'Цвет магазина', 'Цена, BYN',
    'Причина', 'productId Onliner', 'Актуальных поставщиков',
    'Приоритет ассортимента', 'Результат поиска в каталоге', 'Рекомендация цены',
]


def row(n, price=100, pricing=None, lookup=None):
    return ['Мобильные телефоны', f'Phone {n}', 'black', price,
            'review', str(n), 1, 'normal',
            lookup or {'status': 'exact', 'product_id': str(n)},
            pricing or {'status': 'ok', 'supplier_id': 7}]


class ResultStorageTests(unittest.TestCase):
    def database(self, previous=None, profiles=()):
        connect = MagicMock()
        conn = connect.return_value.__enter__.return_value
        cursor = conn.cursor.return_value.__enter__.return_value
        events = []

        def execute(sql, params=None):
            events.append(('execute', sql, params))
            result = MagicMock()
            result.fetchall.return_value = list(profiles)
            result.fetchone.return_value = previous
            return result

        conn.execute.side_effect = execute
        cursor.executemany.side_effect = lambda sql, values: events.append(
            ('batch', sql, list(values)))
        return connect, conn, cursor, events

    def test_large_review_queue_uses_bounded_ordered_batches(self):
        connect, conn, _, events = self.database()
        rows = [row(i) for i in range(3542)] + [row(0, 200)]
        sheets = [('Можно добавить', [HEADER, *rows[:658]]),
                  ('Проверить', [HEADER, *rows[658:]])]
        with patch.object(store, 'connect', connect):
            result = store.complete(104, sheets, {'test': True}, {'products': 1})
        batches = [event[2] for event in events if event[0] == 'batch']
        self.assertEqual(list(map(len, batches)), [500]*7 + [43])
        values = [value for batch in batches for value in batch]
        self.assertEqual(values[0][0], values[-1][0])
        self.assertEqual((values[0][6], values[-1][6]), (100, 200))
        self.assertEqual((values[657][10], values[658][10]), ('pending', 'needs_review'))
        self.assertEqual(result['candidate_rows'], 658)
        self.assertEqual(result['uncertain_rows'], 2885)
        self.assertEqual(result['result_storage'], {'rows': 3543, 'batches': 8, 'proof_checks': 0})
        self.assertIn('FROM onliner_fixed_prices', events[-2][1])
        self.assertIn("state='completed'", events[-1][1])
        self.assertNotIn('status=EXCLUDED.status', store.RESULT_UPSERT)
        self.assertNotIn('decision_by', store.RESULT_UPSERT)
        conn.commit.assert_not_called()
        connect.return_value.__exit__.assert_called_once_with(None, None, None)

    def test_manufacturer_proof_flushes_before_decision_and_profiles_preserved(self):
        lookup = {'status': 'exact', 'product_id': '1', 'section_id': '181',
                  'manufacturer_id': '2'}
        pricing = {'status': 'ok', 'supplier_id': 7, 'manufacturer_proof': ['new'],
                   'recommended_byn': '100'}
        prior = {'id': 42, 'status': 'approved', 'pricing': {'manufacturer_proof': ['old']},
                 'catalog_lookup': lookup}
        profile = {'product_id': '1', 'section_id': '181', 'manufacturer_id': '2',
                   'supplier_id': '7', 'profile': {'manufacturer': 'example'}}
        connect, _, _, events = self.database(previous=prior, profiles=[profile])
        report = [('Можно добавить', [HEADER, row(1), row(1, pricing=pricing, lookup=lookup)])]
        with patch.object(store, 'connect', connect):
            result = store.complete(1, report, {}, {})
        self.assertEqual([x[0] for x in events], ['execute', 'batch', 'execute',
                         'execute', 'execute', 'batch', 'execute', 'execute'])
        self.assertIn('FOR UPDATE', events[2][1])
        self.assertEqual(events[3][2], ('pending', 42))
        self.assertEqual(events[4][2], (42, 'pending'))
        self.assertEqual(events[5][2][0][13].obj['publication_profile'], profile['profile'])
        self.assertEqual(result['result_storage']['proof_checks'], 1)

    def test_error_rolls_back_whole_snapshot_no_completed_status(self):
        connect, conn, cursor, events = self.database()
        cursor.executemany.side_effect = RuntimeError('write failure')
        with patch.object(store, 'connect', connect):
            with self.assertRaisesRegex(RuntimeError, 'write failure'):
                store.complete(1, [('Проверить', [HEADER, row(1)])], {}, {})
        self.assertFalse(any("state='completed'" in e[1] for e in events))
        conn.commit.assert_not_called()
        self.assertIs(connect.return_value.__exit__.call_args.args[0], RuntimeError)

    def test_validation_preserved_and_no_partial_commit(self):
        connect, conn, _, events = self.database()
        invalid = row(999)
        invalid[6] = -1
        with patch.object(store, 'connect', connect), patch.object(store, 'RESULT_BATCH_SIZE', 1):
            with self.assertRaisesRegex(RuntimeError, 'invalid supplier count'):
                store.complete(1, [('Можно добавить', [HEADER, row(1), invalid])], {}, {})
        self.assertEqual(len([e for e in events if e[0] == 'batch']), 1)
        self.assertFalse(any("state='completed'" in e[1] for e in events))
        conn.commit.assert_not_called()
        self.assertIs(connect.return_value.__exit__.call_args.args[0], RuntimeError)
