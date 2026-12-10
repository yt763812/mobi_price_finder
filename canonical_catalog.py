"""Persistent draft models, variants and source links. No procurement authority."""
import hashlib
import json
import re
import unicodedata
from product_matching import known_color_key
from reference_catalog import tokens
import catalog_profiles

VERSION=1
BATCH=500
CAP=re.compile(r'(?<![\w./])(\d{1,6})\s*(tb|тб|gb|гб)(?!\w)',re.I)
ANY_CAP=re.compile(r'(?<!\w)\d+\s*(?:tb|тб|gb|гб)(?!\w)',re.I)


def literal(value):
    return ' '.join(unicodedata.normalize('NFKC',str(value or '')).casefold().split())


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,
                                     separators=(',',':')).encode()).hexdigest()


def explicit_capacity(value):
    # A single explicit capacity is only candidate evidence, not proof of storage.
    if re.search(r'(?i)\b(?:ram|озу|оперативная память)\b|\d+\s*[/+]\s*\d+',value):
        return None,None
    matches=list(CAP.finditer(value))
    if len(matches)!=1 or len(ANY_CAP.findall(value))!=1:return None,None
    m=matches[0]
    n=int(m.group(1))
    return (n*(1024 if m.group(2).casefold() in ('tb','тб') else 1),m) if n else (None,None)


def derive(row,fields,revision=0):
    keys={f['key'] for f in fields}
    brand,category,title,label=map(literal,(row['brand'],row['category'],row['title'],row.get('variant_label')))
    if brand and title.startswith(brand+' '):title=title[len(brand)+1:]
    evidence={}
    color=known_color_key(label) if 'color' in keys and label else None
    if 'color' in keys and not label:
        m=re.search(r'\(([^()]*)\)\s*$',title)
        if m:
            parts=m.group(1).rsplit(',',1)
            color=known_color_key(parts[-1].strip())
            if color:
                reduced=title[:m.start()].rstrip()
                if len(parts)==2:reduced+=' ('+parts[0].strip()+')'
                if reduced:title=reduced
                else:color=None
    if color:evidence['literal_color']=color
    elif label:evidence['unresolved_variant_label']=label
    if 'storage' in keys:
        capacity,m=explicit_capacity(title)
        if m:
            reduced=literal(title[:m.start()]+' '+title[m.end():])
            if reduced:
                title=reduced
                evidence['capacity_gb_candidate']=capacity
    namespace=[] if brand and category and title else [row['source'],row['scope'],row['external_id']]
    mid=digest([VERSION,category,brand,title,namespace])
    vid=digest([mid,evidence])
    fingerprint=digest([VERSION,revision,row['category'],row['brand'],row['title'],row.get('variant_label','')])
    return dict(model_id=mid,variant_id=vid,category=category,brand=brand,model=title,
                evidence=evidence,tokens=tokens(brand,title),fingerprint=fingerprint,revision=revision)


def comparison(a,b):
    conflicts=[];missing=[]
    for field in ('capacity_gb_candidate','literal_color'):
        x,y=a['evidence'].get(field),b['evidence'].get(field)
        if x is not None and y is not None and x!=y:conflicts.append(field)
        elif (x is None)!=(y is None):missing.append(field)
    status=('conflict' if conflicts else 'model_review' if a['model_id']!=b['model_id']
            else 'variant_review' if a['variant_id']!=b['variant_id'] or missing else 'draft_same')
    return dict(status=status,conflicts=conflicts,missing=missing)


def init(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS product_model_drafts (
        model_id text PRIMARY KEY, category text NOT NULL, brand text NOT NULL,
        model text NOT NULL, tokens text[] NOT NULL, derivation_version integer NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS product_model_drafts_tokens ON product_model_drafts USING gin(tokens)")
    conn.execute("""CREATE TABLE IF NOT EXISTS product_variant_drafts (
        variant_id text PRIMARY KEY, model_id text NOT NULL REFERENCES product_model_drafts(model_id),
        evidence jsonb NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS product_variant_drafts_model ON product_variant_drafts(model_id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS product_draft_source_links (
        source text NOT NULL, scope text NOT NULL, external_id text NOT NULL,
        variant_id text NOT NULL REFERENCES product_variant_drafts(variant_id),
        fingerprint text NOT NULL, profile_revision integer NOT NULL, observation_job bigint NOT NULL,
        PRIMARY KEY(source,scope,external_id),
        FOREIGN KEY(source,scope,external_id) REFERENCES product_reference_observations(source,scope,external_id))""")
    conn.execute("CREATE INDEX IF NOT EXISTS product_draft_source_links_variant ON product_draft_source_links(variant_id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS product_draft_builds (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, summary jsonb NOT NULL,
        completed_at timestamptz NOT NULL DEFAULT now())""")


def connection(connect):
    if connect is None:
        from onliner.store import connect
    return connect()


def build(*,connect=None):
    """Atomic, bounded-batch build from saved catalogues; no supplier scan."""
    with connection(connect) as conn:
        conn.execute("SET LOCAL lock_timeout = '3s'")
        conn.execute("SET LOCAL statement_timeout = '60s'")
        conn.execute("SELECT pg_advisory_xact_lock(742901682)")
        if not conn.execute("SELECT to_regclass('product_reference_observations') AS name").fetchone()['name']:
            return dict(version=VERSION,models=0,variants=0,observations=0,multi_source_variants=0)
        catalog_profiles._prepare(conn)
        conn.execute("SET LOCAL statement_timeout = '60s'")
        init(conn)
        conn.execute("""CREATE TEMP TABLE draft_stage (
            source text,scope text,external_id text,observation_job bigint,
            model_id text,variant_id text,category text,brand text,model text,
            tokens text[],evidence jsonb,fingerprint text,profile_revision integer
        ) ON COMMIT DROP""")
        with conn.cursor(name='draft_observations') as read:
            read.execute("""SELECT o.source,o.scope,o.external_id,o.category,o.brand,o.title,
                o.variant_label,o.last_job_id,p.fields,p.revision
                FROM product_reference_observations o LEFT JOIN product_category_profiles p
                  ON p.category_key=o.category_key""")
            while batch:=read.fetchmany(BATCH):
                with conn.cursor() as cur:
                    with cur.copy("COPY draft_stage FROM STDIN") as cp:
                        for row in batch:
                            d=derive(row,row['fields'] or [],row['revision'] or 0)
                            cp.write_row((row['source'],row['scope'],row['external_id'],row['last_job_id'],
                                d['model_id'],d['variant_id'],d['category'],d['brand'],d['model'],
                                d['tokens'],json.dumps(d['evidence'],ensure_ascii=False),d['fingerprint'],d['revision']))
        conn.execute("""INSERT INTO product_model_drafts(model_id,category,brand,model,tokens,derivation_version)
            SELECT DISTINCT ON(model_id) model_id,category,brand,model,tokens,%s
            FROM draft_stage ORDER BY model_id ON CONFLICT(model_id) DO NOTHING""",(VERSION,))
        conn.execute("""INSERT INTO product_variant_drafts(variant_id,model_id,evidence)
            SELECT DISTINCT ON(variant_id) variant_id,model_id,evidence FROM draft_stage
            ORDER BY variant_id ON CONFLICT(variant_id) DO NOTHING""")
        conn.execute("""INSERT INTO product_draft_source_links
            (source,scope,external_id,variant_id,fingerprint,profile_revision,observation_job)
            SELECT source,scope,external_id,variant_id,fingerprint,profile_revision,observation_job FROM draft_stage
            ON CONFLICT(source,scope,external_id) DO UPDATE SET
                variant_id=EXCLUDED.variant_id,fingerprint=EXCLUDED.fingerprint,
                profile_revision=EXCLUDED.profile_revision,observation_job=EXCLUDED.observation_job
            WHERE product_draft_source_links.observation_job<=EXCLUDED.observation_job
              AND (product_draft_source_links.fingerprint IS DISTINCT FROM EXCLUDED.fingerprint
                OR product_draft_source_links.observation_job IS DISTINCT FROM EXCLUDED.observation_job)""")
        result=dict(conn.execute("""SELECT count(*) AS observations,count(DISTINCT l.variant_id) AS variants,
            count(DISTINCT v.model_id) AS models FROM product_draft_source_links l
            JOIN product_variant_drafts v USING(variant_id)""").fetchone(),version=VERSION)
        result['multi_source_variants']=conn.execute("""SELECT count(*) AS n FROM (
            SELECT variant_id FROM product_draft_source_links GROUP BY variant_id
            HAVING count(DISTINCT source)>1) q""").fetchone()['n']
        conn.execute("INSERT INTO product_draft_builds(summary) VALUES (%s::jsonb)",(json.dumps(result),))
        return result


def overview(*,connect=None):
    with connection(connect) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute("SET LOCAL statement_timeout = '5s'")
        if not conn.execute("SELECT to_regclass('product_draft_builds') AS name").fetchone()['name']:return None
        row=conn.execute("SELECT summary,completed_at FROM product_draft_builds ORDER BY id DESC LIMIT 1").fetchone()
        return dict(row['summary'],completed_at=row['completed_at']) if row else None


def discover_models(query,*,limit=11,connect=None):
    keys=tokens(query)
    if not keys or len(keys)>24:return []
    if not 1<=limit<=30:raise ValueError('limit 1..30')
    with connection(connect) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute("SET LOCAL statement_timeout = '5s'")
        if not conn.execute("SELECT to_regclass('product_model_drafts') AS name").fetchone()['name']:return []
        return conn.execute("""SELECT m.model_id,m.category,m.brand,m.model,
            count(DISTINCT v.variant_id) AS variants,count(*) AS observations
            FROM product_model_drafts m JOIN product_variant_drafts v USING(model_id)
            JOIN product_draft_source_links l USING(variant_id)
            WHERE m.tokens @> %s::text[] GROUP BY m.model_id
            ORDER BY cardinality(m.tokens),m.brand,m.model,m.model_id LIMIT %s""",(keys,limit)).fetchall()


def model_details(model_id,*,connect=None):
    if not re.fullmatch(r'[0-9a-f]{64}',model_id):raise ValueError('Invalid model ID')
    with connection(connect) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute("SET LOCAL statement_timeout = '5s'")
        if not conn.execute("SELECT to_regclass('product_model_drafts') AS name").fetchone()['name']:return None,[]
        model=conn.execute("SELECT * FROM product_model_drafts WHERE model_id=%s",(model_id,)).fetchone()
        rows=conn.execute("""SELECT v.evidence,count(*) AS observations,
            array_agg(DISTINCT l.source ORDER BY l.source) AS sources
            FROM product_variant_drafts v JOIN product_draft_source_links l USING(variant_id)
            WHERE v.model_id=%s GROUP BY v.variant_id ORDER BY count(*) DESC,v.variant_id LIMIT 11""",(model_id,)).fetchall()
        return model,rows
