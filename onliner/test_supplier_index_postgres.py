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
                condition_tags jsonb,updated_at timestamptz,stock_quantity numeric)""")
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


    def test_prefilter_preserves_exact_and_prefix_and_uncached(self):
        from onliner.supplier_prefilter import FilteredDiscovery
        names=['Apple iPad Air 11 256GB Silver','iPhone 16 128GB Pink']
        self.scan(si.Discovery(self.connect,active=True))
        with self.connect() as conn:
            conn.execute("""INSERT INTO offers VALUES
                ('Unknown new refrigerator',1,5,5,'USD','with_vat','[]',now()),
                ('Previously cached unrelated',1,10,10,'USD','with_vat','[]',now()),
                ('Old index revision',1,8,8,'USD','with_vat','[]',now()),
                ('Malformed payload',1,6,6,'USD','with_vat','[]',now())""")
            import json
            for name,version,payload in (
                ('Previously cached unrelated',si.version(),si.derive('Previously cached unrelated')),
                ('Old index revision','old',si.derive('Old index revision')),
                ('Malformed payload',si.version(),{'names':'bad','variant':None})):
                model=(payload.get('variant') or {}).get('model')
                conn.execute(si.UPSERT,(si.name_hash(name),name,version,model,json.dumps(payload)))
        key=si.derive(names[1])['variant']['model']
        with patch.dict(os.environ,{'SUPPLIER_INDEX_SQL_FILTER':'1','SUPPLIER_INDEX_WRITE_LIMIT':'0'}):
            index=FilteredDiscovery(self.connect,active=True,model_keys=[key],first_words=['apple'])
            rows,stats=self.scan(index)
            self.assertEqual(set(rows),set(names+['Unknown new refrigerator','Old index revision','Malformed payload']))
            self.assertEqual(stats['mode'],'indexed_filtered')
            self.assertEqual(stats['hits'],2)
            self.assertEqual(stats['invalid'],1)
            self.assertEqual(stats['hit_pct_scope'],'transferred_eligible')
        with patch.dict(os.environ,{'SUPPLIER_INDEX_SQL_FILTER':'0','SUPPLIER_INDEX_WRITE_LIMIT':'0'}):
            rows,_=self.scan(FilteredDiscovery(self.connect,active=True,model_keys=[key],first_words=['apple']))
            self.assertIn('Previously cached unrelated',rows)

    def test_prefilter_same_combined_report_as_full_scan(self):
        import copy
        from decimal import Decimal
        from onliner import pricing,store
        from onliner.test_combined_scan import sheets,offers
        with self.connect() as conn:
            conn.execute('DELETE FROM offers')
            conn.execute('DELETE FROM suppliers')
            for o in offers():
                conn.execute('INSERT INTO suppliers VALUES (%s,%s,%s,168) ON CONFLICT DO NOTHING',
                             (o['supplier_id'],o['supplier_name'],o['delivery_workdays']))
                import json
                conn.execute("""INSERT INTO offers VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,now())""",
                    (o['original_name'],o['supplier_id'],o['price'],None,o['currency'],o['tax_status'],json.dumps(o['condition_tags'])))
            conn.execute("INSERT INTO offers VALUES ('Unrelated washing machine',1,1,1,'USD','with_vat','[]',now())")
        self.scan(si.Discovery(self.connect,active=True))
        first=sheets();second=copy.deepcopy(first)
        with patch.object(store,'connect',self.connect),patch.object(store,'learned_colors',return_value=[]), \
             patch('price_history.get_bsb_usd_sale_rate',return_value=Decimal(3)), \
             patch.dict(os.environ,{'SUPPLIER_DISCOVERY_INDEX':'1','SUPPLIER_INDEX_WRITE_LIMIT':'0',
                                    'PROCUREMENT_SHADOW_ENABLED':'0','SUPPLIER_INDEX_SQL_FILTER':'0'}):
            before=pricing.annotate(first,combined=True)
            with patch.dict(os.environ,{'SUPPLIER_INDEX_SQL_FILTER':'1'}):
                after=pricing.annotate(second,combined=True)
        self.assertEqual(before['availability'],after['availability'])
        self.assertEqual(before['pricing'],after['pricing'])
        self.assertEqual(first,second)
        self.assertLess(after['supplier_scan']['rows'],before['supplier_scan']['rows'])


    def test_catalog_technical_observation_refresh_and_search(self):
        import reference_catalog as rc
        import catalog_fact_candidates as technical
        with self.connect() as conn:
            rc.init_schema(conn)
            for record in (
                rc.Reference('onliner','1/2','1','Стиральные машины','Bosch','Bosch WGG244F0BY 9 kg 230 V'),
                rc.Reference('onliner','1/2','2','Планшеты','Samsung','Samsung Galaxy Tab SM-X130 4/64GB Wi-Fi'),
                rc.Reference('onliner','1/2','3','Прочее','Example','Example device')):
                conn.execute(rc.UPSERT,record.values(1))
        first=technical.refresh(connect=self.connect)
        self.assertEqual(first['observed'],3)
        self.assertEqual(first['stored'],2)
        self.assertEqual(first['with_codes'],2)
        self.assertEqual(technical.overview(connect=self.connect)['total'],2)
        result=technical.search('WGG244F0BY',connect=self.connect)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]['external_id'],'1')
        with self.connect() as conn:
            conn.execute(rc.UPSERT,rc.Reference('onliner','1/2','1','Стиральные машины','Bosch','Bosch device').values(2))
        self.assertEqual(technical.refresh(connect=self.connect)['stored'],1)
        self.assertEqual(technical.search('WGG244F0BY',connect=self.connect),[])


    def test_bulk_proposals_batch_audit_and_rollback(self):
        import json
        import manufacturer_facts as mf
        from onliner import bulk_procurement as bulk
        from onliner.test_bulk_procurement import target,offer
        t=target()
        t['samples']=[offer()]
        # Isolated fixture only: invented code; not production manufacturer data.
        summary,groups,proposals=bulk.analyze([t],{}, {},mf.Facts([]),3)
        self.assertEqual(len(proposals),1)
        p=proposals[0]
        with self.connect() as conn:
            conn.execute("CREATE TABLE onliner_jobs(id bigint PRIMARY KEY,state text)")
            conn.execute("INSERT INTO onliner_jobs VALUES (1,'completed')")
            mf.prepare(conn)
            bulk.init(conn)
            conn.execute("INSERT INTO procurement_bulk_runs(job_id,summary,groups,proposals) VALUES (1,%s::jsonb,%s::jsonb,%s::jsonb)",
                         tuple(json.dumps(x,ensure_ascii=False) for x in (summary,groups,proposals)))
        before=len(mf.load(connect=self.connect))
        item=dict(id=p['id'],source_url='https://example.invalid/test-fixture',evidence='Test fixture only, not a real manufacturer code.')
        invalid=dict(item,id='f'*64)
        with self.assertRaises(ValueError):
            bulk.approve_batch(1,[item,invalid],42,connect=self.connect)
        self.assertEqual(len(mf.load(connect=self.connect)),before)
        self.assertEqual(bulk.dashboard(connect=self.connect)['total'],1)
        saved=bulk.approve_batch(1,[item],42,connect=self.connect)
        self.assertEqual(len(saved['ids']),1)
        self.assertEqual(len(mf.load(connect=self.connect)),before+1)
        self.assertEqual(bulk.dashboard(connect=self.connect)['total'],0)
        with self.connect() as conn:
            r=conn.execute("SELECT actor_id,fact_id FROM procurement_bulk_decisions").fetchone()
            self.assertEqual(r['actor_id'],42)
            self.assertEqual(r['fact_id'],saved['ids'][0])
            conn.execute("INSERT INTO onliner_jobs VALUES (2,'running')")
        self.assertFalse(bulk.dashboard(connect=self.connect)['current'])
        with self.assertRaises(ValueError):
            bulk.approve_batch(1,[item],42,connect=self.connect)


    def test_manufacturer_research_cache_and_prefill(self):
        from manufacturer_research import run,cached,public_result
        p=dict(id='a'*64,draft=dict(model='QCY H3',source_model='qcy h3',field='model_code',
                                  value='BH23H3A',selectors=['BH23H3A']))
        with patch.dict('os.environ',{'EXA_API_KEY':'test-only','TAVILY_API_KEY':'','BRAVE_SEARCH_API_KEY':'','MANUFACTURER_SEARCH_PROVIDERS':'exa','MANUFACTURER_RESEARCH_ENABLED':'1'}), \
             patch('manufacturer_research.search',return_value=['https://qcy.com/products/h3']) as search, \
             patch('manufacturer_research.fetch_html',return_value=('https://qcy.com/products/h3','QCY H3','Model number BH23H3A')):
            first=run([p],connect=self.connect)
            second=run([p],connect=self.connect)
            self.assertEqual(first['found'],1)
            self.assertEqual(second['cached'],1)
            search.assert_called_once()
            self.assertNotIn('test-only',str(search.call_args.args[3:]))
            self.assertEqual(first['providers'],{'exa':1})
            self.assertEqual(first['monthly_usage'],{'exa':1})
        with self.connect() as conn:
            row=cached(conn,[p])[p['id']]
        result=public_result(p,row)
        self.assertEqual(result['state'],'found')
        self.assertIn('bh23h3a',result['evidence'].lower())
        self.assertEqual(result['source_url'],'https://qcy.com/products/h3')
        self.assertIsNone(public_result(dict(p,draft=dict(p['draft'],value='another')),row))


    def test_search_usage_persistent_hard_cap_and_fallback(self):
        from manufacturer_search import reserve
        from manufacturer_research import run
        self.assertEqual(reserve(self.connect,'exa',2),1)
        self.assertEqual(reserve(self.connect,'exa',2),2)
        self.assertIsNone(reserve(self.connect,'exa',2))
        p=dict(id='b'*64,draft=dict(model='QCY H3',source_model='qcy h3',field='model_code',
                                  value='BH23H3A',selectors=['BH23H3A']))
        with patch.dict('os.environ',{'EXA_API_KEY':'test-exa','TAVILY_API_KEY':'test-tavily','BRAVE_SEARCH_API_KEY':'',
            'MANUFACTURER_SEARCH_PROVIDERS':'exa,tavily','MANUFACTURER_EXA_MONTHLY_LIMIT':'2',
            'MANUFACTURER_TAVILY_MONTHLY_LIMIT':'1','MANUFACTURER_RESEARCH_ENABLED':'1'}), \
             patch('manufacturer_research.search',return_value=['https://qcy.com/products/h3']) as search, \
             patch('manufacturer_research.fetch_html',return_value=('https://qcy.com/products/h3','QCY H3','Model number BH23H3A')):
            result=run([p],connect=self.connect)
            self.assertEqual(result['quota_exhausted'],['exa'])
            self.assertEqual(result['providers'],{'tavily':1})
            self.assertEqual(result['found'],1)
            self.assertEqual(search.call_args.args[1],'tavily')
            other=run([dict(p,id='c'*64)],connect=self.connect)
            self.assertEqual(other['state'],'quota_exhausted')
            self.assertEqual(other['queries'],0)
            search.assert_called_once()

    def test_search_provider_error_falls_back_without_caching_failure(self):
        from manufacturer_research import run,cached
        p=dict(id='d'*64,draft=dict(model='QCY H3',source_model='qcy h3',field='model_code',
                                  value='BH23H3A',selectors=['BH23H3A']))
        with patch.dict('os.environ',{'EXA_API_KEY':'a','TAVILY_API_KEY':'b','BRAVE_SEARCH_API_KEY':'',
             'MANUFACTURER_SEARCH_PROVIDERS':'exa,tavily','MANUFACTURER_EXA_MONTHLY_LIMIT':'10',
             'MANUFACTURER_TAVILY_MONTHLY_LIMIT':'10','MANUFACTURER_RESEARCH_ENABLED':'1'}), \
             patch('manufacturer_research.search',side_effect=[ValueError('bad'),[],[]]):
            result=run([p],connect=self.connect)
            self.assertEqual(result['provider_errors'],['exa'])
            self.assertEqual(result['providers'],{'exa':1,'tavily':2})
            self.assertEqual(result['deferred'],1)
        with self.connect() as conn:
            self.assertEqual(cached(conn,[p]),{})


    def test_publication_web_batch_persistence_and_cancellation(self):
        from onliner import publication_webapp as web,publication as pub,store
        from onliner.test_publication_webapp import item
        from psycopg.types.json import Jsonb
        with patch.object(store,'connect',self.connect),patch.object(store,'approval_ids',return_value={1,2}),patch.object(store,'launch_ids',return_value={1,2}):
            store.init()
            with self.connect() as conn:
                job=conn.execute("INSERT INTO onliner_jobs(state) VALUES ('completed') RETURNING id").fetchone()['id']
                rows=[]
                for x in (item(1,'123'),item(2,'124')):
                    row=conn.execute("""INSERT INTO onliner_candidates(fingerprint,last_job_id,category,model,color,review_kind,status,catalog_lookup,pricing)
                        VALUES (%s,%s,%s,%s,%s,'candidate','approved',%s,%s) RETURNING *""",
                        (str(x['id']),job,x['category'],x['model'],x['color'],Jsonb(x['catalog_lookup']),Jsonb(x['pricing']))).fetchone()
                    rows.append(row)
            plans={str(x['id']):{'mode':'new','old':None} for x in rows}
            token=web.remember(1,job,[x['id'] for x in rows],pub.batch_digest(rows,(0,0,0,0),plans),plans)
            result=web.confirm(1,token)
            batch=result['batch_id']
            self.assertEqual(result['count'],2)
            self.assertEqual(web.journal(1,batch)['states'],{'queued':2})
            self.assertEqual(web.cancel(2,batch)['cancelled'],0)
            with self.connect() as conn:
                conn.execute("UPDATE onliner_publication_attempts SET state='accepted' WHERE id=%s",(result['attempt_ids'][0],))
            self.assertEqual(web.cancel(1,batch)['cancelled'],1)
            self.assertEqual(web.journal(1,batch)['states'],{'accepted':1,'blocked':1})
            self.assertEqual(web.cancel(1,batch)['cancelled'],0)
            self.assertEqual(web.snapshot(1)['eligible'][0]['pid'],'124')
            # Changed job or candidate digest cannot enqueue a stale preview.
            token=web.remember(1,job,[x['id'] for x in rows],pub.batch_digest(rows,(0,0,0,0),plans),plans)
            with self.connect() as conn:
                conn.execute("UPDATE onliner_candidates SET pricing=pricing||%s WHERE id=%s",(Jsonb({'cost_byn':'1001.00'}),rows[1]['id']))
            with self.assertRaises(ValueError):web.confirm(1,token)
            self.assertEqual(sum(web.journal(1)['states'].values()),2)


    def test_publication_journal_search_entire_batch(self):
        from onliner import publication_webapp as web,store
        from psycopg.types.json import Jsonb
        batch,other=str(uuid.uuid4()),str(uuid.uuid4())
        with patch.object(store,'connect',self.connect),patch.object(store,'approval_ids',return_value={1}),patch.object(store,'launch_ids',return_value={1}):
            store.init()
            with self.connect() as conn:
                for i in range(55):
                    payload=Jsonb({'vendor':'Huawei' if i==0 else 'Apple','model':'FreeBuds 6i' if i==0 else 'iPhone 17'})
                    conn.execute("""INSERT INTO onliner_publication_attempts(product_id,candidate_id,job_id,actor_id,payload,state,batch_id)
                        VALUES (%s,%s,1,1,%s,'verified',%s)""",(str(1000+i),i+1,payload,batch))
                conn.execute("""INSERT INTO onliner_publication_attempts(product_id,candidate_id,job_id,actor_id,payload,state,batch_id)
                    VALUES ('9999',99,1,1,%s,'verified',%s)""",(Jsonb({'vendor':'Huawei','model':'FreeBuds 6i'}),other))
            result=web.journal(1,batch,search=' hUaWeI fReEbUdS ')
            self.assertEqual(result['match_count'],1)
            self.assertEqual(result['rows'][0]['product_id'],'1000')
            self.assertEqual(result['states'],{'verified':55})
            self.assertEqual(web.journal(1,search='FreeBuds')['match_count'],2)
            self.assertEqual(web.journal(1,batch,search='1000')['rows'][0]['product_id'],'1000')
            self.assertEqual(web.journal(1,batch,search='%')['match_count'],0)
            self.assertEqual(web.journal(1,batch,offset=50,search='iphone')['match_count'],54)
            self.assertEqual(len(web.journal(1,batch,offset=50,search='iphone')['rows']),4)

    def test_publication_web_mass_approval_current_ready_only(self):
        from onliner import publication_webapp as web,store
        from onliner.test_publication_webapp import item
        from psycopg.types.json import Jsonb
        with patch.object(store,'connect',self.connect),patch.object(store,'approval_ids',return_value={1}),patch.object(store,'launch_ids',return_value={1}):
            store.init()
            with self.connect() as conn:
                job=conn.execute("INSERT INTO onliner_jobs(state) VALUES ('completed') RETURNING id").fetchone()['id']
                for x,state,kind in ((item(1,'123'),'pending','candidate'),(item(2,'124'),'needs_review','uncertain')):
                    conn.execute("""INSERT INTO onliner_candidates(fingerprint,last_job_id,category,model,color,review_kind,status,catalog_lookup,pricing)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",(str(x['id']),job,x['category'],x['model'],x['color'],kind,state,Jsonb(x['catalog_lookup']),Jsonb(x['pricing'])))
            rows=web.snapshot(1)['pending_items']
            self.assertEqual(len(rows),2)
            self.assertIsNone(rows[1]['approval_digest'])
            entries=[dict(id=rows[0]['id'],digest=rows[0]['approval_digest'])]
            with self.assertRaises(ValueError):web.approve_selected(1,job+1,entries)
            with self.assertRaises(ValueError):web.approve_selected(1,job,entries+[dict(id=rows[1]['id'],digest='0'*64)])
            self.assertEqual(web.snapshot(1)['pending'],2)
            self.assertEqual(web.approve_selected(1,job,entries)['count'],1)
            self.assertEqual(len(web.snapshot(1)['eligible']),1)
            self.assertEqual(web.journal(1)['states'],{})
            with self.connect() as conn:
                self.assertEqual(conn.execute("SELECT count(*) AS n FROM onliner_decisions WHERE actor_id=1").fetchone()['n'],1)


    def test_autopilot_atomic_queue_reprice_disable_and_report(self):
        from onliner import autopilot as auto,publication as pub,store
        from onliner.test_autopilot import candidate
        from psycopg.types.json import Jsonb
        with patch.object(store,'connect',self.connect),patch.object(store,'approval_ids',return_value={1}), \
             patch.object(store,'launch_ids',return_value={1}),patch.object(pub,'publication_mode',return_value='iphone'):
            store.init()
            self.assertFalse(auto.get_settings()['enabled'])
            with self.assertRaises(PermissionError):
                auto.set_enabled(2,True,0)
            config,_=auto.set_enabled(1,True,0)
            with self.assertRaises(ValueError):
                auto.set_enabled(1,False,0)
            new=candidate(1,'123')
            update=candidate(2,'124','update')
            same=candidate(3,'125','update')
            jump=candidate(4,'126','update')
            locked=candidate(6,'128')
            ambiguous=candidate(5,'127')
            ambiguous['review_kind']='uncertain'
            with self.connect() as conn:
                job=conn.execute("INSERT INTO onliner_jobs(state) VALUES ('completed') RETURNING id").fetchone()['id']
                for x in (new,update,same,jump,ambiguous,locked):
                    conn.execute("""INSERT INTO onliner_candidates(fingerprint,last_job_id,category,model,color,review_kind,status,catalog_lookup,pricing)
                        VALUES (%s,%s,%s,%s,%s,%s,'pending',%s,%s)""",
                        (str(x['id']),job,x['category'],x['model'],x['color'],x['review_kind'],
                         Jsonb(x['catalog_lookup']),Jsonb(x['pricing'])))
            with self.connect() as conn:
                conn.execute("INSERT INTO onliner_publication_locks(product_id,actor_id) VALUES('128',1)")
            old=[dict(pub.build_payload(dict(update,status='approved')),price='2100.00'),
                 pub.build_payload(dict(same,status='approved')),
                 dict(pub.build_payload(dict(jump,status='approved')),price='3000.00')]
            with patch.object(pub,'authorize'),patch.object(pub,'read_positions',side_effect=[old,old]), \
                 patch.object(auto.requests.Session,'patch') as patch_request:
                result=auto.run(job,config)
                patch_request.assert_not_called()
            self.assertEqual((result['new'],result['update'],result['same'],result['skipped']),(1,1,1,3))
            with self.connect() as conn:
                rows=conn.execute("SELECT * FROM onliner_publication_attempts ORDER BY id").fetchall()
                self.assertEqual([x['product_id'] for x in rows],['123','124'])
                self.assertEqual([x['state'] for x in rows],['queued','queued'])
                self.assertEqual([x['autopilot_revision'] for x in rows],[config['revision']]*2)
                self.assertEqual(rows[1]['previous_offer']['price'],'2100.00')
                self.assertEqual(conn.execute("SELECT count(*) AS n FROM onliner_decisions").fetchone()['n'],2)
                conn.execute("""INSERT INTO onliner_publication_attempts(product_id,candidate_id,job_id,actor_id,payload)
                    VALUES('999',999,%s,1,'{}')""",(job,))
            self.assertIsNone(auto.report_one())
            disabled,cancelled=auto.set_enabled(1,False,config['revision'])
            self.assertFalse(disabled['enabled']);self.assertEqual(cancelled,2)
            with self.connect() as conn:
                states=conn.execute("SELECT product_id,state FROM onliner_publication_attempts ORDER BY id").fetchall()
                self.assertEqual([x['state'] for x in states],['blocked','blocked','queued'])
                with self.assertRaises(ValueError):
                    auto.check_consent(conn,rows[0])
            self.assertEqual(auto.report_one()[2],{'blocked':2})
            self.assertIsNone(auto.report_one())
            with self.assertRaises(ValueError):
                auto.run(job,config)


    def test_web_lock_manual_price_progress_and_new_sync(self):
        from onliner import publication_webapp as web,publication as pub,store
        from onliner.test_publication_webapp import item
        from psycopg.types.json import Jsonb
        with patch.object(store,'connect',self.connect),patch.object(store,'approval_ids',return_value={1}),patch.object(store,'launch_ids',return_value={1}):
            store.init()
            def insert(job,x):
                with self.connect() as conn:
                    return conn.execute("""INSERT INTO onliner_candidates(fingerprint,last_job_id,category,model,color,review_kind,status,catalog_lookup,pricing)
                        VALUES (%s,%s,%s,%s,%s,'candidate','approved',%s,%s) RETURNING *""",
                        (str(x['id']),job,x['category'],x['model'],x['color'],Jsonb(x['catalog_lookup']),Jsonb(x['pricing']))).fetchone()
            with self.connect() as conn:
                job=conn.execute("INSERT INTO onliner_jobs(state) VALUES ('completed') RETURNING id").fetchone()['id']
            row=insert(job,item(1,'123'));cid=row['id']
            plans={str(cid):{'mode':'new','old':None}}
            old_digest=pub.batch_digest([row],(0,0,0,0),plans)
            with self.assertRaises(ValueError):web.set_price(1,job,cid,'500',None)
            self.assertEqual(web.set_price(1,job,cid,'2013.47',None)['price'],'2013.47')
            with self.assertRaises(ValueError):web.set_price(1,job,cid,'2020',None)
            with self.assertRaises(ValueError):pub.enqueue_many([cid],1,old_digest,plans)
            row=store.get_candidate(cid);self.assertEqual(str(row['manager_price_byn']),'2013.47')
            digest=pub.batch_digest([row],(0,0,0,0),plans)
            self.assertTrue(web.set_lock(1,job,cid,True)['locked'])
            self.assertTrue(web.snapshot(1)['excluded'][0]['locked'])
            with self.assertRaises(ValueError):pub.enqueue_many([cid],1,digest,plans)
            self.assertFalse(web.set_lock(1,job,cid,False)['locked'])
            batch=str(uuid.uuid4())
            result=pub.enqueue_many([cid],1,digest,plans,batch_id=batch)
            self.assertEqual(web.progress(1)['states'],{'queued':1})
            self.assertEqual(web.progress(1)['active']['state'],'queued')
            with self.assertRaises(ValueError):web.set_price(1,job,cid,'2020','2013.47')
            self.assertEqual(web.set_lock(1,job,cid,True)['cancelled'],1)
            self.assertEqual(web.journal(1,batch)['states'],{'blocked':1})
            self.assertIsNone(web.progress(1)['active'])
            with self.connect() as conn:
                new_job=conn.execute("INSERT INTO onliner_jobs(state) VALUES ('completed') RETURNING id").fetchone()['id']
                conn.execute('DELETE FROM onliner_candidates')
            again=insert(new_job,item(2,'123'))
            self.assertTrue(web.snapshot(1)['excluded'][0]['locked'])
            with self.assertRaises(ValueError):web.set_lock(1,job,cid,False)
            self.assertFalse(web.set_lock(1,new_job,again['id'],False)['locked'])
            self.assertEqual(web.set_price(1,new_job,again['id'],'2021.99',None)['price'],'2021.99')
            self.assertEqual(web.set_price(1,new_job,again['id'],None,'2021.99')['price'],'2000.00')


    def test_scheduled_preparation_claims_once_without_publication(self):
        from datetime import datetime,timezone
        from onliner import store,publication as pub,autopilot as auto
        with patch.object(store,'connect',self.connect),patch.object(store,'approval_ids',return_value={1}),patch.object(store,'launch_ids',return_value={1}):
            store.init()
            config,_=auto.set_enabled(1,True,0)
            pub.disable_automatic()
            self.assertFalse(auto.get_settings()['enabled'])
            t=datetime(2030,1,1,8,0,tzinfo=timezone.utc) # Minsk 11:00
            jid=store.enqueue_scheduled(t)
            self.assertIsNotNone(jid)
            self.assertIsNone(store.enqueue_scheduled(t))
            self.assertIsNone(store.enqueue_scheduled(datetime(2030,1,1,14,0,tzinfo=timezone.utc)))
            with self.connect() as conn:
                conn.execute("UPDATE onliner_jobs SET state='completed' WHERE id=%s",(jid,))
                self.assertEqual(conn.execute("SELECT count(*) AS n FROM onliner_publication_attempts").fetchone()['n'],0)
            self.assertIsNone(store.enqueue_scheduled(t))
            self.assertIsNotNone(store.enqueue_scheduled(datetime(2030,1,1,14,0,tzinfo=timezone.utc)))

    def test_claim_publication_batch_limits_and_cancel_before_patch(self):
        from onliner import store,publication as pub,publication_webapp as web
        from psycopg.types.json import Jsonb
        batch=str(uuid.uuid4());other=str(uuid.uuid4())
        with patch.object(store,'connect',self.connect),patch.object(store,'approval_ids',return_value={1}), \
             patch.object(store,'launch_ids',return_value={1}),patch.object(pub,'publication_mode',return_value='iphone'), \
             patch.dict(os.environ,{'ONLINER_PATCH_BATCH_SIZE':'20'}):
            store.init()
            with self.connect() as conn:
                job=conn.execute("INSERT INTO onliner_jobs(state) VALUES ('completed') RETURNING id").fetchone()['id']
                for i in range(1,24):
                    conn.execute("""INSERT INTO onliner_publication_attempts(product_id,candidate_id,job_id,actor_id,payload,batch_id)
                        VALUES (%s,%s,%s,1,%s,%s)""",(str(i),i,job,Jsonb({'productId':i}),batch if i<=21 else other))
            rows=pub.claim_batch()
            self.assertEqual(len(rows),20)
            self.assertTrue(all(str(row['batch_id'])==batch for row in rows))
            self.assertEqual(pub.claim_batch(),[])
            self.assertEqual(web.journal(1,batch)['states'],{'checking':20,'queued':1})
            self.assertEqual(web.cancel(1,batch)['cancelled'],21)
            self.assertEqual(web.journal(1,batch)['states'],{'blocked':21})
            self.assertEqual(len(pub.claim_batch()),2)

    def test_scoped_profile_template_requires_confirmation(self):
        from onliner import store,publication_webapp as web
        from onliner.test_publication_webapp import item
        from psycopg.types.json import Jsonb
        profile={'producer':'Test producer','importer':'Test importer','serviceCenters':'Test service','warranty':24}
        with patch.object(store,'connect',self.connect),patch.object(store,'approval_ids',return_value={1}),patch.object(store,'launch_ids',return_value={1}):
            store.init()
            with self.connect() as conn:
                job=conn.execute("INSERT INTO onliner_jobs(state) VALUES ('completed') RETURNING id").fetchone()['id']
                ids=[]
                for i,supplier in enumerate((1,1,1,2),1):
                    x=item(i,str(120+i))
                    x['catalog_lookup'].update(manufacturer_id='12',manufacturer_name='Samsung',title='Galaxy A'+str(i),publication_intent='new')
                    x['pricing'].update(supplier_id=supplier)
                    ids.append(conn.execute("""INSERT INTO onliner_candidates(fingerprint,last_job_id,category,model,color,review_kind,status,catalog_lookup,pricing)
                        VALUES (%s,%s,%s,%s,%s,'candidate','pending',%s,%s) RETURNING id""",
                        (str(i),job,x['category'],'Samsung Galaxy A'+str(i),x['color'],Jsonb(x['catalog_lookup']),Jsonb(x['pricing']))).fetchone()['id'])
            with self.assertRaises(ValueError):web.set_profile(1,job,ids[0],profile,[ids[0],ids[3]])
            self.assertEqual(web.set_profile(1,job,ids[0],profile,ids[:2])['count'],2)
            v={x['id']:x for x in web.snapshot(1)['pending_items']}
            self.assertEqual(v[ids[0]]['profile'],profile)
            self.assertEqual(v[ids[1]]['profile'],profile)
            self.assertIsNone(v[ids[2]]['profile'])
            self.assertEqual(v[ids[2]]['suggested_profile'],profile)
            self.assertIsNone(v[ids[3]]['suggested_profile'])
            self.assertEqual(web.journal(1)['states'],{})

    def test_csv_snapshot_upsert_and_atomic_rollback(self):
        import hashlib
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from large_csv_importer import import_large_csv
        with self.connect() as conn:
            conn.execute('DROP TABLE offers')
            conn.execute("ALTER TABLE suppliers ADD COLUMN currency text DEFAULT 'BYN', ADD COLUMN tax_status text DEFAULT 'with_vat', ADD COLUMN last_price_import_at timestamptz")
            conn.execute("INSERT INTO suppliers(id,name,delivery_workdays,validity_hours) VALUES (2,'second',1,168)")
            conn.execute("""CREATE TABLE offers(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,supplier_id bigint,signature text,
                original_name text,brand text,model text,storage_gb integer,color text,region text,sim text,condition_tags jsonb,warnings jsonb,
                ram_gb integer,price numeric,currency text,tax_status text,wholesale_price numeric,price_with_vat numeric,
                updated_at timestamptz DEFAULT now(),stock_quantity numeric,UNIQUE(supplier_id,signature))""")
            name='Apple iPhone 16 128GB Pink'
            original=conn.execute("INSERT INTO offers(supplier_id,signature,original_name,price,stock_quantity) VALUES (1,%s,%s,100,7) RETURNING id",
                                  (hashlib.sha256(name.encode()).hexdigest(),name)).fetchone()['id']
            conn.execute("INSERT INTO offers(supplier_id,signature,original_name,price) VALUES (1,'old','old',10),(2,'other','other',10)")
        changes=[]
        with TemporaryDirectory() as temp,patch('database._connect',self.connect),patch('database.analyze_offers'):
            path=Path(temp)/'price.csv'
            path.write_text('Модель;Розничная цена\n'+name+';200\n'+name+';180\nSamsung Galaxy A55;120\n',encoding='utf-8')
            result=import_large_csv(path,1,'with_vat',progress=changes.append)
            self.assertEqual(result,{'total':3,'saved':2,'skipped':0,'duplicates':1})
            self.assertEqual(changes[-1]['stage'],'done')
            with self.connect() as conn:
                rows=conn.execute("SELECT id,original_name,price,stock_quantity FROM offers WHERE supplier_id=1 ORDER BY original_name").fetchall()
                self.assertEqual(len(rows),2)
                self.assertEqual((rows[0]['id'],rows[0]['price']),(original,180))
                self.assertIsNone(rows[0]['stock_quantity'])
                self.assertIsNotNone(conn.execute('SELECT last_price_import_at FROM suppliers WHERE id=1').fetchone()['last_price_import_at'])
                self.assertEqual(conn.execute('SELECT count(*) AS n FROM offers WHERE supplier_id=2').fetchone()['n'],1)
            path.write_text('Модель;Розничная цена\nBad;invalid\n',encoding='utf-8')
            with self.assertRaises(ValueError):import_large_csv(path,1,'with_vat')
            with self.connect() as conn:
                self.assertEqual(conn.execute('SELECT id,original_name,price FROM offers WHERE supplier_id=1 ORDER BY original_name').fetchall(),rows)
