"""Explicitly authorized catalog PATCH batches; no full-list replacement."""
import os
import hashlib
import json
import logging
import time
import re
from decimal import Decimal
from uuid import UUID
import requests
from .publication_draft import final_price
from . import exporter, catalog_lookup as cat, pricing
from .product_identity import is_assisst

log=logging.getLogger(__name__)

PROFILE = {
    'currency':'BYN', 'warranty':12, 'deliveryTownTime':1,
    'deliveryCountryTime':2, 'isCashless':'да', 'termHalva':3,
    'hasOnlinerPrime':'нет',
    'inStock':'да', 'pricePromo':'0.00',
    'producer':'Hong Fu Jin Precision Electronics и Building K06, Foxconn Technology Park, Comprehensive Bonded Area Airpot District, Zhengzhou City, Henan Province 4511262, Китай. Завод изготовителя: Building K06, Foxconn Technology Park, Comprehensive Bonded Area Airpot District, Zhengzhou City, Henan Province 4511262, Китай',
    'importer':'ООО «ЭффективСмарт» 220083, РБ, г. Минск, пр-т Дзержинского дом 78  офис 121',
    'serviceCenters':'Авторизованный сервисный центр Apple в Беларуси: ООО «Максолюшнс» 220004, г. Минск, ул. Немига 12А Галерея «Элатио» пом 10. оф. 7 т.+375 17 200 86 25, +375 29 603 35 23, cafeconnect.by СЦ «Сервис Точка Бай», г. Минск, ул. П. Бровки 17-101 +375 17 2840203',
    'comment':'Интернет-магазин техники с быстрой доставкой по Беларуси. Большой выбор смартфонов, бытовой техники, аксессуаров  и товаров для дома. Возможна доставка и самовывоз.',
}

def is_iphone(item):
    lookup=item.get('catalog_lookup') or {}
    return str(lookup.get('manufacturer_name','')).lower()=='apple' and str(lookup.get('section_id'))=='181' and bool(re.search(r'\biphone\b',str(item.get('model','')),re.I))

def publication_item(item):
    return is_iphone(item) or (item.get('catalog_lookup') or {}).get('publication_intent') in ('new','update')

def section_id(item):
    return int(item['catalog_lookup']['section_id'])

def ensure_intent(item,plan):
    intent=(item.get('catalog_lookup') or {}).get('publication_intent')
    if intent and plan['mode'] not in (intent,'same'):
        raise ValueError('Наличие предложения изменилось после сверки. Нужна новая сверка.')

def clean_profile(value):
    keys={'producer','importer','serviceCenters','warranty'}
    if not isinstance(value,dict) or set(value)!=keys:raise ValueError('Укажи изготовителя, импортёра, сервисные центры и гарантию.')
    result={}
    for key in keys-{'warranty'}:
        v=value[key]
        if not isinstance(v,str) or not 1<=len(v.strip())<=2000:raise ValueError('Не заполнены реквизиты товара.')
        result[key]=v.strip()
    w=value['warranty']
    if type(w) is not int or not 0<=w<=120:raise ValueError('Некорректный срок гарантии (месяцы).')
    return dict(result,warranty=w)

def new_profile(item):
    if is_iphone(item):return dict(PROFILE)
    lookup=item['catalog_lookup']
    from .brand_profiles import suggested_profile
    profile=lookup.get('publication_profile') or suggested_profile(item)
    if not profile:
        raise ValueError('Для нового товара подтверди реквизиты изготовителя, импортёра, сервиса и гарантии.')
    return dict(PROFILE,**clean_profile(profile))

def ensure_unique(conn,job_id,pid):
    if conn.execute("""SELECT count(*) AS n FROM onliner_candidates WHERE last_job_id=%s
        AND catalog_lookup->>'status'='exact' AND catalog_lookup->>'product_id'=%s""",(job_id,str(pid))).fetchone()['n']!=1:
        raise ValueError('Несколько совпадений productId. Нужна ручная проверка.')

def used_item(item):
    lookup=item.get('catalog_lookup') or {};p=item.get('pricing') or {}
    return is_assisst(item.get('model'),item.get('color'),lookup.get('title'),p.get('original_name'))

def is_locked(conn,pid):
    return bool(conn.execute('SELECT 1 FROM onliner_publication_locks WHERE product_id=%s',(str(pid),)).fetchone())

def ensure_unlocked(conn,pid):
    if is_locked(conn,pid):raise ValueError('Позиция заблокирована замком.')

def build_payload(item, discounts=None, *, quote_only=False):
    if not item or item.get('status')!='approved' or not publication_item(item):
        raise ValueError('Нужна актуальная согласованная позиция.')
    if used_item(item):raise ValueError('ASIS/ASSISST: состояние нового товара не подтверждено. Нужна новая сверка.')
    if item.get('publication_locked'):raise ValueError('Позиция заблокирована замком.')
    lookup=item.get('catalog_lookup') or {}; p=item.get('pricing') or {}
    pid=str(lookup.get('product_id') or '')
    if lookup.get('status')!='exact' or p.get('status')!='ok' or not pid.isdigit() or int(pid)<=0 or not lookup.get('title'):
        raise ValueError('Нет точного productId или закупки.')
    from .retail_stock import require_snapshot
    require_snapshot(p)
    if lookup.get('existing_count',0)>1 or item.get('publication_duplicate'):
        raise ValueError('Несколько предложений одного productId; нужна ручная проверка.')
    if not is_iphone(item):
        if section_id(item) not in pricing.TARIFFS or not lookup.get('manufacturer_id') or not lookup.get('manufacturer_name'):
            raise ValueError('Не подтверждены тариф или производитель.')
    if not margin_valid(item,final_price(item)):raise ValueError('Цена ниже закупки с комиссиями.')
    from .promo import promo_quote
    promo=promo_quote(item,discounts)
    if promo['blocked']:raise ValueError('Промоцена убыточна или не рассчитана: '+str(pid))
    profile={}
    if not quote_only and (is_iphone(item) or lookup.get('publication_intent')=='new'):
        profile=new_profile(item)
    return dict(profile,pricePromo=promo['price'],id=pid,productId=int(pid),
                category='Мобильные телефоны' if is_iphone(item) else item['category'],
                currency='BYN',vendor=lookup.get('manufacturer_name'),model=lookup['title'],article='',price=str(final_price(item)))

def payload_matches(item,payload):
    # The explicitly confirmed promo price is frozen in the queue, not
    # recalculated from settings changed after confirmation.
    try:
        base=build_payload(item)
        promo=Decimal(str(payload.get('pricePromo','0.00')))
        if not promo.is_finite() or promo<0 or (promo>0 and promo>=final_price(item)):return False
        return dict(base,pricePromo=str(payload.get('pricePromo','0.00')))==payload
    except (ValueError,TypeError,ArithmeticError,KeyError):return False

def profile_scope(item):
    lookup=item.get('catalog_lookup') or {};p=item.get('pricing') or {}
    scope=tuple(str(v or '') for v in (lookup.get('section_id'),lookup.get('manufacturer_id'),p.get('supplier_id')))
    return scope if all(x.isdigit() and int(x)>0 for x in scope) else None

def init_publication(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS onliner_api_diagnostic (
        id INTEGER PRIMARY KEY CHECK(id=1), state TEXT NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), result JSONB)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS onliner_publication_heartbeat (
        id INTEGER PRIMARY KEY CHECK(id=1), updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
    conn.execute("""CREATE TABLE IF NOT EXISTS onliner_fixed_prices (
        product_id TEXT PRIMARY KEY, price NUMERIC(16,2) NOT NULL CHECK(price>0),
        actor_id BIGINT NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
    conn.execute("""CREATE TABLE IF NOT EXISTS onliner_fixed_price_log (
        id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, product_id TEXT NOT NULL,
        old_price NUMERIC(16,2), new_price NUMERIC(16,2), fixed BOOLEAN NOT NULL,
        actor_id BIGINT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
    conn.execute("""CREATE TABLE IF NOT EXISTS onliner_publication_locks (
        product_id TEXT PRIMARY KEY, actor_id BIGINT NOT NULL,
        locked_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
    conn.execute("""CREATE TABLE IF NOT EXISTS onliner_publication_attempts (
        id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        product_id TEXT NOT NULL, candidate_id BIGINT NOT NULL,
        job_id BIGINT NOT NULL, actor_id BIGINT NOT NULL,
        payload JSONB NOT NULL, state TEXT NOT NULL DEFAULT 'queued',
        detail TEXT, import_id TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
    conn.execute('ALTER TABLE onliner_publication_attempts ADD COLUMN IF NOT EXISTS import_report JSONB')
    conn.execute('ALTER TABLE onliner_publication_attempts ADD COLUMN IF NOT EXISTS previous_offer JSONB')
    conn.execute('ALTER TABLE onliner_publication_attempts ADD COLUMN IF NOT EXISTS sent_payload JSONB')
    conn.execute('ALTER TABLE onliner_publication_attempts ADD COLUMN IF NOT EXISTS batch_id UUID')
    conn.execute('ALTER TABLE onliner_publication_attempts ADD COLUMN IF NOT EXISTS patch_size INTEGER')
    conn.execute('ALTER TABLE onliner_publication_attempts ADD COLUMN IF NOT EXISTS autopilot_revision BIGINT')
    conn.execute('ALTER TABLE onliner_publication_attempts ADD COLUMN IF NOT EXISTS section_id INTEGER NOT NULL DEFAULT 181')
    conn.execute("""CREATE TABLE IF NOT EXISTS onliner_publication_profiles (
        product_id TEXT PRIMARY KEY, section_id TEXT NOT NULL, manufacturer_id TEXT NOT NULL,
        profile JSONB NOT NULL, actor_id BIGINT NOT NULL)""")
    conn.execute('ALTER TABLE onliner_publication_profiles ADD COLUMN IF NOT EXISTS supplier_id TEXT')
    conn.execute("""CREATE TABLE IF NOT EXISTS onliner_publication_brand_profiles (
        section_id TEXT NOT NULL, manufacturer_id TEXT NOT NULL, supplier_id TEXT NOT NULL,
        profile JSONB NOT NULL, actor_id BIGINT NOT NULL,
        PRIMARY KEY(section_id,manufacturer_id,supplier_id))""")
    conn.execute('CREATE INDEX IF NOT EXISTS onliner_publication_batch_idx ON onliner_publication_attempts(batch_id,id) WHERE batch_id IS NOT NULL')
    conn.execute('ALTER TABLE onliner_publication_attempts DROP CONSTRAINT IF EXISTS onliner_publication_attempts_product_id_key')
    conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS onliner_publication_active_product
        ON onliner_publication_attempts(product_id) WHERE state IN ('queued','checking','sending','accepted','uncertain')""")
    conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS onliner_publication_job_product
        ON onliner_publication_attempts(job_id,product_id) WHERE state NOT IN ('blocked')""")

def publication_mode():
    if os.getenv('ONLINER_PUBLISH_ENABLED','').strip()!='1':return 'off'
    return 'iphone' if os.getenv('ONLINER_PUBLISH_MODE','').strip().lower()=='iphone' else 'pilot'

def enqueue(cid,actor,expected_digest,plans=None):
    return enqueue_many([cid],actor,expected_digest,plans)[0]

def publication_snapshot():
    from . import store
    with store.connect() as conn:
        job=conn.execute('SELECT id,state,stage FROM onliner_jobs ORDER BY id DESC LIMIT 1').fetchone()
        result={'job':job,'eligible':[],'excluded':[],'pending':0,'pending_items':[],'approved':0,'other_approved':0}
        if not job or job['state']!='completed':return result
        rows=conn.execute("""SELECT c.*, a.state AS publication_state,
            a.import_id AS publication_import_id, a.detail AS publication_detail,
            (l.product_id IS NOT NULL) AS publication_locked,
            to_jsonb(s)->>'last_price_import_at' AS supplier_last_import_at,
            bp.profile AS brand_profile
            FROM onliner_candidates c
            LEFT JOIN LATERAL (
                SELECT * FROM onliner_publication_attempts a
                WHERE a.product_id=c.catalog_lookup->>'product_id'
                AND (a.state IN ('queued','checking','sending','accepted','uncertain')
                     OR (a.job_id=c.last_job_id AND a.state<>'blocked'))
                ORDER BY a.id DESC LIMIT 1
            ) a ON TRUE
            LEFT JOIN onliner_publication_locks l ON l.product_id=c.catalog_lookup->>'product_id'
            LEFT JOIN suppliers s ON s.id::text=c.pricing->>'supplier_id'
            LEFT JOIN onliner_publication_brand_profiles bp ON bp.section_id=c.catalog_lookup->>'section_id'
                AND bp.manufacturer_id=c.catalog_lookup->>'manufacturer_id' AND bp.supplier_id=c.pricing->>'supplier_id'
            WHERE c.last_job_id=%s ORDER BY c.id""",(job['id'],)).fetchall()
        from collections import Counter
        counts=Counter(str(x['catalog_lookup'].get('product_id')) for x in rows if x['catalog_lookup'].get('status')=='exact')
        for item in rows:
            if used_item(item):continue
            if counts[str(item['catalog_lookup'].get('product_id'))]>1:item['publication_duplicate']=True
            if not publication_item(item) and item['status']=='approved':
                result['other_approved']+=1
                result['excluded'].append((item,'Нет подтверждённой позиции для публикации.'))
                continue
            if item['status'] in ('pending','needs_review'):
                result['pending']+=1
                result['pending_items'].append(item)
                continue
            if item['status']!='approved':continue
            result['approved']+=1
            state=item['publication_state']
            if state is not None and (state!='blocked' or item['publication_import_id'] is not None):
                result['excluded'].append((item,'Журнал: '+state))
                continue
            try:
                build_payload(item)
            except (ValueError,TypeError,KeyError,ArithmeticError) as exc:
                result['excluded'].append((item,'Не готов к отправке: '+str(exc)))
                continue
            result['eligible'].append(item)
        return result

def eligible_items():
    return publication_snapshot()['eligible']

def snapshot_text(snapshot):
    job=snapshot['job']
    if not job:return 'Сверок пока не было.'
    if job['state']!='completed':return f"Сверка #{job['id']}: {job['state']}. Для публикации нужна завершённая сверка."
    return (f"Сверка #{job['id']}\n"
            f"Согласовано товаров: {snapshot['approved']}\n"
            f"Ожидают согласования: {snapshot['pending']}\n"
            f"Доступно для отправки: {len(snapshot['eligible'])}\n"
            f"Исключено из отправки: {len(snapshot['excluded'])}\n"
            f"Без подтверждённой позиции: {snapshot['other_approved']}")

def batch_digest(items, discounts=None, plans=None):
    data=[(str(x['id']),x.get('last_job_id'),x.get('model'),x.get('color'),x.get('category'),{k:v for k,v in (x.get('pricing') or {}).items() if k!='competitor'},build_payload(x,discounts),None if plans is None else plans[str(x['id'])]) for x in sorted(items,key=lambda x:x['id'])]
    return hashlib.sha256(json.dumps(data,ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:24]

def enqueue_many(cids,actor,expected_digest=None,plans=None,*,batch_id=None,patch_size=None):
    if patch_size is not None and (type(patch_size) is not int or patch_size not in (1,10,20,30,50)):
        raise ValueError('Недопустимый размер пакета.')
    from . import store
    from psycopg.types.json import Jsonb
    if actor not in store.approval_ids():raise ValueError('Нет доступа.')
    if batch_id is not None:batch_id=str(UUID(str(batch_id)))
    with store.connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        # A stale preview cannot authorize different products or prices.
        job=conn.execute('SELECT id,state FROM onliner_jobs ORDER BY id DESC LIMIT 1').fetchone()
        if not job or job['state']!='completed':raise ValueError('Нужна актуальная завершённая сверка.')
        if not cids or len(cids)!=len(set(cids)):raise ValueError('Пустой список или повтор кандидата.')
        items=conn.execute('SELECT * FROM onliner_candidates WHERE id=ANY(%s) ORDER BY id FOR UPDATE',(list(cids),)).fetchall()
        if len(items)!=len(cids) or any(x['last_job_id']!=job['id'] for x in items):
            raise ValueError('Очередь изменилась. Открой список заново.')
        from .promo import get_settings
        discounts=get_settings(conn)
        if plans is None or expected_digest is None or batch_digest(items,discounts,plans)!=expected_digest:
            raise ValueError('Состав или цены изменились. Подтверди заново.')
        payloads=[build_payload(item,discounts) for item in items]
        if len({p['productId'] for p in payloads})!=len(payloads):
            raise ValueError('В списке повторяется productId. Разреши конфликт вручную.')
        ids=[]
        for item,payload in zip(items,payloads):
            plan=plans[str(item['id'])]
            if plan['mode'] not in ('new','update'):raise ValueError('Позиция не требует отправки.')
            pid=str(payload['productId'])
            ensure_unlocked(conn,pid)
            ensure_unique(conn,job['id'],pid)
            ensure_intent(item,plan)
            if conn.execute("""SELECT id FROM onliner_publication_attempts WHERE product_id=%s
                AND (state IN ('queued','checking','sending','accepted','uncertain')
                OR (job_id=%s AND state<>'blocked')) LIMIT 1""",(pid,job['id'])).fetchone():
                raise ValueError('Для productId '+pid+' уже есть активная отправка или публикация этой сверки.')
            row=conn.execute("""INSERT INTO onliner_publication_attempts(product_id,candidate_id,job_id,actor_id,payload,previous_offer,detail,batch_id,section_id,patch_size)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (pid,item['id'],job['id'],actor,Jsonb(payload),Jsonb(plan['old']),plan['mode'],batch_id,section_id(item),patch_size)).fetchone()
            ids.append(row['id'])
        return ids

def disable_automatic():
    from .store import connect
    with connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        conn.execute("UPDATE onliner_autopilot_settings SET enabled=FALSE,revision=revision+1 WHERE id=1 AND enabled")
        conn.execute("""UPDATE onliner_publication_attempts SET state='blocked',
            detail='Автоматическая публикация отключена; требуется ручное подтверждение',
            updated_at=now() WHERE state='queued' AND autopilot_revision IS NOT NULL""")

def cancel_queued(actor):
    from . import store
    if actor not in store.approval_ids():raise ValueError('Нет доступа.')
    with store.connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        return conn.execute("UPDATE onliner_publication_attempts SET state='blocked',detail='Отменено администратором до отправки',updated_at=now() WHERE state='queued'").rowcount

def state_counts():
    from .store import connect
    with connect() as conn:
        return {r['state']:r['n'] for r in conn.execute('SELECT state,count(*) AS n FROM onliner_publication_attempts GROUP BY state').fetchall()}

def recent():
    from .store import connect
    with connect() as conn:
        return conn.execute('SELECT * FROM onliner_publication_attempts ORDER BY id DESC LIMIT 15').fetchall()

def finish(rid,state,detail,import_id=None):
    from .store import connect
    with connect() as conn:
        if state=='uncertain':
            conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        conn.execute('UPDATE onliner_publication_attempts SET state=%s,detail=%s,import_id=%s,updated_at=now() WHERE id=%s',
                     (state,str(detail)[:500],import_id,rid))
        if state=='uncertain':
            # Unknown outcome must not permit more unattended submissions.
            conn.execute("""UPDATE onliner_publication_attempts SET state='blocked',
                detail='Автопилот остановлен: неопределённый результат отправки',updated_at=now()
                WHERE state='queued' AND autopilot_revision IS NOT NULL""")

def recover_interrupted():
    from .store import connect
    with connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        conn.execute("""UPDATE onliner_publication_attempts SET state='queued',
            detail='Worker перезапущен до PATCH; повторная проверка',updated_at=now()
            WHERE state='checking' AND autopilot_revision IS NULL AND import_id IS NULL""")
        conn.execute("UPDATE onliner_publication_attempts SET state='blocked',detail='Worker restarted before PATCH' WHERE state='checking'")
        conn.execute("""UPDATE onliner_publication_attempts SET state='uncertain',
            detail='Worker restarted during attempt; verify manually, no retry',updated_at=now()
            WHERE state='sending'""")
        if conn.execute("SELECT 1 FROM onliner_publication_attempts WHERE state='uncertain' LIMIT 1").fetchone():
            conn.execute("""UPDATE onliner_publication_attempts SET state='blocked',
                detail='Автопилот остановлен: неопределённый результат предыдущей отправки',updated_at=now()
                WHERE state='queued' AND autopilot_revision IS NOT NULL""")

def explicit_purchase_tax(offer):
    return (str(offer.get('tax_status') or '').strip().lower() in ('with_vat','without_vat')
            or str(offer.get('supplier_name') or '').strip().casefold() in ('shop.a1.by','shop.mts.by')
            or pricing.positive(offer.get('price_with_vat')) is not None)

def verify_purchase(item, payload=None, *, strict_tax=False):
    if used_item(item):raise ValueError("ASIS/ASSISST: закупка не подтверждена. Нужна новая сверка.")
    from .store import connect
    from .learning import load_rules
    from .store import learned_colors
    from price_history import get_bsb_usd_sale_rate
    lookup=item['catalog_lookup']; p=item['pricing']
    from .retail_stock import require_snapshot
    require_snapshot(p)
    rate=get_bsb_usd_sale_rate()
    rules,_=load_rules(learned_colors())
    proof=p.get('manufacturer_proof')
    fact_registry=None
    if p.get('verification')=='manufacturer_facts' or proof:
        from . import fact_procurement as fp
        from manufacturer_facts import Facts,load
        if not proof or not fp.enabled():raise ValueError('Техническое подтверждение отключено или отсутствует. Нужна новая сверка.')
        try:fact_registry=Facts(load(connect=connect))
        except Exception as exc:raise ValueError('Не удалось перечитать технические факты. Закупка не подтверждена.') from exc
    with connect() as conn:
        rows=conn.execute("""SELECT o.original_name,o.supplier_id,o.price,o.price_with_vat,o.currency,
            o.tax_status,o.condition_tags,s.name AS supplier_name,s.delivery_workdays,
            CASE WHEN lower(trim(s.name)) IN ('shop.a1.by','shop.mts.by') THEN to_jsonb(o)->>'source_url' END AS source_url
            FROM offers o JOIN suppliers s ON s.id=o.supplier_id
            WHERE o.supplier_id=%s AND o.original_name=%s
            AND o.updated_at >= now()-s.validity_hours*INTERVAL '1 hour'""",
            (p['supplier_id'],p['original_name'])).fetchall()
    for offer in rows:
        if strict_tax and not explicit_purchase_tax(offer):continue
        if set(offer.get('condition_tags') or ()) & {'used','refurbished','activated','as_is'}:continue
        if fact_registry is not None:
            target=dict(model=item['model'],color=item['color'],category=item['category'],lookup=lookup)
            current=fp.verify(target,offer,fact_registry)
            if not current or current!=proof:continue
        elif pricing.offer_mismatch(offer,item['model'],item['color'],item['category'],lookup,learned=rules):continue
        purchase=pricing.purchase(offer,rate)
        if purchase:
            q=pricing.quote(purchase,lookup['section_id'],rate)
            if q and q['cost_byn']==p['cost_byn'] and q['recommended_byn']==p['recommended_byn']:
                # No loss at the approved price after the modeled commissions.
                price=final_price(item)
                promo=Decimal(str((payload or {}).get('pricePromo','0.00')))
                if promo>0:price=min(price,promo)
                if margin_valid(item,price):
                    from .retail_stock import require_live
                    require_live(offer,p)
                    return
    raise ValueError('Закупка изменилась, устарела или итоговая цена ниже себестоимости с комиссиями. Нужна новая сверка.')

def margin_valid(item,price):
    try:
        p=item['pricing'];cost=Decimal(str(p['cost_byn']))
        tariff,cap=pricing.TARIFFS[section_id(item)]
        commission=price*Decimal(tariff)/100
        if cap:commission=min(commission,Decimal(cap))
        return price.is_finite() and cost.is_finite() and price>0 and cost>0 and price-commission-price*pricing.ACQUIRING>=cost
    except (ValueError,TypeError,KeyError,ArithmeticError):return False

def check_absent(items,payload):
    if not items or not all(isinstance(x,dict) and str(x.get('productId') or '').isdigit() for x in items):
        raise ValueError('Не удалось надежно проверить полный действующий прайс.')
    if any(str(x['productId'])==str(payload['productId']) or str(x.get('id'))==payload['id'] for x in items):
        raise ValueError('Товар или идентификатор предложения уже есть в прайсе. Замена запрещена.')

def checked_json(session,method,url,**kwargs):
    """Retry only read-only GET and the OAuth token request; never publication PATCH."""
    safe=method=='GET' or (method=='POST' and url==exporter.TOKEN_URL)
    delays=(5,15,30) if safe else ()
    for attempt in range(len(delays)+1):
        try:
            response=session.request(method,url,timeout=(10,60),**kwargs)
        except requests.RequestException as exc:
            detail=f'{method}: ошибка сети ({type(exc).__name__})'
            transient=isinstance(exc,(requests.Timeout,requests.ConnectionError)) and not isinstance(exc,requests.exceptions.SSLError)
        else:
            if response.ok:
                try:
                    return response.json()
                except ValueError:
                    raise ValueError(f'{method}: API вернул не JSON') from None
            detail=f'{method}: HTTP {response.status_code}'
            transient=response.status_code in (502,503,504)
        if not transient or attempt>=len(delays):
            raise ValueError(detail) from None
        delay=delays[attempt]
        log.warning('Onliner preliminary request: %s; retry %s/%s in %ss',detail,attempt+1,len(delays),delay)
        time.sleep(delay)

def read_positions(session,section=None):
    path='/positions' if section is None else f'/sections/{int(section)}/positions'
    result=checked_json(session,'GET',exporter.API_BASE+path)
    if isinstance(result,list):return result
    if isinstance(result,dict):
        for key in ('positions','items','data'):
            if isinstance(result.get(key),list):return result[key]
    raise ValueError('GET /positions: неизвестная структура ответа')

def authorize(session):
    # Same form-encoded OAuth request as the proven standalone script.
    token=checked_json(session,'POST',exporter.TOKEN_URL,
        auth=(os.environ['ONLINER_CLIENT_ID'].strip(),os.environ['ONLINER_CLIENT_SECRET'].strip()),
        data={'grant_type':'client_credentials'},
        headers={'Accept':'application/json','Content-Type':'application/x-www-form-urlencoded'})
    if not isinstance(token,dict) or not isinstance(token.get('access_token'),str) or not token['access_token']:
        raise ValueError('OAuth не вернул токен.')
    session.headers.update({'Authorization':'Bearer '+token['access_token'],'Accept':'application/json'})

# Only documented writable position fields may be replayed. Unknown fields
# are deliberately rejected rather than silently dropping shop settings.
WRITABLE=set(PROFILE)|{'productId','id','category','vendor','model','article','price',
    'increasedMinipayInstallment','maxMinipayInstallment','creditForNationalGoods',
    'shopInstallmentTerms','courierDeliveryPrices'}
REQUIRED=set(PROFILE)-{'pricePromo'} | {'productId','id','category','vendor','model','article','price'}

def offer_plan(whole,section,payload):
    pid=str(payload['productId'])
    if not whole:raise ValueError('Не удалось подтвердить полный прайс.')
    for rows in (whole,section):
        if not isinstance(rows,list) or not all(isinstance(x,dict) and str(x.get('productId') or '').isdigit() for x in rows):
            raise ValueError('Неполный или неизвестный формат действующего прайса.')
    a=[x for x in whole if str(x['productId'])==pid]
    b=[x for x in section if str(x['productId'])==pid]
    if a!=b:raise ValueError('Весь прайс и раздел расходятся по productId '+pid)
    if len(a)>1:raise ValueError('Несколько предложений одного productId; ручное обновление в кабинете.')
    if not a:
        if any(str(x.get('id'))==payload['id'] for x in whole+section):
            raise ValueError('ID предложения уже используется другим товаром.')
        return {'mode':'new','old':None}
    old=a[0]
    if str(old.get('vendor') or '').casefold()!=str(payload.get('vendor') or '').casefold():raise ValueError('Производитель действующего предложения не совпадает.')
    if not REQUIRED.issubset(old) or set(old)-WRITABLE:
        raise ValueError('Экспорт не содержит полный набор полей для безопасного обновления.')
    if not str(old.get('id') or '') or str(old.get('currency')).upper()!='BYN':
        raise ValueError('Не подтверждены ID предложения или валюта.')
    if any(str(x.get('id'))==str(old['id']) and str(x['productId'])!=pid for x in whole+section):
        raise ValueError('ID предложения используется другим товаром.')
    try:
        regular=Decimal(str(old['price']))
        promo=Decimal(str(old.get('pricePromo') or '0'))
        if not regular.is_finite() or not promo.is_finite() or regular<=0 or promo<0:raise ValueError()
    except (ValueError,TypeError,ArithmeticError):raise ValueError('Не удалось прочитать действующие цены.')
    if promo>0 and Decimal(payload['pricePromo'])==0:
        raise ValueError('Отключение действующей промоцены через API пока не подтверждено.')
    mode='same' if regular==Decimal(payload['price']) and promo==Decimal(payload['pricePromo']) else 'update'
    return {'mode':mode,'old':old}

def preview_plans(items,discounts):
    # Read-only. One pair of exports for the complete batch.
    with requests.Session() as session:
        authorize(session)
        whole=read_positions(session)
        sections={};plans={}
        for x in items:
            sid=section_id(x)
            if sid not in sections:sections[sid]=read_positions(session,sid)
            plan=offer_plan(whole,sections[sid],build_payload(x,discounts))
            ensure_intent(x,plan);plans[str(x['id'])]=plan
        return plans

def plan_line(payload,plan):
    old=plan['old']
    if old is None:return f"🆕 Добавить: {payload['price']} BYN; промо {payload['pricePromo']}"
    tag='➖ Без изменений' if plan['mode']=='same' else '🔄 Заменить цены'
    return f"{tag}: {old['price']} → {payload['price']} BYN; промо {old.get('pricePromo') or '0.00'} → {payload['pricePromo']}"

def status_code(result):
    if not isinstance(result,dict):return 'UNKNOWN'
    return str(result.get('status_code') or result.get('status') or 'UNKNOWN').upper()

def position_differences(items,payload):
    matches=[p for p in items if isinstance(p,dict) and str(p.get('productId'))==str(payload['productId'])]
    if len(matches)!=1:return [f'productId: найдено строк {len(matches)}, ожидалась одна']
    p=matches[0]
    differences=[]
    if str(p.get('id'))!=str(payload['id']):differences.append('id предложения отличается')
    try:
        if Decimal(str(p.get('price')).replace(' ','').replace(',','.'))!=Decimal(payload['price']):
            differences.append('цена отличается')
    except (ValueError,TypeError,ArithmeticError):differences.append('цена отсутствует или некорректна')
    if str(p.get('currency') or '').strip().upper()!='BYN':differences.append('валюта не подтверждена')
    if Decimal(str(payload.get('pricePromo','0.00')))>0:
        try:
            if Decimal(str(p.get('pricePromo')).replace(',','.'))!=Decimal(payload['pricePromo']):differences.append('промоцена отличается')
        except (ValueError,TypeError,ArithmeticError):differences.append('промоцена не подтверждена')
    stock=p.get('inStock')
    if stock is not True and str(stock).strip().lower() not in ('да','true','1'):
        differences.append('наличие не подтверждено')
    return differences

def position_verified(items,payload):
    return not position_differences(items,payload)

def verify_export(session,payload,sid=181):
    # Section export may omit a recently imported offer. Check the full
    # export too, but never treat absence or conflicting values as success.
    section=read_positions(session,sid)
    differences=position_differences(section,payload)
    if not differences:return []
    whole=read_positions(session)
    other=position_differences(whole,payload)
    if not other:return []
    return ['раздел: '+ '; '.join(differences),'весь прайс: '+ '; '.join(other)]

def update_outcomes(outcomes):
    """Commit per-product outcomes together, even though one import UUID is shared."""
    from .store import connect
    with connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        for rid,state,detail,iid in outcomes:
            conn.execute("""UPDATE onliner_publication_attempts SET state=%s,detail=%s,import_id=%s,updated_at=now()
                WHERE id=%s AND state IN ('checking','sending','accepted','review_required')""",
                (state,str(detail)[:500],iid,rid))

def claim_import_poll():
    from .store import connect
    with connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        row=conn.execute("""SELECT import_id FROM onliner_publication_attempts
            WHERE state IN ('accepted','review_required') AND import_id IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM onliner_publication_attempts newer WHERE newer.product_id=onliner_publication_attempts.product_id
                    AND newer.id>onliner_publication_attempts.id AND newer.state<>'blocked')
              AND updated_at < now()-CASE WHEN state='review_required' THEN interval '10 minutes' ELSE interval '10 seconds' END
            ORDER BY CASE WHEN state='accepted' THEN 0 ELSE 1 END,updated_at LIMIT 1""").fetchone()
        if not row:return []
        return conn.execute("""UPDATE onliner_publication_attempts SET updated_at=now()
            WHERE import_id=%s AND state IN ('accepted','review_required')
              AND NOT EXISTS (SELECT 1 FROM onliner_publication_attempts newer WHERE newer.product_id=onliner_publication_attempts.product_id
                    AND newer.id>onliner_publication_attempts.id AND newer.state<>'blocked')
            RETURNING *""",(row['import_id'],)).fetchall()

def verify_many(session,rows):
    """Check all submitted IDs using one full export and cached section fallbacks."""
    whole=read_positions(session)
    sections={};result={}
    for row in rows:
        payload=row['sent_payload'] or row['payload'];sid=row.get('section_id',181)
        differences=position_differences(whole,payload)
        if differences:
            if sid not in sections:sections[sid]=read_positions(session,sid)
            section_diff=position_differences(sections[sid],payload)
            if not section_diff:differences=[]
            else:differences=['весь прайс: '+'; '.join(differences),'раздел: '+'; '.join(section_diff)]
        result[row['id']]=differences
    return result

def import_outcome(code,diff):
    if not diff:
        return 'verified',code+'; цена и наличие подтверждены в API'
    # Both exports independently matched product, offer, currency and prices.
    # Availability is a separate warning, not a failed publication.
    if code=='STATUS_OK' and set(diff)=={
        'весь прайс: наличие не подтверждено',
        'раздел: наличие не подтверждено',
    }:
        return 'verified',code+'; опубликовано, цены подтверждены; наличие требует проверки'
    return ('review_required' if code=='STATUS_OK' else 'import_error',
            code+'; '+'; '.join(diff)+'; повтор запрещён')

def poll_one():
    """One read-only status/report request per import, with individual verification."""
    from .store import connect
    from psycopg.types.json import Jsonb
    rows=claim_import_poll()
    if not rows:return False
    iid=rows[0]['import_id']
    try:
        with requests.Session() as session:
            authorize(session)
            base=exporter.API_BASE+'/pricelists/'+str(UUID(iid))
            code=status_code(checked_json(session,'GET',base+'/status'))
            if code not in ('STATUS_OK','STATUS_PROCESS_ERROR','STATUS_ERROR','STATUS_FAILED'):
                detail=code if code in ('STATUS_WAITING','STATUS_PROCESSING') else 'Неизвестный статус импорта; продолжаю проверку'
                update_outcomes([(r['id'],r['state'],detail,iid) for r in rows])
                return True
            report=checked_json(session,'GET',base+'/report')
            with connect() as conn:
                # The shared report is stored once to avoid multiplying DB space.
                conn.execute('UPDATE onliner_publication_attempts SET import_report=%s WHERE id=(SELECT min(id) FROM onliner_publication_attempts WHERE import_id=%s)',(Jsonb(report),iid))
            differences=verify_many(session,rows)
            outcomes=[]
            for row in rows:
                diff=differences[row['id']]
                state,detail=import_outcome(code,diff)
                outcomes.append((row['id'],state,detail,iid))
            update_outcomes(outcomes)
    except Exception as exc:
        # Never repeat a PATCH when a status/export request was inconclusive.
        detail=str(exc) if type(exc) is ValueError else type(exc).__name__
        update_outcomes([(r['id'],r['state'],'Проверка импорта: '+detail,iid) for r in rows])
    return True

def update_stage(rid,detail):
    from .store import connect
    with connect() as conn:
        conn.execute("UPDATE onliner_publication_attempts SET detail=%s,updated_at=now() WHERE id=%s AND state='checking'",(detail,rid))

def batch_limit():
    try:return max(1,min(50,int(os.getenv('ONLINER_PATCH_BATCH_SIZE','20'))))
    except ValueError:return 20

def queue_health(conn):
    queued=conn.execute("""SELECT count(*) AS n,coalesce(extract(epoch from now()-min(created_at)),0)::int AS age
        FROM onliner_publication_attempts WHERE state='queued'""").fetchone()
    heartbeat=conn.execute("SELECT extract(epoch from now()-updated_at)::int AS age FROM onliner_publication_heartbeat WHERE id=1").fetchone()
    blocker=conn.execute("""SELECT id,state FROM onliner_publication_attempts
        WHERE state IN ('checking','sending','accepted','uncertain')
        ORDER BY CASE WHEN state='uncertain' THEN 0 ELSE 1 END,id LIMIT 1""").fetchone()
    if not queued['n']:return ''
    messages=[]
    if blocker:messages.append('Очередь ожидает завершения #'+str(blocker['id'])+' ('+blocker['state']+').')
    if queued['age']>=120:messages.append('Очередь ожидает более двух минут.')
    if not heartbeat or heartbeat['age']>=120:messages.append('Worker: нет свежего сигнала обработки очереди.')
    return ' '.join(messages)

def claim_batch():
    """Serialize PATCH imports and never merge different user-approved batches."""
    from . import store
    with store.connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        conn.execute("""INSERT INTO onliner_publication_heartbeat(id) VALUES(1)
            ON CONFLICT(id) DO UPDATE SET updated_at=now()""")
        if conn.execute("SELECT 1 FROM onliner_publication_attempts WHERE state IN ('checking','sending','accepted','uncertain') LIMIT 1").fetchone():return []
        first=conn.execute("SELECT * FROM onliner_publication_attempts WHERE state='queued' ORDER BY id LIMIT 1 FOR UPDATE").fetchone()
        if not first:return []
        limit=(first.get('patch_size') or batch_limit()) if publication_mode()=='iphone' and first.get('batch_id') and first.get('autopilot_revision') is None else 1
        ids=[first['id']]
        if limit>1:
            ids=[x['id'] for x in conn.execute("""SELECT id FROM onliner_publication_attempts WHERE state='queued'
                AND batch_id=%s AND job_id=%s AND actor_id=%s AND autopilot_revision IS NULL
                ORDER BY id LIMIT %s FOR UPDATE""",(first['batch_id'],first['job_id'],first['actor_id'],limit)).fetchall()]
        return sorted(conn.execute("""UPDATE onliner_publication_attempts SET state='checking',
            detail='Проверка закупки и карточек пакета',updated_at=now() WHERE id=ANY(%s) RETURNING *""",(ids,)).fetchall(),key=lambda x:x['id'])

def prepare_one(row,session,catalog,whole,sections,job):
    from . import store
    rid=row['id'];payload=row['payload']
    if row.get('autopilot_revision') is not None:raise ValueError('Автоматическая публикация отключена.')
    mode=publication_mode()
    if mode=='off':raise ValueError('Публикация отключена в настройках Worker.')
    with store.connect() as conn:
        ensure_unlocked(conn,row['product_id'])
        if mode=='pilot':
            if os.getenv('ONLINER_PUBLISH_TEST_PRODUCT_ID','').strip()!=row['product_id']:
                raise ValueError('Для массовой отправки нужен ONLINER_PUBLISH_MODE=iphone.')
            if conn.execute("SELECT id FROM onliner_publication_attempts WHERE id<>%s AND state IN ('verified','accepted','sending','review_required','uncertain','import_error') LIMIT 1",(rid,)).fetchone():
                raise ValueError('Пилот уже выполнен.')
    item=store.get_candidate(row['candidate_id'])
    if not job or job['state']!='completed' or job['id']!=row['job_id'] or not payload_matches(item,payload):
        raise ValueError('Сверка или согласованные данные изменились.')
    update_stage(rid,'Проверка закупки и курса БСБ')
    verify_purchase(item,payload)
    update_stage(rid,'Проверка карточки и действующего прайса')
    lookup=item['catalog_lookup'];sid=section_id(item);mid=str(lookup['manufacturer_id'])
    section=catalog.get('/sections').get(str(sid))
    brand=catalog.get(f'/sections/{sid}/manufacturers').get(mid)
    title=catalog.get(f'/sections/{sid}/manufacturers/{mid}/products').get(row['product_id'])
    if not section or brand!=lookup.get('manufacturer_name') or title!=payload['model']:
        raise ValueError('Карточка официального каталога изменилась.')
    if sid not in sections:sections[sid]=read_positions(session,sid)
    payload=dict(payload,category=section)
    plan=offer_plan(whole,sections[sid],payload)
    ensure_intent(item,plan)
    if plan['old']!=row['previous_offer']:
        raise ValueError('Действующее предложение изменилось после подтверждения.')
    if plan['mode']=='same':return None
    if plan['mode']=='update':payload=dict(plan['old'],price=payload['price'],pricePromo=payload['pricePromo'])
    return payload

def mark_sending(prepared):
    """Atomically revalidate locks and prices immediately before the single PATCH."""
    from . import store
    from psycopg.types.json import Jsonb
    send=[]
    with store.connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        for row,payload in prepared:
            rid=row['id']
            try:
                ensure_unlocked(conn,row['product_id'])
                current=conn.execute('SELECT state FROM onliner_publication_attempts WHERE id=%s',(rid,)).fetchone()
                fresh=conn.execute('SELECT * FROM onliner_candidates WHERE id=%s FOR UPDATE',(row['candidate_id'],)).fetchone()
                if not current or current['state']!='checking' or not fresh or not payload_matches(fresh,row['payload']):
                    raise ValueError('Согласованные данные или очередь изменились.')
                ensure_unique(conn,row['job_id'],row['product_id'])
            except (ValueError,TypeError,KeyError,ArithmeticError) as exc:
                conn.execute("UPDATE onliner_publication_attempts SET state='blocked',detail=%s,updated_at=now() WHERE id=%s AND state='checking'",(str(exc)[:500],rid))
                continue
            send.append((row,payload))
        for row,payload in send:
            conn.execute("""UPDATE onliner_publication_attempts SET sent_payload=%s,state='sending',
                detail=%s,updated_at=now() WHERE id=%s""",(Jsonb(payload),f'Отправка пакета: {len(send)} товаров; без автоматического повтора',row['id']))
    return send

def process_one():
    """Send only a previously confirmed batch, in chunks; no automatic retries."""
    from . import store
    rows=claim_batch()
    if not rows:return False
    prepared=[];send=[];network_started=False
    try:
        with requests.Session() as session:
            authorize(session);catalog=cat.Catalog(session);whole=read_positions(session);sections={}
            job=store.current_job()
            for row in rows:
                try:
                    payload=prepare_one(row,session,catalog,whole,sections,job)
                    if payload is None:finish(row['id'],'verified','Цены уже совпадают; PATCH не требуется')
                    else:prepared.append((row,payload))
                except Exception as exc:
                    detail=str(exc) if type(exc) is ValueError else type(exc).__name__
                    finish(row['id'],'blocked','Проверка до отправки: '+detail)
            send=mark_sending(prepared)
            if not send:return True
            network_started=True
            response=session.patch(exporter.API_BASE+'/pricelists',
                json=[payload for _,payload in send],headers={'Content-Type':'application/json'},timeout=(10,60))
            if response.status_code!=202:raise ValueError('PATCH HTTP '+str(response.status_code)+'; требуется ручная проверка')
            result=response.json()
            raw_id=next((result[k] for k in ('id','uuid','pricelistId','priceListId','taskId') if isinstance(result,dict) and isinstance(result.get(k),str)),None) if isinstance(result,dict) else result
            iid=str(UUID(str(raw_id)))
            update_outcomes([(r['id'],'accepted',f'Пакет из {len(send)} товаров принят; ожидается подтверждение импорта',iid) for r,_ in send])
            log.info('Onliner PATCH accepted: count=%s',len(send))
    except Exception as exc:
        detail=str(exc) if type(exc) is ValueError else type(exc).__name__
        log.warning('Publication package failed: count=%s type=%s',len(rows),type(exc).__name__)
        if network_started:update_outcomes([(r['id'],'uncertain',detail+'; автоматический повтор запрещён',None) for r,_ in send])
        else:update_outcomes([(r['id'],'blocked','Ошибка до отправки: '+detail,None) for r in rows])
    return True

def diagnostic_request(start=False):
    from .store import connect
    with connect() as conn:
        if start:
            conn.execute("""INSERT INTO onliner_api_diagnostic(id,state) VALUES(1,'queued')
                ON CONFLICT(id) DO UPDATE SET state='queued',updated_at=now(),result=NULL
                WHERE onliner_api_diagnostic.state NOT IN ('queued','running')
                   OR onliner_api_diagnostic.updated_at<now()-interval '10 minutes'""")
        row=conn.execute("SELECT state,result,updated_at::text AS updated_at FROM onliner_api_diagnostic WHERE id=1").fetchone()
        return dict(row) if row else {'state':'idle'}

def diagnostic_one():
    from .store import connect
    from psycopg.types.json import Jsonb
    with connect() as conn:
        row=conn.execute("""UPDATE onliner_api_diagnostic SET state='running',updated_at=now()
            WHERE id=1 AND state='queued' RETURNING updated_at""").fetchone()
    if not row:return False
    results=[]
    for i in range(3):
        with requests.Session() as session:
            started=time.monotonic()
            try:
                # Single request per sample, so retries cannot mask intermittent failures.
                response=session.post(exporter.TOKEN_URL,
                    auth=(os.environ['ONLINER_CLIENT_ID'].strip(),os.environ['ONLINER_CLIENT_SECRET'].strip()),
                    data={'grant_type':'client_credentials'},
                    headers={'Accept':'application/json','Content-Type':'application/x-www-form-urlencoded'},timeout=(10,60))
                response.raise_for_status()
                token=response.json()['access_token']
                if not isinstance(token,str) or not token:raise ValueError()
                results.append(dict(stage=f'OAuth #{i+1}',ok=True,seconds=round(time.monotonic()-started,2)))
            except Exception as exc:
                results.append(dict(stage=f'OAuth #{i+1}',ok=False,seconds=round(time.monotonic()-started,2),error=type(exc).__name__,http=getattr(getattr(exc,'response',None),'status_code',None)))
                continue
            started=time.monotonic()
            try:
                response=session.get(exporter.API_BASE+'/positions',headers={'Authorization':'Bearer '+token,'Accept':'application/json'},timeout=(10,60))
                response.raise_for_status()
                data=response.json()
                if not isinstance(data,(list,dict)):raise ValueError()
                results.append(dict(stage=f'GET прайс #{i+1}',ok=True,seconds=round(time.monotonic()-started,2)))
            except Exception as exc:
                results.append(dict(stage=f'GET прайс #{i+1}',ok=False,seconds=round(time.monotonic()-started,2),error=type(exc).__name__,http=getattr(getattr(exc,'response',None),'status_code',None)))
    with connect() as conn:
        conn.execute("""UPDATE onliner_api_diagnostic SET state='done',result=%s,updated_at=now()
            WHERE id=1 AND state='running' AND updated_at=%s""",(Jsonb(results),row['updated_at']))
    return True
