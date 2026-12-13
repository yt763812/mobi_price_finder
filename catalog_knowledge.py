"""Auditable model-scoped knowledge. Explicit owner decisions, never auto-label failures."""
from collections import Counter, defaultdict
import json
import re
from canonical_catalog import literal
from product_matching import model_key

MAX_RULES=5000


def connection(connect):
    if connect is None:
        from onliner.store import connect
    return connect()


def prepare(conn,write=False):
    if not write:conn.execute("SET TRANSACTION READ ONLY")
    conn.execute("SET LOCAL statement_timeout = '10s'")
    conn.execute("SET LOCAL lock_timeout = '3s'")


def exists(conn,table):
    return bool(conn.execute("SELECT to_regclass(%s) AS name",(table,)).fetchone()['name'])


def init(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS product_knowledge_rules (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        kind text NOT NULL CHECK(kind IN ('model_alias','attribute')),
        model_id text NOT NULL REFERENCES product_model_drafts(model_id),
        supplier_id bigint NOT NULL CHECK(supplier_id>=0),
        field text NOT NULL, phrase text NOT NULL, canonical_value text NOT NULL,
        evidence text NOT NULL, active boolean NOT NULL DEFAULT true,
        actor_id bigint NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now()
    )""")
    conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS product_knowledge_active_alias
        ON product_knowledge_rules(supplier_id,phrase)
        WHERE active AND kind='model_alias'""")
    conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS product_knowledge_active_attribute
        ON product_knowledge_rules(model_id,supplier_id,field,phrase)
        WHERE active AND kind='attribute'""")
    conn.execute("""CREATE TABLE IF NOT EXISTS product_knowledge_history (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        rule_id bigint NOT NULL REFERENCES product_knowledge_rules(id),
        action text NOT NULL CHECK(action IN ('accepted','revoked')),
        snapshot jsonb NOT NULL, actor_id bigint NOT NULL,
        changed_at timestamptz NOT NULL DEFAULT now()
    )""")


def validate(model_id,supplier_id,kind,phrase,evidence,field='',value=''):
    if not re.fullmatch(r'[0-9a-f]{64}',str(model_id)):
        raise ValueError('Нужен полный ID модели из справочника.')
    if type(supplier_id) is not int or supplier_id<0 or supplier_id>9223372036854775807:
        raise ValueError('Нужен ID поставщика или 0 для явно общей связи.')
    if kind not in ('model_alias','attribute'):raise ValueError('Тип: model_alias или attribute.')
    if not isinstance(phrase,str) or not isinstance(evidence,str) or not isinstance(value,str):
        raise ValueError('Строковые значения обязательны.')
    phrase=literal(phrase)
    evidence=evidence.strip()
    value=value.strip()
    terms=model_key(phrase)
    if not 2<=len(phrase)<=180 or not 1<=len(terms)<=30 or not any(not x.isdecimal() for x in terms):
        raise ValueError('Нужна содержательная фраза, не только число.')
    if not 8<=len(evidence)<=500:raise ValueError('Укажи основание проверки (8–500 символов).')
    if kind=='model_alias':
        if len(phrase)<3 or (len(terms)<2 and len(phrase)<5):raise ValueError('Слишком короткий псевдоним модели.')
        if field or value:raise ValueError('Для псевдонима не указывай поле или значение.')
    elif not re.fullmatch(r'[a-z][a-z0-9_]{0,39}',str(field)) or not 1<=len(value)<=120:
        raise ValueError('Нужны ключ характеристики и эталонное значение.')
    return dict(model_id=model_id,supplier_id=supplier_id,kind=kind,phrase=phrase,
                field=field,canonical_value=value,evidence=evidence)


def active_model(conn,model_id):
    return conn.execute("""SELECT m.model_id,m.category,m.brand,m.model
        FROM product_model_drafts m WHERE m.model_id=%s AND EXISTS (
          SELECT 1 FROM product_variant_drafts v JOIN product_draft_source_links l USING(variant_id)
          WHERE v.model_id=m.model_id)""",(model_id,)).fetchone()


def audit(conn,row,action,actor_id):
    snapshot={k:row[k] for k in ('id','kind','model_id','supplier_id','field','phrase',
                                 'canonical_value','evidence','active')}
    conn.execute("""INSERT INTO product_knowledge_history(rule_id,action,snapshot,actor_id)
        VALUES (%s,%s,%s::jsonb,%s)""",(row['id'],action,json.dumps(snapshot,ensure_ascii=False),actor_id))


def accept(model_id,supplier_id,kind,phrase,evidence,actor_id,*,field='',value='',connect=None):
    data=validate(model_id,supplier_id,kind,phrase,evidence,field,value)
    with connection(connect) as conn:
        prepare(conn,True)
        conn.execute("SELECT pg_advisory_xact_lock(742901684)")
        return accept_in_transaction(conn,data,actor_id)


def accept_in_transaction(conn,data,actor_id):
    """Caller holds rule advisory lock; validation and audit in same transaction."""
    model_id=data['model_id'];supplier_id=data['supplier_id'];kind=data['kind'];field=data['field']
    if not exists(conn,'product_model_drafts'):raise ValueError('Сначала построй модели.')
    if not active_model(conn,model_id):raise ValueError('Активная группа модели не найдена.')
    if supplier_id and not conn.execute("SELECT id FROM suppliers WHERE id=%s",(supplier_id,)).fetchone():
        raise ValueError('Поставщик не найден.')
    init(conn)
    if conn.execute("SELECT count(*) AS n FROM product_knowledge_rules WHERE active").fetchone()['n']>=MAX_RULES:
        raise ValueError('Достигнут лимит активных правил.')
    if kind=='model_alias':
        conflict=conn.execute("""SELECT id,model_id FROM product_knowledge_rules
            WHERE active AND kind='model_alias' AND phrase=%s
            AND (supplier_id=%s OR supplier_id=0 OR %s=0)""",(data['phrase'],supplier_id,supplier_id)).fetchall()
        if conflict:
            raise ValueError('Фраза уже используется в пересекающейся области. Проверь правило и при необходимости отзови его.')
    else:
        conflict=conn.execute("""SELECT id FROM product_knowledge_rules WHERE active
            AND kind='attribute' AND model_id=%s AND field=%s AND phrase=%s
            AND (supplier_id=%s OR supplier_id=0 OR %s=0)""",
            (model_id,field,data['phrase'],supplier_id,supplier_id)).fetchall()
        if conflict:raise ValueError('Связь уже существует в пересекающейся области. Сначала отзови старое правило.')
    row=conn.execute("""INSERT INTO product_knowledge_rules
        (kind,model_id,supplier_id,field,phrase,canonical_value,evidence,actor_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (kind,model_id,supplier_id,field,data['phrase'],data['canonical_value'],data['evidence'],actor_id)).fetchone()
    audit(conn,row,'accepted',actor_id)
    return row


def revoke(rule_id,actor_id,*,connect=None):
    with connection(connect) as conn:
        prepare(conn,True)
        conn.execute("SELECT pg_advisory_xact_lock(742901684)")
        if not exists(conn,'product_knowledge_rules'):raise ValueError('Правил ещё нет.')
        row=conn.execute("""UPDATE product_knowledge_rules SET active=false,updated_at=now()
            WHERE id=%s AND active RETURNING *""",(rule_id,)).fetchone()
        if not row:raise ValueError('Активное правило не найдено.')
        audit(conn,row,'revoked',actor_id)
        return row


def load(conn):
    if not exists(conn,'product_knowledge_rules'):return []
    rows=conn.execute("""SELECT r.id,r.kind,r.model_id,r.supplier_id,r.field,r.phrase,r.canonical_value,
            r.evidence FROM product_knowledge_rules r
            WHERE r.active AND EXISTS (SELECT 1 FROM product_variant_drafts v
                JOIN product_draft_source_links l USING(variant_id) WHERE v.model_id=r.model_id)
            AND (r.supplier_id=0 OR EXISTS (SELECT 1 FROM suppliers s WHERE s.id=r.supplier_id))
            ORDER BY r.id LIMIT %s""",(MAX_RULES+1,)).fetchall()
    if len(rows)>MAX_RULES:raise ValueError('Превышен лимит правил.')
    return rows


class Knowledge:
    def __init__(self,rows=()):
        self.by_token=defaultdict(list)
        for row in rows:
            terms=model_key(row['phrase'])
            if terms:
                self.by_token[terms[0]].append((row,re.compile(r'(?<!\w)'+re.escape(row['phrase'])+r'(?!\w)')))

    def matches(self,name,supplier_id=None):
        normalized=literal(name)
        found=[]
        for token in set(model_key(normalized)):
            for rule,pattern in self.by_token.get(token,()):
                if rule['supplier_id'] not in (0,supplier_id):continue
                if pattern.search(normalized):found.append(rule)
        return sorted(found,key=lambda r:r['id'])

    def alias_target(self,name,supplier_id=None):
        rules=[r for r in self.matches(name,supplier_id) if r['kind']=='model_alias']
        targets={r['model_id'] for r in rules}
        # Even different phrases can overlap in one title. Do not select one
        # of several learned targets just because it has a larger score.
        return (next(iter(targets)),[r['id'] for r in rules]) if len(targets)==1 else (None,[])


def overview(*,connect=None):
    with connection(connect) as conn:
        prepare(conn)
        if not exists(conn,'product_knowledge_rules'):return {'active':0,'revoked':0,'aliases':0,'attributes':0}
        return dict(conn.execute("""SELECT count(*) FILTER(WHERE active) AS active,
            count(*) FILTER(WHERE NOT active) AS revoked,
            count(*) FILTER(WHERE active AND kind='model_alias') AS aliases,
            count(*) FILTER(WHERE active AND kind='attribute') AS attributes
            FROM product_knowledge_rules""").fetchone())


def list_rules(offset=0,history=False,*,connect=None):
    if not 0<=offset<=10000:raise ValueError('Некорректная страница.')
    with connection(connect) as conn:
        prepare(conn)
        if not exists(conn,'product_knowledge_rules'):return []
        if history:
            return conn.execute("""SELECT rule_id,action,actor_id,changed_at,snapshot
                FROM product_knowledge_history ORDER BY id DESC LIMIT 6 OFFSET %s""",(offset,)).fetchall()
        return conn.execute("""SELECT r.*,m.model,m.brand,s.name AS supplier
            FROM product_knowledge_rules r JOIN product_model_drafts m USING(model_id)
            LEFT JOIN suppliers s ON s.id=r.supplier_id ORDER BY r.active DESC,r.id DESC LIMIT 6 OFFSET %s""",
            (offset,)).fetchall()


def groups(examples):
    """Review groups are hypotheses; never infer alias text or accept a rule."""
    grouped={}
    for e in examples:
        mid=e.get('target_model_id')
        supplier=e.get('supplier')
        if not mid or not supplier:continue
        key=(mid,supplier)
        g=grouped.setdefault(key,dict(model_id=mid,supplier=supplier,target=e['target'],
                                      category=e['category'],names=[],reasons=Counter(),misses=0))
        if e['name'] not in g['names']:g['names'].append(e['name'])
        g['reasons'][e.get('legacy_reason','unknown')]+=1
        g['misses']+=int(e.get('status') not in ('target_top1','target_top8'))
    return sorted(grouped.values(),key=lambda g:(-g['misses'],-len(g['names']),g['model_id'],g['supplier']))


def review_groups(offset=0,*,connect=None):
    if not 0<=offset<=10000:raise ValueError('Некорректная страница.')
    with connection(connect) as conn:
        prepare(conn)
        if not exists(conn,'product_recognition_runs'):return []
        row=conn.execute("SELECT examples FROM product_recognition_runs ORDER BY id DESC LIMIT 1").fetchone()
        if not row:return []
        result=groups(row['examples'])[offset:offset+4]
        names=[g['supplier'] for g in result]
        suppliers={s['name']:s['id'] for s in conn.execute(
            "SELECT id,name FROM suppliers WHERE name=ANY(%s)",(names,)).fetchall()} if names else {}
        for g in result:g['supplier_id']=suppliers.get(g['supplier'])
        return result
