"""Persistent source observations and conservative, category-independent discovery.

Source records are NOT canonical identities. A matching token set is only a
candidate. No automatic linking, prices, supplier changes or publication.
"""
from dataclasses import dataclass, field
import json
from itertools import islice
from product_matching import model_key, text_key

VERSION = 1
BATCH = 500


def tokens(*values):
    # Letter/digit boundaries are discovery aids, not proof of identity.
    return sorted(set(token for value in values for token in model_key(value)))


@dataclass(frozen=True)
class Reference:
    source: str
    scope: str
    external_id: str
    category: str
    brand: str
    title: str
    variant_label: str = ''
    attributes: dict = field(default_factory=dict)

    def values(self, job_id):
        return (self.source, self.scope, self.external_id, self.category,
                text_key(self.category), self.brand, text_key(self.brand),
                self.title, self.variant_label,
                tokens(self.brand, self.title, self.variant_label),
                json.dumps(self.attributes, ensure_ascii=False), VERSION, job_id, job_id)


def mobistore_records(product):
    """Use source IDs and explicit source fields, including unpriced variants."""
    pid = str(product.get('id') or product.get('_api_key') or '').strip()
    title = str(product.get('name') or '').strip()
    category = str(product.get('category_name') or '').strip()
    brand = str(product.get('brand_name') or '').strip()
    if not pid or not title or not category:
        raise ValueError('Incomplete MobiStore reference')
    variants = product['variants']
    if not variants:
        yield Reference('mobistore', 'catalog', json.dumps([pid,None]),
                        category, brand, title, attributes={'product_id':pid})
    for key, variant in variants.items():
        vid = str(variant.get('id') or key).strip()
        if not vid:
            raise ValueError('Missing MobiStore variant ID')
        yield Reference('mobistore', 'catalog', json.dumps([pid,vid]),
                        category, brand, title, str(variant.get('name') or '').strip(),
                        {'product_id':pid,'variant_id':vid})


def onliner_records(directories):
    """Only real official directory responses; never infer from own offers."""
    for sid, mid, category, brand, products in directories:
        for pid,title in products.items():
            yield Reference('onliner', f'{sid}/{mid}', str(pid),
                            category, brand, title,
                            attributes={'section_id':str(sid),'manufacturer_id':str(mid),
                                        'product_id':str(pid)})


def init_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS product_reference_observations (
        source text NOT NULL, scope text NOT NULL, external_id text NOT NULL,
        category text NOT NULL, category_key text NOT NULL,
        brand text NOT NULL, brand_key text NOT NULL,
        title text NOT NULL, variant_label text NOT NULL DEFAULT '',
        tokens text[] NOT NULL, attributes jsonb NOT NULL DEFAULT '{}'::jsonb,
        normalization_version integer NOT NULL,
        first_job_id bigint NOT NULL, last_job_id bigint NOT NULL,
        first_seen_at timestamptz NOT NULL DEFAULT now(),
        last_seen_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (source, scope, external_id)
    )""")
    conn.execute("""CREATE INDEX IF NOT EXISTS product_reference_tokens_idx
        ON product_reference_observations USING gin(tokens)""")
    conn.execute("""CREATE INDEX IF NOT EXISTS product_reference_category_brand_idx
        ON product_reference_observations(category_key,brand_key)""")


UPSERT = """INSERT INTO product_reference_observations
    (source,scope,external_id,category,category_key,brand,brand_key,title,
     variant_label,tokens,attributes,normalization_version,first_job_id,last_job_id)
    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s)
    ON CONFLICT(source,scope,external_id) DO UPDATE SET
     category=EXCLUDED.category,category_key=EXCLUDED.category_key,
     brand=EXCLUDED.brand,brand_key=EXCLUDED.brand_key,title=EXCLUDED.title,
     variant_label=EXCLUDED.variant_label,tokens=EXCLUDED.tokens,
     attributes=EXCLUDED.attributes,normalization_version=EXCLUDED.normalization_version,
     last_job_id=EXCLUDED.last_job_id,last_seen_at=now()
    WHERE product_reference_observations.last_job_id <= EXCLUDED.last_job_id"""


def persist(job_id, shop_records, directories, *, connect=None):
    """Commit one independent observation transaction; keep history on partial coverage.

    No deletion: missing from a job does not mean discontinued. The last job/time
    are observation metadata, not proof of current commercial availability.
    """
    from itertools import chain
    if connect is None:
        from onliner.store import connect
    counts = {'mobistore':0,'onliner':0}
    with connect() as conn:
        conn.execute("SET LOCAL lock_timeout = '3s'")
        conn.execute("SET LOCAL statement_timeout = '30s'")
        init_schema(conn)
        records = iter(chain(shop_records,onliner_records(directories)))
        with conn.cursor() as cur:
            while batch := list(islice(records,BATCH)):
                cur.executemany(UPSERT,[record.values(job_id) for record in batch])
                for record in batch:
                    counts[record.source] += 1
    return {'version':VERSION,'observed':counts,'directories':len(directories)}


def discover(query, *, category=None, brand=None, limit=20, connect=None):
    """Bounded literal token discovery over source records, not exact matching.

    Category and brand filters are optional literal source labels. No assumptions
    about model families, memory, or the meaning of an unknown category.
    """
    keys = tokens(query)
    if not keys or len(keys)>24:
        return []
    if not isinstance(limit,int) or isinstance(limit,bool) or not 1<=limit<=100:
        raise ValueError('limit must be 1..100')
    if connect is None:
        from onliner.store import connect
    where = ['tokens @> %s::text[]']
    params = [keys]
    if category:
        where.append('category_key=%s')
        params.append(text_key(category))
    if brand:
        where.append('brand_key=%s')
        params.append(text_key(brand))
    params.append(limit)
    with connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute("SET LOCAL statement_timeout = '5s'")
        return conn.execute(
            """SELECT source,scope,external_id,category,brand,title,variant_label,
                      attributes,last_job_id,last_seen_at
               FROM product_reference_observations WHERE """+' AND '.join(where)+
            """ ORDER BY cardinality(tokens),source,scope,external_id LIMIT %s""",
            params).fetchall()


def overview(*, connect=None):
    """Real stored row counts, not counts from the last sync or unique products."""
    if connect is None:
        from onliner.store import connect
    with connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute("SET LOCAL statement_timeout = '5s'")
        if not conn.execute("SELECT to_regclass('product_reference_observations') AS name").fetchone()['name']:
            return {'sources':{},'total':0,'categories':0,'brands':0,'last_job':None}
        row=conn.execute("""SELECT count(*) AS total,
            count(DISTINCT category_key) FILTER (WHERE category_key<>'') AS categories,
            count(DISTINCT brand_key) FILTER (WHERE brand_key<>'') AS brands,
            max(last_job_id) AS last_job FROM product_reference_observations""").fetchone()
        sources=conn.execute("""SELECT source,count(*) AS n FROM product_reference_observations
            GROUP BY source ORDER BY source""").fetchall()
        return dict(row,sources={r['source']:r['n'] for r in sources})


def groups(field, *, offset=0, limit=15, connect=None):
    """Stable bounded pages of normalized source labels, with source counts."""
    if field not in ('category','brand'):
        raise ValueError('Unknown group')
    if not 0<=offset<=100000 or not 1<=limit<=50:
        raise ValueError('Invalid page')
    if connect is None:
        from onliner.store import connect
    with connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute("SET LOCAL statement_timeout = '5s'")
        if not conn.execute("SELECT to_regclass('product_reference_observations') AS name").fetchone()['name']:
            return []
        return conn.execute(f"""SELECT {field}_key AS key,min({field}) AS label,
            count(*) AS n,count(*) FILTER (WHERE source='onliner') AS onliner,
            count(*) FILTER (WHERE source='mobistore') AS mobistore
            FROM product_reference_observations WHERE {field}_key<>''
            GROUP BY {field}_key ORDER BY n DESC,{field}_key LIMIT %s OFFSET %s""",
            (limit,offset)).fetchall()
