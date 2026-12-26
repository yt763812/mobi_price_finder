import unittest
from unittest.mock import MagicMock,patch
from onliner import supplier_index as si, availability as av, comparison as cmp, product_identity as identity
from onliner.name_memo import NameMemo
from onliner import supplier_prefilter as sf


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

    def test_bounded_memory_cache_is_versioned_and_returns_independent_values(self):
        memo=NameMemo(2000)
        name='Apple iPad Air 11 256GB Silver'
        derived=si.derive(name)
        memo.bind('v1')
        memo.put(name,derived)
        self.assertGreater(memo.estimated_bytes,0)
        memo.get(name)['names'].clear()
        self.assertEqual(memo.get(name),derived)
        for i in range(50):
            memo.put(str(i)+name,derived)
        self.assertLessEqual(memo.estimated_bytes,memo.budget)
        self.assertEqual(memo.get(name),derived)
        memo.bind('v1')
        self.assertEqual(memo.get(name),derived)
        memo.bind('v2')
        self.assertIsNone(memo.get(name))
        self.assertEqual(memo.estimated_bytes,0)

    def test_memory_reuses_only_name_without_persistent_writes(self):
        connect=MagicMock()
        conn=connect.return_value.__enter__.return_value
        conn.execute.return_value.fetchone.return_value={'n':0}
        memo=NameMemo(5000)
        name='iPhone 16 128GB Pink A3286'
        expected=si.derive(name)
        with patch.object(si,'version',return_value='v'), \
             patch.object(si,'setting',side_effect=lambda key,d,a,b:0 if key=='SUPPLIER_INDEX_WRITE_LIMIT' else d), \
             patch.object(si,'derive', wraps=si.derive) as derive:
            first=si.Discovery(connect,active=True,memo=memo)
            first.get({'original_name':name,'supplier_id':1,'price':100})
            self.assertEqual(first.finish()['parsed'],1)
            second=si.Discovery(connect,active=True,memo=memo)
            self.assertEqual(second.get({'original_name':name,'supplier_id':2,'price':999}),
                             (expected['variant'],set(expected['names'])))
            self.assertEqual(second.finish()['memory_hits'],1)
            self.assertEqual(second.finish()['parsed'],0)
            self.assertEqual(second.finish()['written'],0)
            derive.assert_called_once_with(name)
        conn.cursor.assert_not_called()

    def test_cold_prefilter_reads_all_fresh_offers_without_obsolete_join(self):
        connect=MagicMock()
        conn=connect.return_value.__enter__.return_value
        conn.execute.return_value.fetchone.side_effect=[{'n':750000},{'n':0}]
        with patch.object(si,'version',return_value='v'), \
             patch.object(sf,'memory_memo',return_value=None):
            index=sf.FilteredDiscovery(connect,active=True,model_keys=['iphone 16'])
        cur=MagicMock()
        index.query(cur)
        cur.execute.assert_called_once_with(si.LEGACY_SQL)
        self.assertEqual(index.finish()['mode'],'indexed_cold')
        self.assertFalse(index.finish()['sql_filter'])


    def test_warm_prefilter_retains_macbook_articles_and_short_names(self):
        connect=MagicMock()
        conn=connect.return_value.__enter__.return_value
        conn.execute.return_value.fetchone.side_effect=[{'n':100},{'n':100}]
        with patch.object(si,'version',return_value='v'), \
             patch.object(sf,'memory_memo',return_value=None),patch.object(sf,'enabled',return_value=True):
            index=sf.FilteredDiscovery(connect,active=True,model_keys=['macbook air m5 15'],
                                       include_macbooks=True,macbook_articles=['MDVH4','Z1L000009'])
        cur=MagicMock()
        index.query(cur)
        sql,params=cur.execute.call_args.args
        self.assertIn('OR o.original_name ~* %s',sql)
        self.assertIn('MDVH4',params[-1])
        self.assertIn('Z1L000009',params[-1])
        self.assertIn('mb',params[-1])
        self.assertEqual(sql.count('%s'),len(params))
