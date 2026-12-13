"""Real PostgreSQL integration test. Run only against a disposable test DB."""
import os
import unittest
from unittest.mock import patch
import uuid
import psycopg
from psycopg.rows import dict_row
from psycopg import sql
from onliner import supplier_index as si


@unittest.skipUnless(os.getenv('SUPPLIER_INDEX_TEST_DSN'),'requires disposable PostgreSQL')
class SupplierIndexPostgresTests(unittest.TestCase):
    def setUp(self):
        self.dsn=os.environ['SUPPLIER_INDEX_TEST_DSN']
        self.schema='si_test_'+uuid.uuid4().hex
        with psycopg.connect(self.dsn) as conn:
            conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.drop_schema)
        with self.connect() as conn:
            conn.execute("""CREATE TABLE suppliers(id bigint PRIMARY KEY,name text,
                delivery_workdays integer,validity_hours integer)""")
            conn.execute("""CREATE TABLE offers(original_name text,supplier_id bigint,
                price numeric,price_with_vat numeric,currency text,tax_status text,
                condition_tags jsonb,updated_at timestamptz)""")
            conn.execute("INSERT INTO suppliers VALUES (1,'test',1,168)")
            conn.execute("""INSERT INTO offers VALUES
                ('Apple iPad Air 11 256GB Silver',1,100,100,'USD','with_vat','[]',now()),
                ('iPhone 16 128GB Pink',1,200,200,'USD','with_vat','[]',now()),
                ('Stale device',1,5,5,'USD','with_vat','[]',now()-interval '10 days')""")

    def connect(self):
        # Startup option sets search_path without opening a transaction.
        # This reproduces the worker's freshly opened connection exactly.
        return psycopg.connect(self.dsn,row_factory=dict_row,
                              options='-c search_path='+self.schema)

    def drop_schema(self):
        with psycopg.connect(self.dsn) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))

    def scan(self,index):
        rows={}
        with index.stream() as cur:
            cur.itersize=1
            for offer in cur:
                rows[offer['original_name']]=(offer['price'],index.get(offer))
        return rows,index.finish()

    def test_cold_warm_and_legacy_scan_keep_cursor_alive(self):
        legacy,_=self.scan(si.Discovery(self.connect))
        cold,stats=self.scan(si.Discovery(self.connect,active=True))
        self.assertEqual(cold,legacy)
        self.assertEqual(stats['written'],2)
        with self.connect() as conn:
            conn.execute("UPDATE offers SET price=price+1")
        warm,stats=self.scan(si.Discovery(self.connect,active=True))
        self.assertEqual(stats['hits'],2)
        self.assertEqual(stats['parsed'],0)
        self.assertEqual(set(warm),set(legacy))
        for name,(price,payload) in warm.items():
            self.assertEqual(price,legacy[name][0]+1)
            self.assertEqual(payload,legacy[name][1])

    def test_open_error_restarts_on_fresh_connection(self):
        index=si.Discovery(self.connect,active=True)
        with patch.object(si,'INDEX_SQL',si.INDEX_SQL.replace('supplier_name_discovery d','missing_discovery_table d')):
            rows,stats=self.scan(index)
        legacy,_=self.scan(si.Discovery(self.connect))
        self.assertEqual(rows,legacy)
        self.assertEqual(stats['read_fallback'],1)
        self.assertEqual(stats['mode'],'legacy')

    def test_midstream_error_does_not_restart_or_duplicate(self):
        index=si.Discovery(self.connect,active=True)
        with self.assertRaisesRegex(RuntimeError,'sentinel'):
            with index.stream() as cur:
                next(cur)
                raise RuntimeError('sentinel')
        self.assertEqual(index.stats['read_fallback'],0)
