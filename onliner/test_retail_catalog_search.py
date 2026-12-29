import os
import unittest
from unittest.mock import patch, MagicMock

from . import catalog_lookup as cat
from . import retail_catalog_search as independent
from . import retail_opportunities as ro
from . import retail_opportunities_webapp as web
from .test_retail_opportunities import card, offer


class Directory:
    def __init__(self):
        self.calls=[]
    def resolve(self, category, model, color):
        self.calls.append((category, model, color))
        result=cat.resolve_products(category,model,color,"Huawei",{
            "123":"FreeBuds 6i (белый)","456":"FreeBuds 6i (черный)","789":"FreeBuds 6 (белый)"})
        return dict(result, section_id="131", manufacturer_name="Huawei")


class IndependentRetailTests(unittest.TestCase):
    def test_importers_advisories_not_fatal(self):
        for net,warnings in ro.ADVISORY_WARNINGS.items():
            row=offer(shop=net)
            row["warnings"]=list(warnings)
            self.assertIsNone(ro.ineligible_reason(row))
            groups,_=ro.discover([card()],[row],{})
            self.assertIn("123",groups)
            row["warnings"].append("Цена указана «от»")
            self.assertEqual(ro.ineligible_reason(row),"unsafe_warning")
            groups,stats=ro.discover([card()],[row],{})
            self.assertEqual(groups,{})
            self.assertEqual(stats["unsafe_warning"],1)

    def test_fresh_independent_exact_identity(self):
        result=Directory()
        rows=[offer(),offer(2,name="Наушники HUAWEI FreeBuds 6i (White)",shop="shop.mts.by"),
              offer(3,name="Наушники Huawei FreeBuds 6i черный"),
              offer(4,name="Наушники Huawei FreeBuds 6i"),dict(offer(5),is_fresh=False)]
        groups,stats=independent.resolve_batch(rows,{},catalog=result)
        self.assertEqual(set(groups),{"123","456"})
        self.assertEqual({o["id"] for _,o in groups["123"]},{1,2})
        self.assertEqual(stats["identity_unparsed"],1)
        self.assertEqual(stats["condition_or_price"],1)
        self.assertEqual(stats["matched_products"],2)

    def test_no_guessing_category_or_color(self):
        self.assertIsNone(independent.identity_fields(offer(name="Huawei FreeBuds 6i белый")))
        self.assertIsNone(independent.identity_fields(dict(offer(),web_category="smartphones")))
        self.assertIsNone(independent.identity_fields(offer(name="Наушники Huawei FreeBuds 6i")))

    def test_explicit_category_and_known_old_mts_path(self):
        self.assertEqual(independent.identity_fields(dict(offer(name="Huawei FreeBuds 6i белый"),web_category="headphones"))[0],"Наушники")
        self.assertEqual(independent.identity_fields(dict(offer(shop="shop.mts.by",name="Huawei FreeBuds 6i белый"),source_url="https://shop.mts.by/gadgets/headphones/test/"))[0],"Наушники")

    def test_retail_extended_color_and_phone_category(self):
        for name,color in (("Смартфон Samsung Galaxy A56 8/256GB серый","серый"),
                           ("Смартфон Samsung Galaxy A56 (серый) 8/256GB","серый")):
            fields=independent.identity_fields(dict(offer(name=name),web_category="smartphones",external=True))
            self.assertEqual(fields,("Мобильные телефоны","Samsung Galaxy A56 8GB/256GB",color))
        for name in ("Наушники Huawei FreeBuds 6i белый черный","Наушники Huawei FreeBuds 6i"):
            self.assertIsNone(independent.identity_fields(dict(offer(name=name),external=True)))
        self.assertEqual(independent.identity_fields(dict(offer(name="Ноутбук Lenovo IdeaPad 5 серый"),external=True,web_category="laptops")),
                         ("Ноутбуки","Lenovo IdeaPad 5","серый"))

    def test_full_snapshot_beyond_40_and_progress(self):
        directory=Directory()
        progress=[]
        rows=[offer(i) for i in range(125)]
        groups,stats=independent.resolve_batch(rows,{},limit=20000,catalog=directory,progress=lambda s,m:progress.append((s,m)))
        self.assertEqual(stats["catalog_attempted"],125)
        self.assertEqual(len(groups["123"]),125)
        self.assertEqual(progress[-1][0]["catalog_attempted"],125)
        self.assertEqual(stats["rejected_examples"],[])

    def test_second_check_rejects_mismatched_title(self):
        fake=MagicMock()
        fake.resolve.return_value=dict(status="exact",section_id="131",product_id="123",manufacturer_name="Huawei",title="FreeBuds 6 (белый)")
        groups,stats=independent.resolve_batch([offer()],{},catalog=fake)
        self.assertEqual(groups,{})
        self.assertEqual(stats["variant_rejected"],1)

    def test_batch_offset_and_unconfigured_days(self):
        catalog=Directory()
        rows=[dict(offer(1),delivery_workdays=None),offer(2),offer(3,name="Наушники Huawei FreeBuds 6i черный")]
        groups,stats=independent.resolve_batch(rows,{},offset=1,limit=1,catalog=catalog)
        self.assertEqual(set(groups),{"456"})
        self.assertEqual(stats["delivery_unconfigured"],1)
        self.assertEqual(stats["eligible_offers"],2)
        self.assertEqual(stats["catalog_attempted"],1)

    def test_catalog_access_denial_stops_and_does_not_check_market(self):
        directory=MagicMock()
        directory.resolve.side_effect=[Directory().resolve("Наушники","Huawei FreeBuds 6i","белый"),PermissionError("429")]
        groups,stats=independent.resolve_batch([offer(),offer(2),offer(3)],{},catalog=directory)
        self.assertEqual(groups,{})
        self.assertEqual(directory.resolve.call_count,2)
        self.assertEqual(stats["catalog_access_blocked"],1)

    def test_no_fresh_data_never_calls_catalog(self):
        directory=MagicMock()
        groups,stats=independent.resolve_batch([],{},catalog=directory)
        self.assertEqual(groups,{})
        self.assertEqual(stats["retail_rows"],0)
        directory.resolve.assert_not_called()

    def test_source_status_reads_only_and_reports_outage(self):
        from datetime import datetime,timezone
        when=datetime(2026,12,7,tzinfo=timezone.utc)
        conn=MagicMock()
        def execute(query,params=None):
            self.assertTrue(query.strip().startswith("SELECT"))
            cursor=MagicMock()
            if "FROM suppliers" in query:
                cursor.fetchall.return_value=[dict(network="shop.mts.by",stored=1170,fresh=0,latest_offer=when,last_price_import_at=when,validity_hours=48,delivery_workdays=None)]
            elif "to_regclass" in query:
                cursor.fetchone.return_value={"name":params[0]}
            else:
                cursor.fetchone.return_value=dict(status="failed",started_at=when,finished_at=when,detail="exit_code=4")
            return cursor
        conn.execute.side_effect=execute
        sources=independent.source_status(conn)
        self.assertEqual(sources[0]["status"],"missing")
        self.assertEqual(sources[1]["status"],"stale")
        self.assertEqual(sources[1]["stored"],1170)
        self.assertEqual(sources[1]["last_run"]["reason"],"network")
        self.assertEqual(sources[1]["latest_offer"],when.isoformat())

    def test_independent_snapshot_needs_no_review_and_reads_only(self):
        conn=MagicMock()
        conn.__enter__.return_value=conn
        def execute(query,params=None):
            self.assertIn(query.split()[0],("SELECT","SET"))
            self.assertNotIn("onliner_jobs",query)
            self.assertNotIn("onliner_candidates",query)
            cursor=MagicMock()
            cursor.fetchall.return_value=[]
            cursor.fetchone.return_value=None
            return cursor
        conn.execute.side_effect=execute
        meta,rows,_=independent.snapshot(lambda:conn)
        self.assertEqual(rows,[])
        self.assertIsNone(meta["id"])
        self.assertIsNone(meta["exchange_rate"])
        self.assertEqual(len(meta["sources"]),2)
        self.assertEqual(conn.execute.call_args_list[0].args[0],"SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")

    @patch("onliner.retail_catalog_search.snapshot")
    @patch("onliner.retail_opportunities_webapp.ro.scan")
    def test_webapp_empty_sources_are_completed_not_failed(self,scan,snapshot):
        snapshot.return_value=(dict(id=None,sources=[dict(network="shop.a1.by",fresh=0)],exchange_rate=None,rate_date=None),[],{})
        with web._lock:
            web._state.clear()
            web._state.update(state="running",owner=1)
        web._run(1,[123],"",dict(mode="catalog",halva="3.5",offset=0))
        scan.assert_not_called()
        self.assertEqual(web._state["state"],"completed")
        self.assertEqual(web._state["summary"]["matched_products"],0)
        self.assertEqual(web._state["summary"]["sources"][0]["fresh"],0)
        self.assertEqual(web._state["summary"]["mode"],"catalog")
        self.assertTrue(web._state["summary"]["rate_missing"])


if __name__=="__main__":
    unittest.main()
