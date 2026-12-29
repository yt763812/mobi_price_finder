"""Private daily retail analysis. Separate report storage; never publishes."""
import logging
import os
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from . import store

log=logging.getLogger(__name__)
MINSK=ZoneInfo("Europe/Minsk")
START_HOUR=10
END_HOUR=22
POLL=300
OWNER_KEY="OWNER_TELEGRAM_ID"
_lock=threading.Lock()
_started=False

def enabled():
    return os.getenv("RETAIL_DAILY_SCAN_ENABLED")=="1"

def owner():
    raw=os.getenv(OWNER_KEY,"").strip()
    if not raw.isascii() or not raw.isdigit():return None
    uid=int(raw)
    return uid if uid in store.launch_ids() & store.approval_ids() else None

def due(now):
    return START_HOUR<=now.hour<END_HOUR

def claim(day,uid):
    """Atomic once/day reservation; do not retry an interrupted run silently."""
    with store.connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS retail_daily_reports (
            local_day DATE PRIMARY KEY, owner_id BIGINT NOT NULL,
            state TEXT NOT NULL, started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            finished_at TIMESTAMPTZ, report JSONB)""")
        rate=conn.execute("SELECT usd_sale_byn FROM bsb_exchange_rates WHERE rate_date=%s",(day,)).fetchone()
        if not rate:return False
        from myfin_rate import validate_rate
        validate_rate(rate["usd_sale_byn"])
        result=conn.execute("""INSERT INTO retail_daily_reports(local_day,owner_id,state)
          VALUES (%s,%s,'running') ON CONFLICT(local_day) DO NOTHING RETURNING local_day""",(day,uid)).fetchone()
        return bool(result)

def save(day,uid,result):
    from psycopg.types.json import Jsonb
    with store.connect() as conn:
        conn.execute("""UPDATE retail_daily_reports SET state=%s,finished_at=now(),report=%s
                        WHERE local_day=%s AND owner_id=%s AND state='running'""",
                     (result["state"],Jsonb(result),day,uid))

def recent(uid):
    """The owner alone can view their last scheduled result."""
    if not enabled() or owner()!=uid:return {"state":"idle","scheduled":True}
    with store.connect() as conn:
        present=conn.execute("SELECT to_regclass('retail_daily_reports') AS name").fetchone()
        if not present or not present["name"]:return {"state":"idle","scheduled":True}
        row=conn.execute("""SELECT local_day,state,report,started_at,finished_at
             FROM retail_daily_reports WHERE owner_id=%s ORDER BY local_day DESC LIMIT 1""",(uid,)).fetchone()
    if not row:return {"state":"idle","scheduled":True}
    result=dict(row["report"] or {})
    result.update(state=row["state"],scheduled=True,local_day=str(row["local_day"]),
                  started_at=row["started_at"].isoformat(),finished_at=row["finished_at"].isoformat() if row["finished_at"] else None)
    if row["state"]=="running":
        age=(datetime.now(MINSK)-row["started_at"]).total_seconds()
        if age>3600:result.update(state="failed",error="Плановая проверка была прервана. Можно запустить поиск вручную.")
    return result

def tick(now=None):
    if not enabled():return
    uid=owner()
    if not uid:return
    now=now or datetime.now(MINSK)
    if not due(now):return
    from . import retail_opportunities_webapp as web
    if not web.enabled():return
    options=dict(web._settings({"halva":"3.5","delivery":"0","undercut":"1"}),mode="catalog",source="all",offset=0)
    own,own_name=web.own_shop()
    day=now.date()
    with web._lock:
        if web._state["state"]=="running" or (web._last_started and time.monotonic()-web._last_started<web.COOLDOWN):return
        if not claim(day,uid):return
        web._state.clear()
        web._last_started=time.monotonic()
        web._state.update(state="running",stage="snapshot",owner=uid,started_at=web._now(),settings=options,scheduled=True)
    # Synchronous in the daily worker, not in the web request thread.
    log.info("RETAIL_DAILY_START day=%s",day)
    web._run(uid,own,own_name,options)
    with web._lock:
        # Keep report separate from a concurrent new manual run.
        result=web._view(uid)
        if result.get("state") not in ("completed","failed"):result={"state":"failed","error":"Отчёт не завершён"}
        result=dict(result)
    save(day,uid,result)
    log.info("RETAIL_DAILY_FINISH day=%s state=%s",day,result["state"])

def start():
    global _started
    if not enabled():return
    with _lock:
        if _started:return
        _started=True
    def loop():
        while True:
            try:tick()
            except Exception as exc:log.warning("RETAIL_DAILY_ERROR %s",type(exc).__name__)
            time.sleep(POLL)
    threading.Thread(target=loop,name="retail-daily-report",daemon=True).start()
