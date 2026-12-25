"""Learning Mini App: exact-pair human annotations, not automatic product matches."""
import hashlib
import json
from catalog_knowledge import connection, prepare, exists
import catalog_knowledge as knowledge
import learning_analytics as analytics
import review_quality as quality

LABELS={'same_variant','same_model','different_model','uncertain','pending'}
MAX_CASES=120
MAX_ID=9223372036854775807


def integer(value,minimum=1,maximum=MAX_ID):
    if type(value) is not int or not minimum<=value<=maximum:
        raise ValueError('Некорректный идентификатор.')
    return value


def case_key(case,supplier_id):
    # Include the target card and actual literal supplier string, not an
    # inferred alias. Different color, target or supplier => separate review.
    data=[case.get(k) for k in ('scope','pid','target_model_id','target',
                               'target_color','category','supplier','name')]
    data.append(supplier_id)
    return hashlib.sha256(json.dumps(data,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def init(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS product_review_decisions (
        case_key text PRIMARY KEY, label text NOT NULL CHECK(label IN
            ('same_variant','same_model','different_model','uncertain','pending')),
        revision integer NOT NULL CHECK(revision>0), actor_id bigint NOT NULL,
        run_id bigint NOT NULL, snapshot jsonb NOT NULL,
        updated_at timestamptz NOT NULL DEFAULT now())""")
    conn.execute("""CREATE TABLE IF NOT EXISTS product_review_history (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        case_key text NOT NULL, label text NOT NULL, revision integer NOT NULL,
        actor_id bigint NOT NULL, run_id bigint NOT NULL, snapshot jsonb NOT NULL,
        changed_at timestamptz NOT NULL DEFAULT now(), UNIQUE(case_key,revision))""")


def latest(conn):
    if not exists(conn,'product_recognition_runs'):return None
    return conn.execute("""SELECT id,job_id,summary,examples
        FROM product_recognition_runs ORDER BY id DESC LIMIT 1""").fetchone()


def suppliers(conn,examples):
    names=list({e.get('supplier') for e in examples if e.get('supplier')})
    return {r['name']:r['id'] for r in conn.execute(
        'SELECT id,name FROM suppliers WHERE name=ANY(%s)',(names,)).fetchall()} if names else {}


def cards(run,ids):
    result=[]
    for i,e in enumerate(run['examples'][:MAX_CASES]):
        # Server reconstructs identity from the saved run; the client cannot
        # submit its own model, source or supplier text to a decision endpoint.
        sid=ids.get(e.get('supplier'))
        result.append(dict(index=i,key=case_key(e,sid),supplier_id=sid,
            **{k:e.get(k) for k in ('name','supplier','target','target_color','category',
                'scope','pid','target_model_id','legacy_reason','status','days')},
            options=e.get('options',[])[:3],trace=e.get('trace',{}),official_title=e.get('official_title'),
            failure_stage=e.get('failure_stage'),example_price=e.get('example_price'),example_currency=e.get('example_currency')))
    return result


def queue(*,connect=None):
    with connection(connect) as conn:
        prepare(conn)
        run=latest(conn)
        if not run:return dict(run_id=None,job_id=None,cards=[],summary={})
        items=cards(run,suppliers(conn,run['examples']))
        decisions={}
        if items and exists(conn,'product_review_decisions'):
            decisions={r['case_key']:r for r in conn.execute("""SELECT case_key,label,revision
                FROM product_review_decisions WHERE case_key=ANY(%s)""",
                ([c['key'] for c in items],)).fetchall()}
        for c,q in zip(items,quality.inspect_cases(conn,items)):
            r=decisions.get(c['key'],{})
            c.update(label=r.get('label','pending'),revision=r.get('revision',0),quality=q)
        return dict(run_id=run['id'],job_id=run['job_id'],summary=run['summary'],cards=items)


def get_card(conn,run_id,index,key):
    integer(run_id);integer(index,0,MAX_CASES-1)
    # Reject stale browser tabs after a new test. Exact saved cases from older
    # runs remain in audit history, not silently mapped to a different target.
    run=latest(conn)
    if not run or run['id']!=run_id or index>=len(run['examples']):
        raise ValueError('Очередь обновилась. Обнови страницу.')
    e=run['examples'][index]
    c=cards(run,suppliers(conn,[e]))[index]
    if c['key']!=key:raise ValueError('Карточка изменилась. Обнови очередь.')
    return c


def decide(run_id,index,key,label,revision,actor_id,*,connect=None):
    if label not in LABELS:raise ValueError('Неизвестное решение.')
    integer(revision,0,2147483646)
    with connection(connect) as conn:
        prepare(conn,True)
        conn.execute("SELECT pg_advisory_xact_lock(742901685)")
        c=get_card(conn,run_id,index,key)
        if label=='same_variant':
            q=quality.inspect_cases(conn,[c])[0]
            if q['conflicts']:
                names=', '.join(f['label'] for f in q['conflicts'])
                raise ValueError('Явное различие: '+names+'. Выбери другую модификацию или недостаточно информации.')
        init(conn)
        before=conn.execute("SELECT label,revision FROM product_review_decisions WHERE case_key=%s FOR UPDATE",
                            (key,)).fetchone()
        current=before['revision'] if before else 0
        if current!=revision:raise ValueError('Решение уже изменено. Обнови очередь.')
        if (before and before['label']==label) or (not before and label=='pending'):
            return dict(key=key,label=label,revision=current)
        new=current+1
        snapshot=json.dumps(c,ensure_ascii=False)
        conn.execute("""INSERT INTO product_review_decisions(case_key,label,revision,actor_id,run_id,snapshot)
            VALUES (%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT(case_key) DO UPDATE SET
            label=EXCLUDED.label,revision=EXCLUDED.revision,actor_id=EXCLUDED.actor_id,
            run_id=EXCLUDED.run_id,snapshot=EXCLUDED.snapshot,updated_at=now()""",
            (key,label,new,actor_id,run_id,snapshot))
        conn.execute("""INSERT INTO product_review_history(case_key,label,revision,actor_id,run_id,snapshot)
            VALUES (%s,%s,%s,%s,%s,%s::jsonb)""",(key,label,new,actor_id,run_id,snapshot))
        return dict(key=key,label=label,revision=new)


def history(offset=0,*,connect=None):
    integer(offset,0,10000)
    with connection(connect) as conn:
        prepare(conn)
        if not exists(conn,'product_review_history'):return []
        return [dict(r,changed_at=r['changed_at'].isoformat()) for r in conn.execute(
            """SELECT id,case_key,label,revision,actor_id,run_id,snapshot,changed_at
               FROM product_review_history ORDER BY id DESC LIMIT 21 OFFSET %s""",(offset,)).fetchall()]


def save_rule(data,actor_id,*,connect=None):
    # Derive model and supplier scope from the server-side case. No global
    # rules via this screen. Positive label is necessary but never sufficient:
    # owner supplies a separate phrase and evidence for the rule.
    with connection(connect) as conn:
        prepare(conn)
        c=get_card(conn,data.get('run_id'),data.get('index'),data.get('key'))
        if not c['supplier_id'] or not c['target_model_id']:
            raise ValueError('Нет устойчивого ID модели или поставщика.')
        if not exists(conn,'product_review_decisions'):raise ValueError('Сначала проверь карточку.')
        d=conn.execute("SELECT label,revision FROM product_review_decisions WHERE case_key=%s",(c['key'],)).fetchone()
        if not d or d['label'] not in ('same_model','same_variant') or d['revision']!=data.get('revision'):
            raise ValueError('Сначала подтверди модель и обнови карточку.')
        if d['label']=='same_variant' and quality.inspect_cases(conn,[c])[0]['conflicts']:
            raise ValueError('Сначала исправь противоречивое решение по модификации.')
    # Existing owner-only rule validation and audit apply. A decision and a
    # rule are separate records; revoking one does not silently revoke another.
    row=knowledge.accept(c['target_model_id'],c['supplier_id'],data.get('kind'),
                         data.get('phrase'),data.get('evidence'),actor_id,
                         field=data.get('field',''),value=data.get('value',''),connect=connect)
    return {'id':row['id']}


def dispatch(path,data,uid,owner):
    if path in ('/api/learning/colors','/api/learning/color_decide'):
        from onliner import color_review
        if path.endswith('/colors'):
            return color_review.dashboard(owner)
        if not owner:
            raise PermissionError('Правила цветов может менять только владелец.')
        return color_review.decide(data,int(uid))
    if path=='/api/learning/bulk':
        from onliner.bulk_procurement import dashboard
        return dashboard(data.get('offset',0),data.get('group_offset',0))
    if path=='/api/learning/bulk_approve':
        if not owner:raise PermissionError('Технические факты может подтверждать только владелец.')
        from onliner.bulk_procurement import approve_batch
        return approve_batch(data.get('job_id'),data.get('items'),int(uid))
    if path=='/api/learning/analytics':
        return analytics.dashboard()
    if path=='/api/learning/approve_proposal':
        if not owner:raise PermissionError('Правила может подтверждать только владелец.')
        return analytics.approve(data.get('proposal_id'),data.get('evidence',''),int(uid),proof_type=data.get('proof_type'))
    if path=='/api/learning/dismiss_proposal':
        if not owner:raise PermissionError('Предложения может скрывать только владелец.')
        return analytics.dismiss(data.get('proposal_id'),int(uid))
    if path=='/api/learning/queue':
        return dict(queue(),owner=owner)
    if path=='/api/learning/history':
        return {'items':history(data.get('offset',0))}
    if path=='/api/learning/rules':
        rows=knowledge.list_rules(integer(data.get('offset',0),0,10000))
        return {'items':[{k:r.get(k) for k in ('id','kind','model','brand','supplier','supplier_id',
            'field','phrase','canonical_value','evidence','active')} for r in rows],
            'stats':knowledge.overview()}
    if path=='/api/learning/decide':
        return decide(data.get('run_id'),data.get('index'),data.get('key'),
                      data.get('label'),data.get('revision'),int(uid))
    if path in ('/api/learning/rule','/api/learning/revoke'):
        if not owner:raise PermissionError('Правила может менять только владелец.')
        if path.endswith('/rule'):return save_rule(data,int(uid))
        row=knowledge.revoke(integer(data.get('rule_id')),int(uid))
        return {'id':row['id']}
    raise ValueError('Неизвестное действие.')

