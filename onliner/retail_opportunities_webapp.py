"""Opt-in administrative, read-only pilot dashboard.

Starts a manually requested full-snapshot bounded diagnostic. No writes to PostgreSQL,
no publication or queue changes. Results live in memory until restart.
"""
from collections import Counter
import logging
import os
import threading
import time
from datetime import datetime, timezone

from . import retail_opportunities as ro

log=logging.getLogger(__name__)
_lock=threading.Lock()
_state={"state":"idle"}
_last_started=0.0
TTL=1800
CATALOG_BUDGET=900
MARKET_BUDGET=1800
MAX_ROWS=20000
COOLDOWN=30


def enabled():
    return os.getenv("RETAIL_OPPORTUNITIES_ENABLED","")=="1"


def _now():
    return datetime.now(timezone.utc).isoformat()


def _settings(data):
    def value(key,default,maximum,positive=False):
        result=ro.number(data.get(key,default),positive=positive)
        if result>maximum:
            raise ValueError(f"{key}: превышен допустимый предел")
        return str(result)
    if "halva" not in data:
        raise ValueError("Укажи комиссию Халвы явно.")
    options=dict(halva=value("halva",0,30),delivery=value("delivery",0,1000),
                 undercut=value("undercut",1,1000,True))
    # Do not let a second markup or acquiring setting override the bot.
    if any(k in data for k in ("acquiring","min_profit","min_markup_percent","min_margin_percent")):
        raise ValueError("Комиссии и наценка берутся из действующей формулы бота.")
    from .pricing import TARIFFS,ACQUIRING
    ro.quote(100,1000,max(ro.number(v[0]) for v in TARIFFS.values()),0,acquiring=ACQUIRING*100,**options)
    return options


def _run(actor,own_ids,own_name,options):
    global _last_started
    try:
        params=dict(options)
        mode=params.pop("mode","review")
        offset=params.pop("offset",0)
        source=params.pop("source","all")
        def catalog_progress(stats,matched):
            with _lock:
                _state.update(progress=dict(stage="catalog",done=stats.get("catalog_attempted",0),total=stats.get("batch_offers",0)),matched_products=matched)
        def market_progress(done,total):
            with _lock:
                _state.update(progress=dict(stage="market",done=done,total=total))
        if mode=="catalog":
            from . import retail_catalog_search as independent
            job,offers,learned=independent.snapshot()
            with _lock:
                _state.update(stage="catalog",sources=job["sources"])
            if source!="all":offers=[o for o in offers if o["supplier_name"].strip().casefold()==source]
            groups,stats=independent.resolve_batch(offers,learned,offset=offset,limit=MAX_ROWS,max_seconds=CATALOG_BUDGET,progress=catalog_progress)
            exact_cards=None
            scan_offset=0
        else:
            job,cards,offers,learned=ro.snapshot()
            groups,stats=ro.discover(cards,offers,learned)
            exact_cards=len(cards)
            scan_offset=offset
        with _lock:
            _state.update(stage="market",matched_products=len(groups),job_id=job["id"],progress=dict(stage="market",done=0,total=len(groups)))
        rows=[]
        if groups and job["exchange_rate"]:
            rows=ro.scan(groups,own_ids,own_name=own_name,exchange_rate=job["exchange_rate"],
                         limit=MAX_ROWS,max_seconds=MARKET_BUDGET,offset=scan_offset,progress=market_progress,**params)
        summary=dict(job_id=job["id"],mode=mode,offset=offset,source=source,exact_cards=exact_cards,
                     exchange_rate=job["exchange_rate"],rate_date=job["rate_date"],**stats,
                     results=dict(Counter(r["status"] for r in rows)))
        summary["market_total"]=len(groups)
        summary["market_attempted"]=sum(r["status"]!="not_checked" for r in rows)
        summary["market_unchecked"]=max(0,len(groups)-summary["market_attempted"])
        if mode=="catalog":
            summary.update(sources=job["sources"],rate_missing=not job["exchange_rate"])
            summary["catalog_unchecked"]=max(0,stats.get("batch_offers",0)-stats.get("catalog_attempted",0))
        summary["partial"]=bool(summary.get("catalog_unchecked") or summary.get("catalog_access_blocked") or
                                summary.get("catalog_error") or summary.get("catalog_timeout") or
                                summary["market_unchecked"] or summary["results"].get("market_access_blocked"))
        log.info("Retail diagnostic completed mode=%s sources=%s eligible=%s matched=%s results=%s",
                 mode,summary.get("sources",[]),summary.get("eligible_offers"),summary.get("matched_products"),summary["results"])
        with _lock:
            _last_started=time.monotonic()+(270 if (summary["results"].get("market_access_blocked") or summary.get("catalog_access_blocked")) else 0)
            _state.update(state="completed",stage="done",rows=[r for r in rows if r["status"]!="not_checked"],summary=summary,
                          finished_at=_now(),expires=time.monotonic()+TTL)
    except Exception as exc:
        log.warning("Retail diagnostic failed: %s",type(exc).__name__)
        with _lock:
            _last_started=time.monotonic()
            _state.update(state="failed",stage="error",
                          error="Не удалось завершить диагностику. Проверь источники и журнал сервиса.",
                          finished_at=_now(),expires=time.monotonic()+TTL)


def _view(actor):
    # Caller holds lock. Keep all other admins' figures private.
    if _state.get("owner")!=actor:
        return {"state":"busy" if _state["state"]=="running" else "idle"}
    if _state.get("expires",float("inf"))<time.monotonic():
        return {"state":"idle"}
    return {k:v for k,v in _state.items() if k not in ("owner","expires")}


def own_shop():
    own=[x.strip() for x in os.getenv("RETAIL_OWN_SHOP_IDS","").split(",") if x.strip()]
    own_name=os.getenv("RETAIL_OWN_SHOP_NAME","Mobistore").strip()
    if (not own and not own_name) or any(not x.isascii() or not x.isdigit() or int(x)<=0 for x in own):
        raise ValueError("Укажи корректный ID своего магазина в настройках сервиса.")
    return own,own_name


def dispatch(path,data,uid,*,admin_store=None):
    global _last_started
    actor=int(uid)
    if not enabled():
        raise PermissionError("Раздел недоступен.")
    if admin_store is None:
        from . import store as admin_store
    if actor not in admin_store.launch_ids() or actor not in admin_store.approval_ids():
        raise PermissionError("Раздел недоступен.")
    if path=="/api/retail-opportunities/daily":
        from .retail_daily_report import recent
        return recent(actor)
    if path=="/api/retail-opportunities/status":
        with _lock:
            return _view(actor)
    if path!="/api/retail-opportunities/run":
        raise ValueError("Неизвестный запрос.")
    options=_settings(data)
    raw_offset=data.get("offset",0)
    if type(raw_offset) not in (int,str) or not str(raw_offset).isascii() or not str(raw_offset).isdigit() or len(str(raw_offset))>5 or int(raw_offset)>20000:
        raise ValueError("Некорректное смещение карточек.")
    options["offset"]=int(raw_offset)
    mode=data.get("mode","catalog")
    if mode not in ("catalog","review"):
        raise ValueError("Неизвестный режим поиска.")
    options["mode"]=mode
    source=data.get("source","all")
    if source not in ("all","shop.a1.by","shop.mts.by","stox.by","www.amd.by"):
        raise ValueError("Неизвестный магазин.")
    options["source"]=source if mode=="catalog" else "all"
    own,own_name=own_shop()
    with _lock:
        if _state["state"]=="running":
            return _view(actor)
        if _last_started and time.monotonic()-_last_started<COOLDOWN:
            raise ValueError("Подожди немного перед следующей проверкой.")
        _last_started=time.monotonic()
        _state.clear()
        _state.update(state="running",stage="snapshot",owner=actor,started_at=_now(),settings=options)
        worker=threading.Thread(target=_run,args=(actor,own,own_name,options),
                                name="retail-opportunities-pilot",daemon=True)
        try:
            worker.start()
        except RuntimeError:
            _state.update(state="failed",error="Не удалось запустить проверку.",expires=time.monotonic()+TTL)
        return _view(actor)
