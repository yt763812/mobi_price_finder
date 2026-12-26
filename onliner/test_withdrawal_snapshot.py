"""Shop list regression coverage; no live platform/database writes."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from onliner import withdrawal as w


class FakeDB:
    def __init__(self, locks=(), history=()):
        self.locks = set(locks)
        self.history = [dict(x) for x in history]
        self.calls = []

    def __enter__(self): return self
    def __exit__(self, *exc): pass

    def execute(self, sql, args=()):
        sql = ' '.join(sql.split())
        self.calls.append((sql, args))
        rows = []
        if sql.startswith('CREATE TABLE IF NOT EXISTS onliner_withdrawal_log'):
            pass
        elif sql.startswith('UPDATE onliner_withdrawal_log'):
            assert "state IN ('pending','sending')" in sql and 'created_at <= %s' in sql
            assert 'NOT (offer_id = ANY(%s::text[]))' in sql
            cutoff, existing = args
            for row in self.history:
                if row['state'] in ('pending','sending') and row['created_at'] <= cutoff and row['offer_id'] not in existing:
                    row.update(state='removed', detail='Отсутствие подтверждено API')
        elif sql.startswith('SELECT product_id FROM onliner_publication_locks'):
            rows = [{'product_id': pid} for pid in self.locks.intersection(args[0])]
        elif sql.startswith('SELECT * FROM onliner_withdrawal_log'):
            rows = sorted(self.history, key=lambda x:x['id'], reverse=True)[:100]
        else:
            raise AssertionError(sql)
        return SimpleNamespace(fetchall=lambda:rows)


def offer(i, pid=None):
    return {'id':str(i), 'productId':pid if pid is not None else i+10000,
            'vendor':'Apple', 'model':f'Model {i}', 'price':'100.00'}


class ShopSnapshotTests(unittest.TestCase):
    def snapshot(self, rows, db, *, include_journal=True):
        with patch.object(w.pub,'authorize') as auth, \
             patch.object(w.pub,'read_positions',return_value=rows) as read, \
             patch.object(w.pub,'is_locked',side_effect=AssertionError('N+1 lock lookup')), \
             patch.object(w.store,'connect',return_value=db) as connect:
            result = w.shop_snapshot() if include_journal else w.list_positions()
            auth.assert_called_once()
            read.assert_called_once()
            connect.assert_called_once()
        return result

    def test_constant_number_of_queries_and_multiple_offers_per_product(self):
        for count in (1, 1000, 2500):
            with self.subTest(count=count):
                rows = [offer(i) for i in range(count)]+[offer(count,10000)]
                db = FakeDB(locks=('10000','99999'))
                snapshot = self.snapshot(rows, db)
                self.assertEqual(len(db.calls),4)
                self.assertEqual(len(snapshot['rows']),count+1)
                self.assertTrue(snapshot['rows'][0]['locked'])
                self.assertTrue(snapshot['rows'][-1]['locked'])
                self.assertEqual(sum(r['locked'] for r in snapshot['rows']),2)
                self.assertEqual(len(db.calls[2][1][0]),count) # deduplicated IDs
                self.assertEqual(snapshot['rows'][0]['name'],'Model 0')
                self.assertEqual(snapshot['rows'][0]['price'],'100.00')

    def test_bulk_journal_reconciliation_uses_offer_id_and_timestamp(self):
        older = datetime.now(timezone.utc)-timedelta(minutes=5)
        future = older+timedelta(hours=1)
        history = [dict(id=i,offer_id=oid,product_id='10000',state=state,created_at=stamp,detail='old')
                   for i,oid,state,stamp in [
                    (1,'0','pending',older),(2,'missing','pending',older),
                    (3,'absent','sending',older),(4,'new','sending',future),
                    (5,'gone','error',older),(6,'done','removed',older)]]
        db = FakeDB(history=history)
        snapshot = self.snapshot([offer(0)],db)
        self.assertEqual(len(db.calls),4)
        by_id={x['id']:x for x in snapshot['journal']}
        self.assertEqual([by_id[i]['state'] for i in range(1,7)],
                         ['pending','removed','removed','sending','error','removed'])
        self.assertEqual(by_id[2]['created_at'],older.isoformat())
        self.assertEqual(by_id[2]['detail'],'Отсутствие подтверждено API')

    def test_empty_valid_export_and_legacy_list(self):
        db = FakeDB(locks=('10000',))
        self.assertEqual(self.snapshot([],db),{'rows':[],'journal':[]})
        self.assertEqual(db.calls[1][1][1],[])
        self.assertEqual(db.calls[2][1][0],[])
        db = FakeDB(locks=('10000',))
        self.assertTrue(self.snapshot([offer(0)],db,include_journal=False)[0]['locked'])
        self.assertEqual(len(db.calls),3)

    def test_invalid_export_does_not_touch_database(self):
        for rows in ([offer(0),offer(0)], [dict(id='x',productId='')]):
            with patch.object(w.pub,'authorize'), patch.object(w.pub,'read_positions',return_value=rows), \
                 patch.object(w.store,'connect') as connect:
                with self.assertRaises(ValueError):w.shop_snapshot()
                connect.assert_not_called()
