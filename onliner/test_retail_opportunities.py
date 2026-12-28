import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from . import retail_opportunities as ro

def row(i, shop, price, promo=None, name=None):
    value={"id":i,"shop":{"id":shop},"productId":"123","price":{"currency":"BYN","amount":price}}
    if name:
        value["shop"]["title"]=name
    if promo:
        value["price_promo"]={"currency":"BYN","amount":promo}
    return value

def market(*rows):
    return {"positions":{"primary":list(rows),"extra":[],"original_positions_count":len(rows)}}

def card(i=1,pid="123",color="белый"):
    return {"id":i,"model":"Huawei FreeBuds 6i","color":color,"category":"Наушники",
            "catalog_lookup":{"status":"exact","product_id":pid,"section_id":"131",
                              "title":f"Huawei FreeBuds 6i ({color})","manufacturer_name":"Huawei"}}

def offer(i=1,price=109,shop="shop.a1.by",name="Наушники Huawei FreeBuds 6i белый"):
    return {"id":i,"supplier_id":i,"original_name":name,"price":price,"currency":"BYN",
            "tax_status":"with_vat","condition_tags":[],"warnings":[],
            "delivery_workdays":0,"supplier_name":shop,
            "source_url":f"https://{shop}/catalog/p/test","is_fresh":True}

class Session:
    def __init__(self): self.headers={}
    def __enter__(self): return self
    def __exit__(self,*args): pass

class RetailOpportunityTests(unittest.TestCase):
    def test_quote_includes_fees_markup_and_margin(self):
        q=ro.quote(109,280,7.23,0,halva=6,min_markup_percent=20)
        self.assertEqual(q["sale"],"279.00")
        self.assertEqual(q["commission"],"20.18")
        self.assertEqual(q["acquiring"],"11.16")
        self.assertEqual(q["halva"],"16.74")
        self.assertEqual(q["profit_before_tax"],"121.92")
        self.assertTrue(q["profitable"])
        self.assertFalse(ro.quote(109,140,7.23,0,halva=6,min_markup_percent=20)["profitable"])
        self.assertFalse(ro.quote(109,160,7.23,0,halva=6,min_margin_percent=20)["profitable"])

    def test_reuses_bot_markup_no_added_vat(self):
        from . import pricing
        retail=offer(price=109)
        for tax in ("with_vat","unknown","without_vat"):
            q=ro.quote_retail(dict(retail,tax_status=tax),280,131,3,halva=6)
            self.assertEqual(q["purchase_vat_added"],"0.00")
            self.assertEqual(q["target_markup_percent"],"20.00")
            self.assertEqual(q["target_profit"],"21.80")
            self.assertEqual(q["bot_recommended_byn"],"140.00")
            self.assertEqual(q["profit_before_tax"],"121.92")
        for cost,expected in [(600,"20.00"),(601,"13.00"),(1200,"13.00"),(1201,"10.00"),(2400,"8.00")]:
            q=ro.quote_retail(offer(price=cost),cost*2,131,3)
            self.assertEqual(q["target_markup_percent"],expected)
        with self.assertRaises(ValueError):
            ro.quote_retail(dict(retail,supplier_name="Unverified store"),280,131,3)

    def test_commission_cap_delivery_and_rounding(self):
        q=ro.quote(100,1000,10,20,acquiring=4,halva=3,delivery=5)
        self.assertEqual(q["commission"],"20.00")
        self.assertEqual(q["delivery"],"5.00")
        self.assertEqual(q["profit_before_tax"],"804.07")
        self.assertEqual(ro.quote(1,1,1,0),None)
        for x in ("NaN","Infinity",-1):
            with self.assertRaises(ValueError):ro.quote(109,280,7,0,halva=x)
        with self.assertRaises(ValueError):ro.quote(109,280,90,0,halva=6,acquiring=4)

    def test_market_own_excluded_all_sellers_and_promo(self):
        q=ro.market_prices(market(row(1,777,140),row(2,22,280),row(3,33,300,269)),123,[777])
        self.assertEqual(q["market_regular"],"280.00")
        self.assertEqual(q["market_promo"],"269.00")
        self.assertEqual(q["market"],"269.00")
        self.assertEqual(q["seller_count"],2)
        self.assertEqual(ro.market_prices(market(row(1,777,140)),123,[777])["status"],"no_competitors")

    def test_explicit_name_requires_all_shop_labels(self):
        q=ro.market_prices(market(row(1,777,140,name="Mobistore"),row(2,22,280,name="Other")),123,[],own_name="Mobistore")
        self.assertEqual(q["market"],"280.00")
        self.assertEqual(ro.market_prices(market(row(1,777,140),row(2,22,280,name="Other")),123,[],own_name="Mobistore")["status"],"own_identity_unverified")

    def test_market_partial_duplicate_and_wrong_id(self):
        partial=market(row(1,22,280))
        partial["positions"]["original_positions_count"]=10
        self.assertEqual(ro.market_prices(partial,123,[777])["status"],"incomplete_market")
        self.assertEqual(ro.market_prices(market(row(1,22,280),row(1,22,280)),123,[777])["status"],"incomplete_market")
        wrong=row(1,22,280);wrong["productId"]="456"
        with self.assertRaises(ValueError):ro.market_prices(market(wrong),123,[777])
        with self.assertRaises(ValueError):ro.market_prices(market(row(1,22,280)),123,[])
        bad=row(1,22,280);bad["price"]["currency"]="USD"
        with self.assertRaises(ValueError):ro.market_prices(market(bad),123,[777])

    def test_discovery_checks_actual_existing_matching_engine(self):
        good=offer()
        wrong_color=offer(2,name="Наушники Huawei FreeBuds 6i черный")
        wrong_model=offer(3,name="Наушники Huawei FreeBuds 6 белый")
        used=offer(4,name="Наушники Huawei FreeBuds 6i белый AS IS")
        stale=dict(offer(5),is_fresh=False)
        no_url=dict(offer(6),source_url=None)
        second_store=offer(7,price=120,shop="shop.mts.by")
        groups,stats=ro.discover([card()],[good,wrong_color,wrong_model,used,stale,no_url,second_store],{})
        self.assertEqual({o["id"] for _,o in groups["123"]},{1,7})
        self.assertEqual(stats["matched_products"],1)
        self.assertEqual(stats["matched_offers"],2)
        # Exact identity collision does not silently select one product ID.
        groups,stats=ro.discover([card(),card(2,"456")],[good],{})
        self.assertEqual(groups,{})
        self.assertEqual(stats["ambiguous_offer"],1)

    @patch("onliner.retail_opportunities.time.sleep")
    def test_scan_stock_gate_and_fallback(self,_):
        def fake_market(*args):
            return {"status":"verified_market","market":"280"}
        def stock(o):
            return {"ok":o["id"]==2,"reason":"not online"} if o["id"]==1 else {"ok":True,"checked_at":"2026-12-28"}
        groups={"123":[(card(),offer()),(card(),offer(2,120,"shop.mts.by"))]}
        result=ro.scan(groups,[777],session_factory=Session,market=fake_market,stock_check=stock,
                       exchange_rate=3,halva=6)
        self.assertEqual(result[0]["status"],"opportunity")
        self.assertEqual(result[0]["purchase"],"120.00")
        self.assertEqual(result[0]["supplier"],"shop.mts.by")
        result=ro.scan(groups,[777],session_factory=Session,market=fake_market,
                       stock_check=lambda o:{"ok":False,"reason":"sold out"},exchange_rate=3)
        self.assertEqual(result[0]["status"],"stock_unverified")
        self.assertNotEqual(result[0]["status"],"opportunity")

    def test_rate_limit_stops_other_products(self):
        calls=[]
        def block(*args):
            calls.append(1)
            raise PermissionError("429")
        rows=ro.scan({"123":[(card(),offer())],"456":[(card(2,"456"),offer(2))]},[777],
                     session_factory=Session,market=block,stock_check=lambda o:self.fail("no stock queries"),
                     exchange_rate=3)
        self.assertEqual(len(calls),1)
        self.assertEqual({r["status"] for r in rows},{"market_access_blocked","not_checked"})

    @patch("onliner.retail_opportunities.time.sleep")
    def test_offset_only_checks_requested_slice(self,_):
        calls=[]
        def lookup(session,l,own,deadline):
            calls.append(l["product_id"])
            return {"status":"no_competitors"}
        groups={str(i):[(card(i,str(i)),offer(i))] for i in (123,456,789)}
        result=ro.scan(groups,[777],offset=1,limit=1,session_factory=Session,market=lookup,
                       stock_check=lambda o:self.fail("no stock queries"),exchange_rate=3)
        self.assertEqual(calls,["456"])
        self.assertEqual(sum(r["status"]=="not_checked" for r in result),2)

    def test_snapshot_read_only_no_schema_writes(self):
        from unittest.mock import MagicMock
        conn=MagicMock()
        conn.__enter__.return_value=conn
        results={"SELECT id,state,finished_at":{"id":1,"state":"completed","finished_at":None}}
        def execute(query,params=None):
            cursor=MagicMock()
            tokens=query.lstrip().split()
            self.assertIn(tokens[0],("SET","SELECT"))
            if query.startswith("SELECT id,state,finished_at"):
                cursor.fetchone.return_value=results["SELECT id,state,finished_at"]
            elif query.startswith("SELECT rate_date,usd_sale_byn"):
                cursor.fetchone.return_value={"rate_date":"2026-12-28","usd_sale_byn":"3.1"}
            else:
                cursor.fetchall.return_value=[]
            return cursor
        conn.execute.side_effect=execute
        job,cards,offers,learned=ro.snapshot(lambda:conn)
        self.assertEqual(job["id"],1)
        self.assertEqual(job["exchange_rate"],"3.1")
        self.assertEqual(cards,[])
        self.assertEqual(offers,[])
        self.assertEqual(conn.execute.call_args_list[0].args[0],"SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")

    def test_csv_no_overwrite_and_formula_safety(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"report.csv"
            ro.export_csv(path,[{"product_id":"123","model":"=HYPERLINK(1)","profit_before_tax":"-1.23"}])
            with path.open(encoding="utf-8-sig",newline="") as f:
                r=next(csv.DictReader(f,delimiter=";"))
            self.assertEqual(r["model"],"'=HYPERLINK(1)")
            self.assertEqual(r["profit_before_tax"],"-1.23")
            with self.assertRaises(FileExistsError):ro.export_csv(path,[])

if __name__=="__main__":
    unittest.main()
