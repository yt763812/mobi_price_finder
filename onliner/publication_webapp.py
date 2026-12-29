"""Authenticated catalog publication Mini App; writes only to the existing queue."""
import secrets
import hashlib
import json
import threading
import time
from collections import OrderedDict,Counter
from stock_quantity import stock_quantity_text
from decimal import Decimal
from uuid import UUID,uuid4
import requests
from . import store,publication as pub,promo,competitor,brand_profiles
from .publication_draft import final_price,parse_price
from .procurement_diagnostics import view as procurement_view

MAX_BATCH=200
TTL=300
PAGE=50
_previews=OrderedDict()
_lock=threading.Lock()
_slots=threading.BoundedSemaphore(2)

def require(actor):
    if type(actor) is not int or actor not in store.approval_ids() or actor not in store.launch_ids():
        raise PermissionError('Доступ только согласующим администраторам Onlíner.')

def integer(x,lo,hi):
    if type(x) is not int or not lo<=x<=hi:raise ValueError('Некорректный параметр.')
    return x

def ids(value):
    if not isinstance(value,list) or not 1<=len(value)<=MAX_BATCH:raise ValueError(f'Выбери от 1 до {MAX_BATCH} позиций.')
    out=[integer(x,1,2**53-1) for x in value]
    if len(set(out))!=len(out):raise ValueError('Повтор позиции.')
    return sorted(out)

def batch_uuid(value):
    try:return str(UUID(str(value)))
    except (ValueError,TypeError,AttributeError):raise ValueError('Некорректный номер партии.') from None

def number(x):return str(x) if x is not None else None

def competitor_view(item):
    c=(item.get('pricing') or {}).get('competitor') or {}
    if not isinstance(c,dict) or str(c.get('shop_id'))!=competitor.SHOP_ID:
        return dict(status='not_checked',price=None,promo=None,checked_at=None)
    def positive(value):
        try:
            n=Decimal(str(value))
            return str(n.quantize(Decimal('.01'))) if n.is_finite() and n>0 else None
        except (ValueError,TypeError,ArithmeticError):return None
    status=c.get('status') or 'not_checked'
    price=positive(c.get('price')) if status=='found' else None
    promo_price=positive(c.get('promo')) if price else None
    if promo_price and Decimal(promo_price)>=Decimal(price):promo_price=None
    if status=='found' and not price:status='unverified'
    return dict(status=status,price=price,promo=promo_price,checked_at=c.get('checked_at'),
                complete=c.get('complete') is True)


def confirmed_pid(item):
    lookup=item.get('catalog_lookup') or {};pid=str(lookup.get('product_id') or '')
    return pid if pub.publication_item(item) and lookup.get('status')=='exact' and pid.isdigit() and int(pid)>0 else None

def price_editable(item):
    return bool(confirmed_pid(item) and not pub.used_item(item)
        and item.get('status') in ('pending','needs_review','approved')
        and (item.get('pricing') or {}).get('status')=='ok'
        and item.get('publication_state') in (None,'blocked'))

def catalog_presence(item):
    lookup=item.get('catalog_lookup') or {}
    pid=str(lookup.get('product_id') or '')
    if lookup.get('status')=='exact' and pid.isdigit() and int(pid)>0:
        return 'found'
    if lookup.get('status')=='not_found':
        return 'not_found'
    return 'unknown'

def item_view(item,discounts,reason=None):
    p=item.get('pricing') or {};lookup=item.get('catalog_lookup') or {}
    try:price=str(final_price(item))
    except (ValueError,KeyError,TypeError,ArithmeticError):price=None
    q=promo.promo_quote(item,discounts) if p.get('status')=='ok' else {}
    return dict(id=item['id'],model=item['model'],color=item.get('color'),pid=str(lookup.get('product_id') or ''),
                catalog_presence=catalog_presence(item),title=lookup.get('title'),category=item.get('category'),brand=lookup.get('manufacturer_name'),
                intent=lookup.get('publication_intent'),old_price=lookup.get('existing_price'),old_promo=lookup.get('existing_promo'),
                can_profile=bool(confirmed_pid(item) and not pub.is_iphone(item) and lookup.get('publication_intent')=='new' and item.get('publication_state') in (None,'blocked')),
                profile=lookup.get('publication_profile'),suggested_profile=item.get('brand_profile') or brand_profiles.suggested_profile(item),
                profile_scope=pub.profile_scope(item),supplier_updated=item.get('supplier_last_import_at'),
                offer_updated=p.get('offer_updated_at'),cost=number(p.get('cost_byn')),recommended=number(p.get('recommended_byn')),
                price=price,promo=q.get('price'),supplier=p.get('supplier_name'),delivery=p.get('delivery_workdays'),reason=reason,
                stock_quantity=stock_quantity_text(p.get('stock_quantity')),
                retail_review=p.get('retail_review',[]),retail_stock=p.get('retail_stock'),
                procurement=procurement_view(p,lookup),
                competitor=competitor_view(item),locked=bool(item.get('publication_locked')),
                can_lock=bool(confirmed_pid(item)),editable=price_editable(item),
                manager_price=number(item.get('manager_price_byn')),price_fixed=bool(item.get('price_fixed')),publication_state=item.get('publication_state'),publication_detail=item.get('publication_detail'))

def approval_check(item,discounts):
    """Mass approval is for ready candidates only, not the uncertain group."""
    if item.get('status')!='pending' or item.get('review_kind')!='candidate':
        raise ValueError('Требуется индивидуальная проверка в Telegram.')
    if item.get('publication_locked'):raise ValueError('Позиция заблокирована замком.')
    if item.get('publication_state') not in (None,'blocked'):
        raise ValueError('Для товара уже есть отправка.')
    approved=dict(item,status='approved')
    payload=pub.build_payload(approved,discounts)
    if not margin_ok(approved,payload):
        raise ValueError('Цена не проходит проверку себестоимости и комиссий.')
    # Bind approval to the actual visible quote, model, reason, and lookup.
    # Competitor observations are display-only and do not invalidate it.
    basis=[pub.batch_digest([approved],discounts),item.get('reason'),item.get('catalog_lookup')]
    digest=hashlib.sha256(json.dumps(basis,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return digest,payload


def pending_view(item,discounts):
    v=item_view(item,discounts)
    v['review_reason']=item.get('reason')
    try:
        v['approval_digest'],_=approval_check(item,discounts)
    except (ValueError,TypeError,KeyError,ArithmeticError) as exc:
        v['approval_digest']=None;v['reason']=(str((item.get('pricing') or {}).get('reason') or exc))[:300]
    return v


def approve_selected(actor,job_id,entries):
    """Explicit approval only; atomic current-job decisions, no publication."""
    require(actor);job_id=integer(job_id,1,2**53-1)
    if not isinstance(entries,list) or not 1<=len(entries)<=MAX_BATCH:raise ValueError('Выбери от 1 до 200 товаров.')
    if any(not isinstance(x,dict) or set(x)!={'id','digest'} or not isinstance(x['digest'],str) or len(x['digest'])!=64 for x in entries):
        raise ValueError('Некорректное согласование.')
    cids=ids([x['id'] for x in entries]);digests={x['id']:x['digest'] for x in entries}
    with store.connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        job=conn.execute('SELECT id,state FROM onliner_jobs ORDER BY id DESC LIMIT 1').fetchone()
        if not job or job['state']!='completed' or job['id']!=job_id:raise ValueError('Сверка обновилась. Обнови список.')
        rows=conn.execute('SELECT * FROM onliner_candidates WHERE id=ANY(%s) ORDER BY id FOR UPDATE',(cids,)).fetchall()
        if len(rows)!=len(cids) or any(x['last_job_id']!=job_id for x in rows):raise ValueError('Список изменился. Обнови товары.')
        discounts=promo.get_settings(conn);seen=set()
        for row in rows:
            digest,payload=approval_check(row,discounts)
            if digest!=digests[row['id']]:raise ValueError('Данные или цены изменились. Обнови список.')
            pid=str(payload['productId'])
            pub.ensure_unlocked(conn,pid)
            pub.ensure_unique(conn,job_id,pid)
            if pid in seen:raise ValueError('Повтор productId. Проверь товары вручную.')
            seen.add(pid)
            if conn.execute("""SELECT 1 FROM onliner_publication_attempts WHERE product_id=%s AND
                (state IN ('queued','checking','sending','accepted','uncertain') OR (job_id=%s AND state<>'blocked')) LIMIT 1""",(pid,job_id)).fetchone():
                raise ValueError('Для productId '+pid+' уже есть отправка.')
            # Keep the original approval gate for fact-backed purchases.
            pricing=row.get('pricing') or {}
            if pricing.get('manufacturer_proof') or pricing.get('verification')=='manufacturer_facts':
                try:pub.verify_purchase(row,payload)
                except Exception:raise ValueError('Закупка изменилась: '+row['model']+'. Нужна проверка.') from None
        for row in rows:
            conn.execute("UPDATE onliner_candidates SET status='approved',decision_by=%s,decided_at=now() WHERE id=%s",(actor,row['id']))
            conn.execute("INSERT INTO onliner_decisions(candidate_id,actor_id,previous_status,new_status) VALUES (%s,%s,%s,'approved')",(row['id'],actor,row['status']))
    return dict(count=len(rows))


def current_candidate(conn,job_id,cid):
    job_id=integer(job_id,1,2**53-1);cid=integer(cid,1,2**53-1)
    job=conn.execute('SELECT id,state FROM onliner_jobs ORDER BY id DESC LIMIT 1').fetchone()
    if not job or job['state']!='completed' or job['id']!=job_id:
        raise ValueError('Сверка обновилась. Обнови список.')
    row=conn.execute('SELECT * FROM onliner_candidates WHERE id=%s AND last_job_id=%s FOR UPDATE',(cid,job_id)).fetchone()
    if not row or not confirmed_pid(row) or pub.used_item(row):
        raise ValueError('Нет актуальной подтверждённой карточки.')
    return row

def invalidate_previews(job_id,cid):
    with _lock:
        for key,v in list(_previews.items()):
            if v['job']==job_id and cid in v['ids']:_previews.pop(key,None)

def set_lock(actor,job_id,cid,locked):
    require(actor)
    if type(locked) is not bool:raise ValueError('Некорректное состояние замка.')
    with store.connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        row=current_candidate(conn,job_id,cid);pid=confirmed_pid(row)
        if locked:
            conn.execute("""INSERT INTO onliner_publication_locks(product_id,actor_id) VALUES (%s,%s)
                ON CONFLICT(product_id) DO NOTHING""",(pid,actor))
            cancelled=conn.execute("""UPDATE onliner_publication_attempts SET state='blocked',
                detail='Позиция заблокирована администратором до отправки',updated_at=now()
                WHERE product_id=%s AND state='queued'""",(pid,)).rowcount
        else:
            conn.execute('DELETE FROM onliner_publication_locks WHERE product_id=%s',(pid,))
            cancelled=0
        active=conn.execute("""SELECT state FROM onliner_publication_attempts WHERE product_id=%s
            AND state IN ('checking','sending','accepted','uncertain') ORDER BY id DESC LIMIT 1""",(pid,)).fetchone()
    invalidate_previews(job_id,cid)
    return dict(locked=locked,cancelled=cancelled,active=active['state'] if active else None)

def set_price(actor,job_id,cid,value,expected,fixed=None):
    require(actor)
    if value is not None and not isinstance(value,str):raise ValueError('Некорректная цена.')
    if expected is not None and not isinstance(expected,str):raise ValueError('Некорректная исходная цена.')
    price=parse_price(value) if value is not None else None
    if fixed is not None and type(fixed) is not bool:raise ValueError('Некорректная фиксация цены.')
    if fixed and price is None:raise ValueError('Укажи фиксированную цену.')
    with store.connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        row=current_candidate(conn,job_id,cid);pid=confirmed_pid(row)
        if not price_editable(row):raise ValueError('Цена недоступна для изменения.')
        if number(row.get('manager_price_byn'))!=expected:
            raise ValueError('Цена уже изменилась. Обнови список.')
        if conn.execute("""SELECT 1 FROM onliner_publication_attempts WHERE product_id=%s AND
            (state IN ('queued','checking','sending','accepted','uncertain') OR (job_id=%s AND state<>'blocked')) LIMIT 1""",(pid,job_id)).fetchone():
            raise ValueError('Для товара уже есть отправка. Сначала останови неотправленную позицию замком.')
        keep_fixed=bool(row.get('price_fixed')) if fixed is None and price is not None else bool(fixed)
        if keep_fixed and price is None:raise ValueError('Укажи фиксированную цену.')
        pub.ensure_unique(conn,job_id,pid)
        changed=dict(row,status='approved',manager_price_byn=price)
        payload=pub.build_payload(changed,promo.get_settings(conn),quote_only=True)
        if not margin_ok(changed,payload):raise ValueError('Итоговая цена ниже закупки с комиссиями.')
        if keep_fixed:
            conn.execute("""INSERT INTO onliner_fixed_prices(product_id,price,actor_id) VALUES (%s,%s,%s)
                ON CONFLICT(product_id) DO UPDATE SET price=EXCLUDED.price,actor_id=EXCLUDED.actor_id,updated_at=now()""",(pid,price,actor))
        else:
            conn.execute('DELETE FROM onliner_fixed_prices WHERE product_id=%s',(pid,))
        conn.execute("""INSERT INTO onliner_fixed_price_log(product_id,old_price,new_price,fixed,actor_id)
            VALUES (%s,%s,%s,%s,%s)""",(pid,row.get('manager_price_byn'),price,keep_fixed,actor))
        conn.execute("""UPDATE onliner_candidates SET manager_price_byn=%s,manager_price_by=%s,manager_price_at=now(),price_fixed=%s
            WHERE id=%s""",(price,actor,keep_fixed,cid))
    invalidate_previews(job_id,cid)
    return dict(price=payload['price'],manager_price=number(price),price_fixed=keep_fixed,promo=payload['pricePromo'])

def set_profile(actor,job_id,cid,value,targets=None):
    """Save confirmed per-product profiles; brand/supplier templates only suggest data."""
    from psycopg.types.json import Jsonb
    require(actor);profile=pub.clean_profile(value);cid=integer(cid,1,2**53-1)
    cids=ids(targets) if targets is not None else [cid]
    if cid not in cids:raise ValueError('Исходная карточка должна входить в список.')
    with store.connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        rows=[current_candidate(conn,job_id,x) for x in cids]
        anchor=next(x for x in rows if x['id']==cid)
        scope=pub.profile_scope(anchor)
        if len(rows)>1 and not scope:raise ValueError('Не подтверждены бренд, раздел и поставщик.')
        for row in rows:
            pid=confirmed_pid(row);lookup=row['catalog_lookup']
            if pub.is_iphone(row) or lookup.get('publication_intent')!='new':raise ValueError('Реквизиты нужны только для нового товара.')
            pub.ensure_unique(conn,job_id,pid)
            if len(rows)>1 and (pub.profile_scope(row)!=scope or (row.get('pricing') or {}).get('status')!='ok'):
                raise ValueError('Товары должны относиться к одному бренду, разделу и поставщику.')
            if len(rows)>1:pub.ensure_unlocked(conn,pid)
            if row['id']!=cid:
                if lookup.get('publication_profile'):raise ValueError('Реквизиты одного товара уже заполнены. Обнови список.')
            if conn.execute("""SELECT 1 FROM onliner_publication_attempts WHERE product_id=%s AND
                (state IN ('queued','checking','sending','accepted','uncertain') OR (job_id=%s AND state<>'blocked')) LIMIT 1""",(pid,job_id)).fetchone():
                raise ValueError('Для товара уже есть отправка.')
            conn.execute("""INSERT INTO onliner_publication_profiles(product_id,section_id,manufacturer_id,profile,actor_id,supplier_id)
                VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(product_id) DO UPDATE SET section_id=EXCLUDED.section_id,
                manufacturer_id=EXCLUDED.manufacturer_id,profile=EXCLUDED.profile,actor_id=EXCLUDED.actor_id,supplier_id=EXCLUDED.supplier_id""",
                (pid,str(lookup['section_id']),str(lookup['manufacturer_id']),Jsonb(profile),actor,str((row.get('pricing') or {}).get('supplier_id') or '') or None))
            conn.execute('UPDATE onliner_candidates SET catalog_lookup=%s WHERE id=%s',(Jsonb(dict(lookup,publication_profile=profile)),row['id']))
        if scope:
            conn.execute("""INSERT INTO onliner_publication_brand_profiles(section_id,manufacturer_id,supplier_id,profile,actor_id)
                VALUES (%s,%s,%s,%s,%s) ON CONFLICT(section_id,manufacturer_id,supplier_id) DO UPDATE SET
                profile=EXCLUDED.profile,actor_id=EXCLUDED.actor_id""",(*scope,Jsonb(profile),actor))
    for target in cids:invalidate_previews(job_id,target)
    return dict(saved=True,count=len(cids))

def launch_sync(actor):
    require(actor)
    job,created=store.enqueue(actor)
    return dict(job_id=job,created=created)

def snapshot(actor):
    require(actor);s=pub.publication_snapshot();discounts=promo.get_settings();job=s['job']
    return dict(job=dict(id=job['id'],state=job['state'],stage=job.get('stage')) if job else None,
                eligible=[item_view(x,discounts) for x in s['eligible']],
                excluded=[item_view(x,discounts,reason) for x,reason in s['excluded']],
                pending=s['pending'],pending_items=[pending_view(x,discounts) for x in s.get('pending_items',[])],approved=s['approved'],other_approved=s['other_approved'],max_batch=MAX_BATCH)

def competitor_page(actor,job_id,cids):
    """Reuse the chat's bounded shared public API lookup and sync-scoped cache."""
    require(actor);job_id=integer(job_id,1,2**53-1);cids=ids(cids)
    if len(cids)>30:raise ValueError('Не более 30 позиций за проверку.')
    s=pub.publication_snapshot();job=s['job']
    if not job or job['state']!='completed' or job['id']!=job_id:
        raise ValueError('Сверка обновилась. Обнови список.')
    lookup={x['id']:x for x in s['eligible']}
    lookup.update({x['id']:x for x,_ in s['excluded']})
    lookup.update({x['id']:x for x in s.get('pending_items',[])})
    if any(cid not in lookup for cid in cids):raise ValueError('Состав предложений изменился. Обнови список.')
    items=[lookup[cid] for cid in cids]
    competitor.page_prices(items,max_seconds=15)
    # Re-read DB: a parallel chat lookup may have populated the cache.
    current=pub.publication_snapshot()
    if not current['job'] or current['job']['state']!='completed' or current['job']['id']!=job_id:
        raise ValueError('Сверка обновилась. Обнови список.')
    refreshed={x['id']:x for x in current['eligible']}
    refreshed.update({x['id']:x for x,_ in current['excluded']})
    refreshed.update({x['id']:x for x in current.get('pending_items',[])})
    return dict(job_id=job_id,rows=[dict(id=cid,competitor=competitor_view(refreshed[cid])) for cid in cids if cid in refreshed])


def remember(actor,job,cids,digest,plans):
    key=secrets.token_urlsafe(32);now=time.monotonic()
    with _lock:
        for old,v in list(_previews.items()):
            if v['expires']<=now or v['actor']==actor:_previews.pop(old,None)
        _previews[key]=dict(actor=actor,job=job,ids=cids,digest=digest,plans=plans,expires=now+TTL)
        while len(_previews)>32:_previews.popitem(last=False)
    return key

def consume(actor,token):
    if not isinstance(token,str) or len(token)>100:raise ValueError('Некорректное подтверждение.')
    with _lock:
        v=_previews.get(token)
        if not v or v['actor']!=actor or v['expires']<=time.monotonic():raise ValueError('Предпросмотр устарел. Повтори проверку.')
        _previews.pop(token)
    return v

def margin_ok(item,payload):
    try:
        p=item['pricing'];price=Decimal(payload['price']);discount=Decimal(payload['pricePromo'])
        if discount>0:price=min(price,discount)
        return pub.margin_valid(item,price)
    except (KeyError,TypeError,ValueError,ArithmeticError):return False

def preview(actor,job_id,cids):
    require(actor);job_id=integer(job_id,1,2**53-1);cids=ids(cids)
    if not _slots.acquire(blocking=False):raise ValueError('Другая проверка уже выполняется.')
    try:
        s=pub.publication_snapshot();job=s['job']
        if not job or job['state']!='completed' or job['id']!=job_id:raise ValueError('Сверка обновилась. Обнови список.')
        lookup={x['id']:x for x in s['eligible']}
        if any(cid not in lookup for cid in cids):raise ValueError('Состав согласованных предложений изменился. Обнови список.')
        items=[lookup[cid] for cid in cids];discounts=promo.get_settings()
        counts=Counter(str(x['catalog_lookup']['product_id']) for x in items)
        plans={};send=[];rows=[]
        with requests.Session() as session:
            pub.authorize(session);whole=pub.read_positions(session);sections={}
            for item in items:
                v=item_view(item,discounts)
                try:
                    if counts[v['pid']]>1:raise ValueError('Повтор productId в партии.')
                    payload=pub.build_payload(item,discounts);sid=pub.section_id(item)
                    if sid not in sections:sections[sid]=pub.read_positions(session,sid)
                    plan=pub.offer_plan(whole,sections[sid],payload);pub.ensure_intent(item,plan);old=plan['old']
                    if plan['mode']=='new':v['profile']=pub.new_profile(item)
                    v.update(mode=plan['mode'],old_price=number(old['price']) if old else None,old_promo=number(old.get('pricePromo') or '0.00') if old else None,promo=payload['pricePromo'])
                    if plan['mode']!='same':
                        if not margin_ok(item,payload):raise ValueError('Цена не проходит проверку себестоимости и комиссий.')
                        plans[str(item['id'])]=plan;send.append(item)
                except (ValueError,KeyError,TypeError,ArithmeticError) as exc:v.update(mode='blocked',reason=str(exc)[:300])
                rows.append(v)
        token=remember(actor,job_id,[x['id'] for x in send],pub.batch_digest(send,discounts,plans),plans) if send else None
        return dict(job_id=job_id,rows=rows,token=token,count=len(send),ttl=TTL,profile=pub.PROFILE if any(r['mode']=='new' and pub.is_iphone(x) for r,x in zip(rows,items)) else None)
    finally:_slots.release()

def confirm(actor,token,patch_size=None):
    require(actor);v=consume(actor,token);batch=str(uuid4())
    attempts=pub.enqueue_many(v['ids'],actor,v['digest'],v['plans'],batch_id=batch,patch_size=patch_size)
    return dict(batch_id=batch,count=len(attempts),attempt_ids=attempts)

def journal(actor,batch=None,offset=0,search=""):
    require(actor);offset=integer(offset,0,100000)
    if not isinstance(search,str) or len(search)>200 or "\x00" in search:
        raise ValueError("Некорректный запрос поиска.")
    search=search.strip()
    if batch is not None:batch=batch_uuid(batch)
    with store.connect() as conn:
        batches=conn.execute("""SELECT batch_id,min(created_at) AS created_at,min(job_id) AS job_id,
            min(actor_id) AS actor_id,count(*) AS total,count(*) FILTER(WHERE state IN ('queued','checking')) AS queued
            FROM onliner_publication_attempts WHERE batch_id IS NOT NULL GROUP BY batch_id ORDER BY min(created_at) DESC LIMIT 40""").fetchall()
        where=' WHERE batch_id=%s' if batch else '';params=(batch,) if batch else ()
        totals=conn.execute('SELECT state,count(*) AS n FROM onliner_publication_attempts'+where+' GROUP BY state',params).fetchall()
        # Search only the historical rows, not batch progress or cancellation scope.
        row_where,row_params=where,params
        if search:
            row_where+=(' AND ' if where else ' WHERE ')+"""strpos(lower(concat_ws(' ',payload->>'vendor',payload->>'model',product_id,id::text)),lower(%s))>0"""
            row_params=(*params,search)
            match_count=conn.execute('SELECT count(*) AS n FROM onliner_publication_attempts'+row_where,row_params).fetchone()['n']
        else:
            match_count=sum(r['n'] for r in totals)
        active=current_progress(conn,batch)
        health=pub.queue_health(conn)
        rows=conn.execute("""SELECT id,batch_id,product_id,job_id,actor_id,state,detail,import_id,created_at,updated_at,
            payload->>'model' AS title,payload->>'price' AS price,payload->>'pricePromo' AS promo,previous_offer->>'price' AS old_price
            FROM onliner_publication_attempts"""+row_where+' ORDER BY id DESC LIMIT %s OFFSET %s',(*row_params,PAGE,offset)).fetchall()
        can_cancel=bool(batch and conn.execute("SELECT 1 FROM onliner_publication_attempts WHERE batch_id=%s AND actor_id=%s AND state IN ('queued','checking') LIMIT 1",(batch,actor)).fetchone())
    def view(row):
        return {k:str(v) if isinstance(v,UUID) else v.isoformat() if k in ('created_at','updated_at') and v else v for k,v in row.items()}
    return dict(batch_id=batch,batches=[view(b) for b in batches],states={r['state']:r['n'] for r in totals},rows=[view(r) for r in rows],page=PAGE,match_count=match_count,search=search,can_cancel=can_cancel,active=active,queue_health=health)

def current_progress(conn,batch=None):
    condition=" AND batch_id=%s" if batch else ''
    row=conn.execute("""SELECT state,detail,payload->>'model' AS title,product_id,import_id
        FROM onliner_publication_attempts WHERE state IN ('queued','checking','sending','accepted','uncertain')"""+condition+
        """ ORDER BY CASE state WHEN 'uncertain' THEN 0 WHEN 'accepted' THEN 1 WHEN 'sending' THEN 2
             WHEN 'checking' THEN 3 ELSE 4 END,id LIMIT 1""",(batch,) if batch else ()).fetchone()
    if not row:return None
    data=dict(row)
    data['stage_count']=conn.execute("""SELECT count(*) AS n FROM onliner_publication_attempts
        WHERE state=%s"""+condition,(row['state'],batch) if batch else (row['state'],)).fetchone()['n']
    return data

def progress(actor):
    require(actor)
    with store.connect() as conn:
        row=conn.execute("""SELECT batch_id FROM onliner_publication_attempts WHERE batch_id IS NOT NULL
            GROUP BY batch_id ORDER BY bool_or(state IN ('queued','checking','sending','accepted','uncertain')) DESC,
            max(id) DESC LIMIT 1""").fetchone()
        if not row:return dict(batch_id=None,states={},active=None,items=[])
        batch=str(row['batch_id'])
        totals=conn.execute('SELECT state,count(*) AS n FROM onliner_publication_attempts WHERE batch_id=%s GROUP BY state',(batch,)).fetchall()
        items=conn.execute("""SELECT candidate_id AS id,job_id,state,detail FROM onliner_publication_attempts WHERE batch_id=%s
            ORDER BY id DESC LIMIT 200""",(batch,)).fetchall()
        return dict(batch_id=batch,states={x['state']:x['n'] for x in totals},active=current_progress(conn,batch),items=[dict(x) for x in items])

def cancel(actor,batch):
    require(actor);batch=batch_uuid(batch)
    with store.connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        n=conn.execute("""UPDATE onliner_publication_attempts SET state='blocked',detail='Партия отменена инициатором до отправки',updated_at=now()
            WHERE batch_id=%s AND actor_id=%s AND state IN ('queued','checking')""",(batch,actor)).rowcount
    return dict(cancelled=n)

def dispatch(path,data,uid):
    actor=int(uid);require(actor)
    from . import withdrawal
    if path=='/api/publication/diagnostic':return pub.diagnostic_request(data.get('start') is True)
    if path=='/api/publication/locked':return dict(rows=withdrawal.locked_products())
    if path=='/api/publication/unlock':return withdrawal.unlock(actor,data.get('product_id'))
    if path=='/api/publication/shop':return withdrawal.shop_snapshot()
    if path=='/api/publication/withdraw':return withdrawal.withdraw(actor,data.get('entries'))
    if path=='/api/publication/profile':return set_profile(actor,data.get('job_id'),data.get('id'),data.get('profile'),data.get('targets'))
    if path=='/api/publication/run':return launch_sync(actor)
    if path=='/api/publication/list':return snapshot(actor)
    if path=='/api/publication/lock':return set_lock(actor,data.get('job_id'),data.get('id'),data.get('locked'))
    if path=='/api/publication/price':return set_price(actor,data.get('job_id'),data.get('id'),data.get('price'),data.get('expected'),data.get('fixed'))
    if path=='/api/publication/progress':return progress(actor)
    if path=='/api/publication/approve':return approve_selected(actor,data.get('job_id'),data.get('entries'))
    if path=='/api/publication/competitor':return competitor_page(actor,data.get('job_id'),data.get('ids'))
    if path=='/api/publication/preview':return preview(actor,data.get('job_id'),data.get('ids'))
    if path=='/api/publication/confirm':return confirm(actor,data.get('token'),data.get('patch_size'))
    if path=='/api/publication/journal':return journal(actor,data.get('batch_id'),data.get('offset',0),data.get('search',''))
    if path=='/api/publication/cancel':return cancel(actor,data.get('batch_id'))
    raise ValueError('Неизвестное действие.')


