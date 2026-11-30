"""Daily supplier price history and BSB Bank USD conversion."""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
import logging
import os
import re
from zoneinfo import ZoneInfo

from psycopg.rows import dict_row
from product_parser import parse_product

log = logging.getLogger(__name__)
MINSK = ZoneInfo("Europe/Minsk")
STALE_AFTER = timedelta(hours=120)
PERIOD_DAYS = {"7d": 7, "14d": 14, "30d": 30, "3m": 90, "6m": 180, "1y": 365, "all": None}

PRICE_HISTORY_DDL = (
    """CREATE TABLE IF NOT EXISTS bsb_exchange_rates (
        rate_date DATE PRIMARY KEY, usd_sale_byn NUMERIC(16,6) NOT NULL,
        source TEXT NOT NULL, fetched_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    """CREATE TABLE IF NOT EXISTS supplier_price_state (
        supplier_id BIGINT NOT NULL, product_key TEXT NOT NULL,
        price NUMERIC(16,2) NOT NULL, currency TEXT NOT NULL,
        tax_status TEXT NOT NULL, active BOOLEAN NOT NULL DEFAULT TRUE,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY(supplier_id,product_key)
    )""",
    """CREATE TABLE IF NOT EXISTS supplier_price_history (
        supplier_id BIGINT NOT NULL, supplier_name TEXT NOT NULL,
        product_key TEXT NOT NULL, local_day DATE NOT NULL,
        currency TEXT NOT NULL, tax_status TEXT NOT NULL,
        product_name TEXT NOT NULL, brand TEXT, model TEXT,
        storage_gb INTEGER, ram_gb INTEGER, color TEXT, sim TEXT,
        product_role TEXT NOT NULL, min_price NUMERIC(16,2),
        max_price NUMERIC(16,2), closing_price NUMERIC(16,2),
        status TEXT NOT NULL CHECK(status IN ('present','absent')),
        bsb_usd_sale_rate NUMERIC(16,6),
        observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY(supplier_id,product_key,local_day,currency,tax_status)
    )""",
    """CREATE INDEX IF NOT EXISTS ix_supplier_price_history_product_day
       ON supplier_price_history(product_key,local_day,supplier_id)""",
    """CREATE INDEX IF NOT EXISTS ix_supplier_price_history_supplier_day
       ON supplier_price_history(supplier_id,local_day DESC)""",
)


def ensure_price_history_schema(cur):
    for statement in PRICE_HISTORY_DDL:
        cur.execute(statement)
    cur.execute("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema=current_schema()
              AND table_name='supplier_price_state'
              AND column_name='product_name'
        ) AS has_legacy_columns
    """)
    row = cur.fetchone()
    if row and row["has_legacy_columns"]:
        cur.execute("""
            ALTER TABLE supplier_price_state
                DROP COLUMN IF EXISTS product_name,
                DROP COLUMN IF EXISTS supplier_name,
                DROP COLUMN IF EXISTS brand,
                DROP COLUMN IF EXISTS model,
                DROP COLUMN IF EXISTS storage_gb,
                DROP COLUMN IF EXISTS ram_gb,
                DROP COLUMN IF EXISTS color,
                DROP COLUMN IF EXISTS sim,
                DROP COLUMN IF EXISTS product_role
        """)


def _decimal(value):
    try:
        result = Decimal(str(value))
        return result if result.is_finite() and result > 0 else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def _clean_bundle_name(name):
    return re.split(
        r"\s*(?:\+|;|,)\s*(?:airpods?|наушник\w*|charger|зарядн\w*|"
        r"power\s*adapter|адаптер\w*|case|чехол\w*)\b",
        str(name or ""), maxsplit=1, flags=re.IGNORECASE,
    )[0].strip()


def product_identity(item):
    """Stable identity excludes region; missing specs remain explicit nulls."""
    name = str(item.get("original_name") or item.get("original") or item.get("name") or "").strip()
    # Imports already carry parser fields; reuse them to avoid reparsing million-row
    # snapshots. Legacy database offers are parsed lazily when product_role is absent.
    parsed = {} if "product_role" in item else parse_product(_clean_bundle_name(name))

    def choose(field):
        value = item.get(field)
        return value if value not in (None, "") else parsed.get(field)

    raw = item.get("condition_tags") or item.get("condition")
    conditions = set(str(x).casefold() for x in (raw or []))
    if isinstance(raw, str):
        try:
            conditions = set(str(x).casefold() for x in json.loads(raw))
        except Exception:
            conditions = {raw.casefold()}
    if not conditions:
        conditions.update(parsed.get("condition") or [])
    if conditions.intersection({"used", "refurbished", "activated"}):
        return None

    brand, model = choose("brand"), choose("model")
    storage, ram = choose("storage_gb"), choose("ram_gb")
    color, sim = choose("color"), choose("sim")
    role = item.get("product_role") or parsed.get("product_role") or "device"
    fallback = None
    if not model:
        fallback = re.sub(r"\s+", " ", _clean_bundle_name(name).casefold().replace("ё", "е")).strip()
        fallback = re.sub(r"(?<!\w)(?:usa|us|eu|global|cn|hk|uae|japan|uk|europe|china|сша|европа|китай|гонконг|оаэ)(?!\w)", "", fallback)
        fallback = re.sub(r"\s+", " ", fallback).strip()
    identity = {
        "brand": str(brand).casefold() if brand else None,
        "model": re.sub(r"\s+", " ", str(model).casefold()).strip() if model else None,
        "fallback": fallback,
        "storage_gb": int(storage) if storage is not None else None,
        "ram_gb": int(ram) if ram is not None else None,
        "color": str(color).casefold() if color else None,
        "sim": str(sim).casefold() if sim else None,
        "role": str(role).casefold(),
    }
    encoded = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    display_name = re.sub(
        r"(?<!\w)(?:usa|us|eu|global|cn|hk|uae|japan|uk|europe|china|сша|европа|китай|гонконг|оаэ)(?!\w)",
        "", name, flags=re.IGNORECASE,
    )
    display_name = re.sub(r"\s+", " ", display_name).strip(" -/,")
    return {"key": hashlib.sha256(encoded.encode("utf-8")).hexdigest(), **identity,
            "name": display_name or str(model or fallback or "Неизвестный товар")}


def _effective_tax(supplier_name, tax_status):
    if str(supplier_name or "").strip().casefold() in ("shop.a1.by", "shop.mts.by"):
        return "with_vat"
    return tax_status or "unknown"


def _local_now():
    return datetime.now(timezone.utc).astimezone(MINSK)


def get_bsb_usd_sale_rate(day=None):
    """Cache one BSB USD selling quote per Minsk day; never invent old rates."""
    import psycopg
    target = day or _local_now().date()
    dsn = os.getenv("DATABASE_URL")
    if not dsn:
        return None
    with psycopg.connect(dsn, connect_timeout=10) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS bsb_exchange_rates (
            rate_date DATE PRIMARY KEY, usd_sale_byn NUMERIC(16,6) NOT NULL,
            source TEXT NOT NULL, fetched_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )""")
        row = conn.execute(
            "SELECT usd_sale_byn FROM bsb_exchange_rates WHERE rate_date=%s", (target,)
        ).fetchone()
        if row:
            return Decimal(str(row[0]))
    if target != _local_now().date():
        return None
    try:
        from myfin_rate import fetch_bsb_usd_sale
        rate = _decimal(fetch_bsb_usd_sale())
        if rate is None:
            return None
        with psycopg.connect(dsn, connect_timeout=10) as conn:
            conn.execute(
                """INSERT INTO bsb_exchange_rates(rate_date,usd_sale_byn,source)
                   VALUES (%s,%s,'Myfin: БСБ Банк, курс продажи USD')
                   ON CONFLICT(rate_date) DO NOTHING""", (target, rate)
            )
            row = conn.execute(
                "SELECT usd_sale_byn FROM bsb_exchange_rates WHERE rate_date=%s", (target,)
            ).fetchone()
        return Decimal(str(row[0])) if row else rate
    except Exception:
        log.exception("Could not cache BSB USD sale rate for %s", target)
        return None


def record_supplier_snapshot_history(cur, supplier_id, supplier_name, offers, bsb_rate=None):
    """Called in the same transaction as a validated full supplier replacement."""
    ensure_price_history_schema(cur)
    today = _local_now().date()
    cur.execute("""
        CREATE TEMP TABLE tmp_supplier_price_snapshot (
            product_key TEXT PRIMARY KEY, product_name TEXT NOT NULL,
            brand TEXT, model TEXT, storage_gb INTEGER, ram_gb INTEGER,
            color TEXT, sim TEXT, product_role TEXT NOT NULL,
            price NUMERIC(16,2) NOT NULL, min_price NUMERIC(16,2) NOT NULL,
            max_price NUMERIC(16,2) NOT NULL, currency TEXT NOT NULL,
            tax_status TEXT NOT NULL
        ) ON COMMIT DROP
    """)
    insert_sql = """INSERT INTO tmp_supplier_price_snapshot
        (product_key,product_name,brand,model,storage_gb,ram_gb,color,sim,
         product_role,price,min_price,max_price,currency,tax_status)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(product_key) DO UPDATE SET
            product_name=EXCLUDED.product_name,brand=EXCLUDED.brand,model=EXCLUDED.model,
            storage_gb=EXCLUDED.storage_gb,ram_gb=EXCLUDED.ram_gb,color=EXCLUDED.color,
            sim=EXCLUDED.sim,product_role=EXCLUDED.product_role,
            min_price=LEAST(tmp_supplier_price_snapshot.min_price,EXCLUDED.min_price),
            max_price=GREATEST(tmp_supplier_price_snapshot.max_price,EXCLUDED.max_price),
            price=EXCLUDED.price,currency=EXCLUDED.currency,tax_status=EXCLUDED.tax_status"""
    batch = []
    processed = 0
    for item in offers:
        identity = product_identity(item)
        if not identity:
            continue
        price = _decimal(item.get("price"))
        if price is None:
            continue
        currency = str(item.get("currency") or "UNKNOWN").upper()
        tax = _effective_tax(supplier_name, item.get("tax_status"))
        batch.append((
            identity["key"],identity["name"],identity["brand"],identity["model"],
            identity["storage_gb"],identity["ram_gb"],identity["color"],identity["sim"],
            identity["role"],price,price,price,currency,tax,
        ))
        processed += 1
        if len(batch) >= 2000:
            cur.executemany(insert_sql,batch)
            batch.clear()
    if batch:
        cur.executemany(insert_sql,batch)

    cur.execute("""
        INSERT INTO supplier_price_history (
            supplier_id,supplier_name,product_key,local_day,currency,tax_status,
            product_name,brand,model,storage_gb,ram_gb,color,sim,product_role,
            min_price,max_price,closing_price,status,bsb_usd_sale_rate,observed_at
        )
        SELECT %s,%s,t.product_key,%s,t.currency,t.tax_status,t.product_name,
            t.brand,t.model,t.storage_gb,t.ram_gb,t.color,t.sim,t.product_role,
            CASE WHEN s.active AND s.currency=t.currency AND s.tax_status=t.tax_status
                 THEN LEAST(t.min_price,s.price) ELSE t.min_price END,
            CASE WHEN s.active AND s.currency=t.currency AND s.tax_status=t.tax_status
                 THEN GREATEST(t.max_price,s.price) ELSE t.max_price END,
            t.price,'present',%s,now()
        FROM tmp_supplier_price_snapshot t
        LEFT JOIN supplier_price_state s
          ON s.supplier_id=%s AND s.product_key=t.product_key
        WHERE s.product_key IS NULL OR NOT s.active
           OR s.price IS DISTINCT FROM t.price
           OR s.currency IS DISTINCT FROM t.currency
           OR s.tax_status IS DISTINCT FROM t.tax_status
        ON CONFLICT (supplier_id,product_key,local_day,currency,tax_status)
        DO UPDATE SET
            min_price=LEAST(supplier_price_history.min_price,EXCLUDED.min_price),
            max_price=GREATEST(supplier_price_history.max_price,EXCLUDED.max_price),
            closing_price=EXCLUDED.closing_price,status='present',
            bsb_usd_sale_rate=EXCLUDED.bsb_usd_sale_rate,observed_at=now()
    """,(supplier_id,supplier_name,today,bsb_rate,supplier_id))

    cur.execute("""
        INSERT INTO supplier_price_history (
            supplier_id,supplier_name,product_key,local_day,currency,tax_status,
            product_name,brand,model,storage_gb,ram_gb,color,sim,product_role,
            min_price,max_price,closing_price,status,bsb_usd_sale_rate,observed_at
        )
        SELECT s.supplier_id,h.supplier_name,s.product_key,%s,s.currency,s.tax_status,
            h.product_name,h.brand,h.model,h.storage_gb,h.ram_gb,h.color,h.sim,h.product_role,
            NULL,NULL,NULL,'absent',%s,now()
        FROM supplier_price_state s
        JOIN LATERAL (
            SELECT h.supplier_name,h.product_name,h.brand,h.model,h.storage_gb,
                   h.ram_gb,h.color,h.sim,h.product_role
            FROM supplier_price_history h
            WHERE h.supplier_id=s.supplier_id AND h.product_key=s.product_key
            ORDER BY h.local_day DESC,h.observed_at DESC LIMIT 1
        ) h ON TRUE
        LEFT JOIN tmp_supplier_price_snapshot t ON t.product_key=s.product_key
        WHERE s.supplier_id=%s AND s.active AND t.product_key IS NULL
        ON CONFLICT (supplier_id,product_key,local_day,currency,tax_status)
        DO UPDATE SET min_price=NULL,max_price=NULL,closing_price=NULL,
            status='absent',bsb_usd_sale_rate=EXCLUDED.bsb_usd_sale_rate,observed_at=now()
    """,(today,bsb_rate,supplier_id))

    cur.execute("""
        UPDATE supplier_price_state s SET active=FALSE,updated_at=now()
        WHERE s.supplier_id=%s AND s.active
          AND NOT EXISTS (SELECT 1 FROM tmp_supplier_price_snapshot t
                          WHERE t.product_key=s.product_key)
    """,(supplier_id,))
    cur.execute("""
        INSERT INTO supplier_price_state (
            supplier_id,product_key,price,currency,tax_status,active,updated_at
        )
        SELECT %s,product_key,price,currency,tax_status,TRUE,now()
        FROM tmp_supplier_price_snapshot
        ON CONFLICT (supplier_id,product_key) DO UPDATE SET
            price=EXCLUDED.price,currency=EXCLUDED.currency,
            tax_status=EXCLUDED.tax_status,active=TRUE,updated_at=now()
        WHERE supplier_price_state.price IS DISTINCT FROM EXCLUDED.price
           OR supplier_price_state.currency IS DISTINCT FROM EXCLUDED.currency
           OR supplier_price_state.tax_status IS DISTINCT FROM EXCLUDED.tax_status
           OR supplier_price_state.active IS DISTINCT FROM TRUE
    """,(supplier_id,))
    return processed


def ensure_history_baseline(offers):
    """Seed searched legacy offers at their real last-import timestamp."""
    import psycopg
    by_key = {}
    for offer in offers:
        ident = product_identity(offer)
        price = _decimal(offer.get("price"))
        sid = offer.get("supplier_id")
        if not ident or price is None or sid is None:
            continue
        currency = str(offer.get("currency") or "UNKNOWN").upper()
        tax = _effective_tax(offer.get("supplier_name"), offer.get("tax_status"))
        updated = offer.get("updated_at") or datetime.now(timezone.utc)
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        local_day = updated.astimezone(MINSK).date()
        by_key[(sid,ident["key"])] = (offer,ident,price,currency,tax,local_day,updated)
    if not by_key:
        return
    if any(item[5] == _local_now().date() for item in by_key.values()):
        get_bsb_usd_sale_rate()
    with psycopg.connect(os.getenv("DATABASE_URL"),connect_timeout=10) as conn:
        for (sid,key),(offer,ident,price,currency,tax,local_day,updated) in by_key.items():
            rate_row = conn.execute(
                "SELECT usd_sale_byn FROM bsb_exchange_rates WHERE rate_date=%s",(local_day,)
            ).fetchone()
            rate = Decimal(str(rate_row[0])) if rate_row else None
            exists = conn.execute(
                "SELECT 1 FROM supplier_price_state WHERE supplier_id=%s AND product_key=%s",
                (sid,key)
            ).fetchone()
            if exists:
                continue
            conn.execute("""
                INSERT INTO supplier_price_state (
                    supplier_id,product_key,price,currency,tax_status,active,updated_at
                ) VALUES (%s,%s,%s,%s,%s,TRUE,%s)
                ON CONFLICT(supplier_id,product_key) DO NOTHING
            """,(sid,key,price,currency,tax,updated))
            conn.execute("""
                INSERT INTO supplier_price_history (
                    supplier_id,supplier_name,product_key,local_day,currency,tax_status,
                    product_name,brand,model,storage_gb,ram_gb,color,sim,product_role,
                    min_price,max_price,closing_price,status,bsb_usd_sale_rate,observed_at
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                          'present',%s,%s)
                ON CONFLICT(supplier_id,product_key,local_day,currency,tax_status) DO NOTHING
            """,(sid,offer.get("supplier_name") or "",key,local_day,currency,tax,
                 ident["name"],ident["brand"],ident["model"],ident["storage_gb"],
                 ident["ram_gb"],ident["color"],ident["sim"],ident["role"],
                 price,price,price,rate,updated))


def fetch_price_history(product_key, supplier_id=None, period="30d"):
    import psycopg
    days = PERIOD_DAYS.get(period,30)
    start = _local_now().date()-timedelta(days=days) if days else None
    supplier_filter = "AND h.supplier_id=%s" if supplier_id is not None else ""
    extra = [supplier_id] if supplier_id is not None else []
    with psycopg.connect(os.getenv("DATABASE_URL"),connect_timeout=10,row_factory=dict_row) as conn:
        if start:
            params = [product_key,*extra,start,product_key,*extra,start]
            query = f"""
                WITH before_period AS (
                    SELECT h.*,COALESCE(s.name,h.supplier_name) AS display_supplier_name,
                           s.last_price_import_at,
                           ROW_NUMBER() OVER(PARTITION BY h.supplier_id
                               ORDER BY h.local_day DESC,h.observed_at DESC) AS rn
                    FROM supplier_price_history h LEFT JOIN suppliers s ON s.id=h.supplier_id
                    WHERE h.product_key=%s {supplier_filter} AND h.local_day < %s
                ), anchor AS (SELECT * FROM before_period WHERE rn=1),
                recent AS (
                    SELECT h.*,COALESCE(s.name,h.supplier_name) AS display_supplier_name,
                           s.last_price_import_at,NULL::BIGINT AS rn
                    FROM supplier_price_history h LEFT JOIN suppliers s ON s.id=h.supplier_id
                    WHERE h.product_key=%s {supplier_filter} AND h.local_day >= %s
                )
                SELECT * FROM anchor UNION ALL SELECT * FROM recent
                ORDER BY display_supplier_name,local_day,observed_at
            """
        else:
            params = [product_key,*extra]
            query = f"""
                SELECT h.*,COALESCE(s.name,h.supplier_name) AS display_supplier_name,
                       s.last_price_import_at
                FROM supplier_price_history h LEFT JOIN suppliers s ON s.id=h.supplier_id
                WHERE h.product_key=%s {supplier_filter}
                ORDER BY display_supplier_name,local_day,observed_at
            """
        rows = conn.execute(query,params).fetchall()
        rates = {r["rate_date"]:Decimal(str(r["usd_sale_byn"])) for r in conn.execute(
            "SELECT rate_date,usd_sale_byn FROM bsb_exchange_rates WHERE rate_date >= %s",
            (start or date(1970,1,1),)
        ).fetchall()}
    by_supplier = defaultdict(list)
    now_utc = datetime.now(timezone.utc)
    for row in rows:
        item = dict(row)
        name = item.pop("display_supplier_name",None) or item.get("supplier_name") or "Поставщик"
        item["supplier_name"] = name
        last_import = item.get("last_price_import_at")
        item["stale"] = bool(last_import and (now_utc-last_import.astimezone(timezone.utc)) >= STALE_AFTER)
        item["rate"] = item.get("bsb_usd_sale_rate") or rates.get(item["local_day"])
        value = item.get("closing_price")
        item["price_byn"] = item["price_usd"] = None
        if value is not None:
            value = Decimal(str(value))
            currency = (item.get("currency") or "").upper()
            if currency == "BYN":
                item["price_byn"] = value
                item["price_usd"] = value/item["rate"] if item["rate"] else None
            elif currency == "USD":
                item["price_usd"] = value
                item["price_byn"] = value*item["rate"] if item["rate"] else None
        by_supplier[name].append(item)
    result = []
    for name,events in by_supplier.items():
        events.sort(key=lambda e:(e["local_day"],e["observed_at"]))
        # A daily chart has one final state per day.
        daily = {}
        for event in events:
            daily[event["local_day"]] = event
        result.extend(daily.values())
    return sorted(result,key=lambda e:(e["supplier_name"],e["local_day"]))


def render_price_history_chart(events,title,period="30d"):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter

    fig,axes = plt.subplots(2,1,figsize=(10,7),sharex=True,constrained_layout=True)
    names = sorted({e["supplier_name"] for e in events})
    palette = plt.rcParams["axes.prop_cycle"].by_key().get("color",[])
    for idx,name in enumerate(names):
        color = palette[idx%len(palette)] if palette else None
        series = sorted((e for e in events if e["supplier_name"]==name),
                        key=lambda e:(e["local_day"],e["observed_at"]))
        xs = [datetime.combine(e["local_day"],datetime.min.time()) for e in series]
        for ax,field,lowfield,highfield,label in (
            (axes[0],"price_byn","min_price","max_price","BYN"),
            (axes[1],"price_usd","min_price","max_price","USD"),
        ):
            ys=[]; lows=[]; highs=[]
            for e in series:
                if e["status"]!="present" or e[field] is None:
                    ys.append(float("nan"));lows.append(float("nan"));highs.append(float("nan"))
                    continue
                rate=e.get("rate")
                cur=(e.get("currency") or "").upper()
                factor=(Decimal(1) if ((label=="BYN" and cur=="BYN") or (label=="USD" and cur=="USD"))
                        else rate if label=="BYN" and cur=="USD" else (Decimal(1)/rate if rate else None))
                if factor is None:
                    ys.append(float("nan"));lows.append(float("nan"));highs.append(float("nan"))
                else:
                    ys.append(float(e[field]))
                    lows.append(float(Decimal(str(e["min_price"]))*factor))
                    highs.append(float(Decimal(str(e["max_price"]))*factor))
            legend=name+(" · устарела" if any(e["stale"] for e in series) else "")
            ax.plot(xs,ys,marker="o",markersize=3,linewidth=1.7,
                    drawstyle="steps-post",label=legend,color=color)
            ax.fill_between(xs,lows,highs,alpha=.12,step="post",color=color)
            ax.set_ylabel(label);ax.grid(True,alpha=.25)
            ax.yaxis.set_major_formatter(FuncFormatter(lambda value,_:f"{value:,.0f}"))
    axes[0].set_title(title,loc="left",fontsize=12)
    for ax in axes:
        if names: ax.legend(loc="best",fontsize=7)
    axes[1].xaxis.set_major_locator(mdates.AutoDateLocator())
    axes[1].xaxis.set_major_formatter(mdates.DateFormatter("%d.%m"))
    axes[1].set_xlabel("Дата (Europe/Minsk)")
    output=io.BytesIO()
    fig.savefig(output,format="png",dpi=140,bbox_inches="tight")
    plt.close(fig);output.seek(0)
    return output


def history_summary(events):
    present=[e for e in events if e["status"]=="present" and e.get("price_byn") is not None]
    if not present:return None
    values=[e["price_byn"] for e in present]
    latest=max(present,key=lambda e:(e["local_day"],e["observed_at"]))
    return {"min_byn":min(values),"max_byn":max(values),"last_byn":latest["price_byn"],"latest":latest}
