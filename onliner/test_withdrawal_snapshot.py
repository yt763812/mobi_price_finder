"""Shop list regression coverage; no live platform/database writes."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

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


class WithdrawalTests(unittest.TestCase):
    def run_withdraw(self, status=202, remaining=(), *, entries=None, active=False, error=None):
        entries = entries if entries is not None else [{'id':'1','product_id':'10001'}]
        conn = MagicMock()
        conn.__enter__.return_value = conn
        conn.execute.return_value.fetchone.return_value = (1,) if active else None
        session = MagicMock()
        session.__enter__.return_value = session
        session.delete.return_value.status_code = status
        session.delete.side_effect = error
        with patch.object(w.requests,'Session',return_value=session), \
             patch.object(w.pub,'publication_mode',return_value='on'), \
             patch.object(w.pub,'authorize'), \
             patch.object(w.pub,'read_positions',side_effect=[[offer(1),offer(2)],remaining]) as read, \
             patch.object(w.store,'connect',return_value=conn), \
             patch.object(w,'record') as record:
            result = w.withdraw(42,entries)
            return result,session,record,read

    def test_exact_documented_b2b_delete_and_confirmation(self):
        result,session,record,read = self.run_withdraw(remaining=[offer(2)])
        session.delete.assert_called_once_with('https://b2bapi.onliner.by/pricelists',
                                               json=['1'],timeout=30,allow_redirects=False)
        self.assertEqual(result['state'],'removed')
        self.assertEqual(result['removed_count'],1)
        self.assertEqual(read.call_count,2)
        self.assertEqual([x.args[2] for x in record.call_args_list],['sending','pending','removed'])

    def test_rejection_retains_lock_and_does_not_retry(self):
        result,session,record,read = self.run_withdraw(status=405)
        session.delete.assert_called_once()
        self.assertEqual(result['state'],'error')
        self.assertIn('HTTP 405',result['detail'])
        self.assertEqual(read.call_count,1)
        self.assertEqual([x.args[2] for x in record.call_args_list],['sending','error'])

    def test_partial_confirmation_distinguishes_selected_ids(self):
        result,session,record,_ = self.run_withdraw(remaining=[offer(2)],entries=[
            {'id':'1','product_id':'10001'},{'id':'2','product_id':'10002'}])
        self.assertEqual(session.delete.call_args.kwargs['json'],['1','2'])
        self.assertEqual((result['state'],result['removed_count'],result['pending_count']),('pending',1,1))
        self.assertEqual(record.call_args.args[1],{'1':'10001'})

    def test_accepted_but_read_unavailable_is_pending(self):
        result,session,record,_ = self.run_withdraw(remaining=ValueError('bad export'))
        session.delete.assert_called_once()
        self.assertEqual(result['state'],'pending')
        self.assertEqual([x.args[2] for x in record.call_args_list],['sending','pending'])

    def test_active_publication_never_sends_delete(self):
        result,session,record,_ = self.run_withdraw(active=True)
        session.delete.assert_not_called()
        self.assertEqual(result['state'],'blocked')
        self.assertEqual(record.call_args.args[2],'blocked')

    def test_wrong_offer_product_rejected_before_any_mutation(self):
        with patch.object(w.requests,'Session') as session, \
             patch.object(w.pub,'publication_mode',return_value='on'), \
             patch.object(w.pub,'authorize'), \
             patch.object(w.pub,'read_positions',return_value=[offer(1)]), \
             patch.object(w.store,'connect') as connect:
            with self.assertRaises(ValueError):
                w.withdraw(42,[{'id':'1','product_id':'10002'}])
            connect.assert_not_called()
            session.return_value.__enter__.return_value.delete.assert_not_called()

    def test_locked_status_is_live_and_exact_per_offer(self):
        conn = MagicMock()
        conn.__enter__.return_value = conn
        now=datetime.now(timezone.utc)
        conn.execute.return_value.fetchall.return_value = [
            dict(product_id='10001',locked_at=now,offer_id='1'),
            dict(product_id='10002',locked_at=now,offer_id='2')]
        with patch.object(w.store,'connect',return_value=conn), \
             patch.object(w.pub,'authorize'), \
             patch.object(w.pub,'read_positions',return_value=[offer(1),offer(3,10001),offer(4)]) as read:
            rows=w.locked_products()
            read.assert_called_once()
            self.assertEqual([x['id'] for x in rows[0]['active_offers']],['1','3'])
            self.assertEqual(rows[1]['active_offers'],[])
            read.side_effect=ValueError('bad export')
            self.assertTrue(all(x['active_offers'] is None for x in w.locked_products()))
