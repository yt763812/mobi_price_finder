import unittest
from unittest.mock import MagicMock,patch
from onliner import supplier_index as si, availability as av, comparison as cmp, product_identity as identity


class SupplierIndexTests(unittest.TestCase):
    def make(self):
        connect=MagicMock()
        conn=connect.return_value.__enter__.return_value
        conn.execute.return_value.fetchone.return_value={'n':0}
        with patch.object(si,'version',return_value='v'),patch.object(si,'setting',side_effect=lambda key,d,a,b:d):
            index=si.Discovery(connect,active=True)
        return index,conn

    def test_exact_legacy_derivation(self):
        for name in ('iPhone 16 128GB Pink A3286','Xiaomi 14T Pro 12/512 Blue (No Charger) eu',
                     'Samsung Galaxy A56 8/256 Graphite (A566B)','OnePlus Watch Lite OPWWE262 Black eu',
                     'Samsung Galaxy Tab A11 4/64Gb Wifi Gray','Realme 16 Pro+ 8/256Gb',
                     'Poco X7 Pro 5G 12/512 Black','Airpods Max (2024) Purple',
                     'iPhone 16 Plus 128 Teal SIM+eSIM','Redmi Note 14 Pro 5G 8/256 NFC Green (No Charger) eu',
                     'Fridge unfamiliar product'):
            p=si.derive(name)
            self.assertTrue(si.valid(p),name)
            self.assertEqual(p['variant'],av.variant(name))
            self.assertEqual(set(p['names']),{cmp.nrm(identity.normalize_name(name)),cmp.nrm(identity.normalize_device_name(name))})

    def test_hit_does_not_parse_and_price_change_does_not_matter(self):
        index,_=self.make()
        name='Apple iPad Air 11 256GB Silver'
        p=si.derive(name)
        with patch.object(si,'derive',side_effect=AssertionError('reparse')):
            for price in (100,200):
                self.assertEqual(index.get(dict(original_name=name,discovery_payload=p,price=price)),(p['variant'],set(p['names'])))
        self.assertEqual(index.finish()['hits'],2)

    def test_miss_flush_and_pending_reuse(self):
        index,conn=self.make()
        name='New Device 8/256GB Black'
        with patch.object(si,'derive',wraps=si.derive) as derive:
            index.get({'original_name':name})
            index.get({'original_name':name})
            self.assertEqual(derive.call_count,1)
        cur=conn.cursor.return_value.__enter__.return_value;cur.rowcount=1
        self.assertEqual(index.finish()['written'],1)
        sql,data=cur.executemany.call_args.args
        self.assertIn('ON CONFLICT',sql)
        self.assertEqual(data[0][0],si.name_hash(name))

    def test_bad_cache_and_failed_write_fall_back(self):
        index,conn=self.make()
        name='iPhone 16 128GB Pink'
        result=index.get(dict(original_name=name,discovery_payload={'variant':{}}))
        self.assertEqual(result[0],av.variant(name))
        conn.cursor.return_value.__enter__.return_value.executemany.side_effect=RuntimeError('db')
        self.assertEqual(index.finish()['write_errors'],1)
        self.assertEqual(index.get({'original_name':name})[0],av.variant(name))

    def test_read_query_uses_literal_name_and_version(self):
        index,_=self.make();cur=MagicMock();index.query(cur)
        sql,params=cur.execute.call_args.args
        self.assertIn('d.original_name=o.original_name',sql)
        self.assertIn('d.parser_version=%s',sql)
        self.assertIn('o.updated_at',sql)
        self.assertEqual(params,('v',))
        index.disable_read();index.query(cur)
        self.assertNotIn('supplier_name_discovery',cur.execute.call_args.args[0])

    def test_disabled_index_does_not_connect(self):
        conn=MagicMock();index=si.Discovery(conn)
        index.get({'original_name':'iPhone 16 128GB Black'})
        conn.assert_not_called()
        self.assertEqual(index.finish()['mode'],'legacy')
