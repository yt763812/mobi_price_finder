"""Bulk diagnosis of commercially eligible rejected offers.

Samples are collected in the existing supplier stream. Catalog codes are
observations, not manufacturer evidence. No automatic facts or purchase prices.
"""
from collections import Counter, defaultdict
from functools import lru_cache
import hashlib
import json
import logging
import os
import re
import time
import catalog_knowledge as knowledge
import manufacturer_facts as mf
from catalog_fact_candidates import extract
from canonical_catalog import literal
from . import pricing, fact_procurement as fp, availability as av

log=logging.getLogger(__name__)
MAX_TARGETS=3000
MAX_PER_REASON=2
MAX_PER_CARD=14
MAX_PROPOSALS=100
MAX_GROUP_EXAMPLES=8
MAX_BATCH=10
MAX_SECONDS=40
CODE_NOISE=re.compile(r'(?i)^(?:[45]g|wi-?fi|esim|usb|type-c|[0-9]+(?:gb|tb|mah|hz|w|v|mm|kg))$')


def enabled():
    return os.getenv('BULK_PROCUREMENT_DIAGNOSTICS','1')=='1'


class Samples:
    """Bounded diverse samples, prioritized by explicit comparable fields."""
    def __init__(self):
        self.rows=defaultdict(dict)

    def add(self,i,reason,offer,key,wanted):
        name=offer.get('original_name') or ''
        if not name or len(name)>500:return
        sid=offer['supplier_id']
        # Existing parsed availability keys are only a sampling heuristic.
        good=bad=0
        for field in ('storage','ram','color','network','sim','year'):
            a=(wanted or {}).get(field);b=(key or {}).get(field)
            if a is not None and b is not None:
                if a==b:good+=1
                else:bad+=1
        score=(bad,-good,len(name),str(sid),name)
        bucket=self.rows[i].setdefault(reason,{})
        if sid in bucket and bucket[sid][0]<=score:return
        if sid not in bucket and len(bucket)>=MAX_PER_REASON:
            worst=max(bucket,key=lambda k:bucket[k][0])
            if bucket[worst][0]<=score:return
            del bucket[worst]
        data=dict(original_name=name,supplier_id=sid,supplier_name=str(offer.get('supplier_name') or ''),
                  price=str(offer['price']),price_with_vat=str(offer['price_with_vat']) if offer.get('price_with_vat') is not None else None,
                  currency=offer['currency'],tax_status=offer.get('tax_status'),delivery_workdays=offer.get('delivery_workdays'),
                  condition_tags=offer.get('condition_tags') or [],legacy_reason=reason)
        bucket[sid]=(score,data)

    def get(self,i):
        buckets=self.rows.get(i,{})
        # First take the best from every distinct reason, then second samples.
        ordered=[sorted(b.values(),key=lambda x:x[0]) for _,b in sorted(buckets.items())]
        out=[]
        for n in range(MAX_PER_REASON):
            for b in sorted((b for b in ordered if len(b)>n),key=lambda b:b[n][0]):
                out.append(b[n][1])
                if len(out)>=MAX_PER_CARD:return out
        return out


def init(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS procurement_bulk_runs (
        job_id bigint PRIMARY KEY REFERENCES onliner_jobs(id),
        summary jsonb NOT NULL, groups jsonb NOT NULL, proposals jsonb NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now())""")
    conn.execute("""CREATE TABLE IF NOT EXISTS procurement_bulk_decisions (
        proposal_id text PRIMARY KEY, job_id bigint NOT NULL REFERENCES onliner_jobs(id),
        fact_id bigint NOT NULL REFERENCES manufacturer_facts(id),
        actor_id bigint NOT NULL, snapshot jsonb NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now())""")


def target_rows(sheets,by_row):
    for title,lines in sheets:
        if title not in ('Можно добавить','Проверить') or not lines:continue
        h=lines[0];lc=h.index('Результат поиска в каталоге');pc=h.index('Рекомендация цены')
        for row in lines[1:]:
            p=row[pc];lookup=row[lc];c=p.get('supplier_counts') or {}
            if lookup.get('status')!='exact' or p.get('status')!='no_offer' or not c.get('fast_model') or c.get('fast'):continue
            yield dict(category=row[0],model=row[1],color=row[2],lookup=lookup,legacy_stage=p.get('failure_stage'),
                       reasons=p.get('fast_rejection_reasons') or {},samples=by_row.get(id(row),[]))


def card_key(t):
    return (str(t['lookup'].get('section_id')),str(t['lookup'].get('manufacturer_id')),
            str(t['lookup'].get('product_id')),literal(t['category']),literal(t['model']),literal(t['color']))


def ref_key(t):
    k=card_key(t)
    return (k[0]+'/'+k[1],k[2])


def load_catalog(conn,targets):
    """Exact source links and codes, plus sibling draft observations.
    A code shared by multiple drafts is reported, not assumed unique.
    """
    refs={}
    index=defaultdict(list)
    if not knowledge.exists(conn,'catalog_technical_observations') or not knowledge.exists(conn,'product_draft_source_links'):
        return refs,index
    keys=sorted({ref_key(t) for t in targets})
    if not keys:return refs,index
    rows=conn.execute("""SELECT l.scope,l.external_id,v.model_id,r.title,r.brand,r.category,
        COALESCE(t.codes,ARRAY[]::text[]) AS codes
        FROM unnest(%s::text[],%s::text[]) q(scope,pid)
        JOIN product_draft_source_links l ON l.source='onliner' AND l.scope=q.scope AND l.external_id=q.pid
        JOIN product_variant_drafts v ON v.variant_id=l.variant_id
        JOIN product_reference_observations r ON r.source=l.source AND r.scope=l.scope AND r.external_id=l.external_id
        LEFT JOIN catalog_technical_observations t ON t.source=l.source AND t.scope=l.scope AND t.external_id=l.external_id""",
        ([k[0] for k in keys],[k[1] for k in keys])).fetchall()
    refs={(r['scope'],r['external_id']):r for r in rows}
    # All catalog code associations; bounded by technical observation cap.
    rows=conn.execute("""SELECT t.source,t.scope,t.external_id,t.codes,r.title,r.brand,r.category,v.model_id
        FROM catalog_technical_observations t
        JOIN product_reference_observations r USING(source,scope,external_id)
        LEFT JOIN product_draft_source_links l USING(source,scope,external_id)
        LEFT JOIN product_variant_drafts v USING(variant_id)
        WHERE cardinality(t.codes)>0 ORDER BY t.source,t.scope,t.external_id LIMIT 50001""").fetchall()
    if len(rows)>50000:return refs,index
    for r in rows:
        for code in r['codes']:
            index[code.upper()].append(r)
    return refs,index


@lru_cache(maxsize=16384)
def code_tokens(name,category):
    codes,_=extract(name,'',category)
    return tuple(c for c in codes if not CODE_NOISE.fullmatch(c))


def hypothesis(t,offer,code,ref,index,facts):
    """Propose removing one independently verified factory-code token.
    Never strip a code automatically. Trial uses same strict verifier as live.
    """
    kind=pricing.cmp.category({'cat':t['category']})
    if kind not in ('smartphone','tablet','headphones','watch'):return None
    raw=offer['original_name']
    base=pricing._attrs(pricing.cat.strip_color(t['model'],t['color']),kind)['base']
    if not base or len(base)<5 or not mf.pattern(base).search(pricing.cmp.nrm(raw)):return None
    if mf.pattern(code).search(t['model']) or len(list(mf.pattern(code).finditer(raw)))!=1:return None
    if code in code_tokens(t['model'],t['category']):return None
    if mf.pattern(code).search(t['lookup'].get('title') or ''):return None
    # Prefer codes independently observed in the source or a linked draft.
    # Otherwise a literal code is only a hypothesis requiring documentation.
    observed=index.get(code,[])
    matching=[r for r in observed if ref and
              (r.get('model_id') and r['model_id']==ref['model_id'] or
               r['source']=='onliner' and (r['scope'],r['external_id'])==ref_key(t))]
    other={literal(r.get('brand')) for r in observed if r.get('brand') and
           (not ref or literal(r['brand'])!=literal(ref['brand']))}
    if other:return None
    if any(f['mode']!='palette' and f['field']=='model_code' and
           any(literal(x)==literal(code) for x in f['selectors']) for f in facts.scoped(t)):return None
    draft=dict(kind=kind,model=base,source_model=base,selectors=[code],
               field='model_code',value=code,mode='replace',replacement='')
    trial=mf.validate(dict(draft,source_url='https://example.invalid/unverified',
                           evidence='Hypothesis only; independent manufacturer verification required.'))
    probe=mf.Facts([dict(trial,id=-1)])
    if not fp.verify(t,offer,probe):return None
    # Active evidence can conflict with the proposed rewrite. Recheck with
    # the complete active registry and the hypothetical new fact.
    combined=mf.Facts([r for group in facts.by_model.values() for r in group]+[dict(trial,id=-1)])
    if not any(f['id']==-1 for f in fp.verify(t,offer,combined)):return None
    evidence=[dict(source=r['source'],scope=r['scope'],external_id=r['external_id'],title=r['title'])
              for r in matching[:4]]
    return draft,evidence,len({r.get('model_id') for r in observed if r.get('model_id')})


def proposal_key(draft):
    return hashlib.sha256(json.dumps(draft,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def analyze(targets,refs,index,facts,rate):
    start=time.monotonic();counts=Counter();groups={};proposals={};categories=Counter()
    all_targets=len(targets)
    # Analyze each eligible card once; samples are not exhaustive.
    for t in targets[:MAX_TARGETS]:
        if time.monotonic()-start>=MAX_SECONDS:counts['time_limit']=1;break
        ck=card_key(t);categories[t['category']]+=1;counts['cards_analyzed']+=1
        samples=t['samples'];ref=refs.get(ref_key(t))
        if not samples:counts['without_samples']+=1;continue
        counts['cards_with_samples']+=1
        if ref:counts['cards_with_catalog_link']+=1
        for offer in samples:
            if time.monotonic()-start>=MAX_SECONDS:counts['time_limit']=1;break
            counts['pairs_checked']+=1
            name=offer['original_name'];reason=offer['legacy_reason']
            contradictions=fp.conflicts(t,name,facts)
            codes=code_tokens(name,t['category'])
            hits=[c for c in codes if c in index]
            linked=[c for c in hits if ref and any(r.get('model_id')==ref['model_id'] for r in index[c])]
            if hits:counts['pairs_with_observed_code']+=1
            if linked:counts['pairs_with_linked_code']+=1
            status='explicit_conflict' if contradictions else 'needs_evidence'
            if not contradictions and not fp.condition_ok(t,offer):status='condition_or_ambiguity'
            if status=='needs_evidence' and pricing.purchase(offer,rate):
                from .technical_hypotheses import proposals as technical_proposals
                # Code hypotheses first, then bounded local feature trials.
                trials=(hypothesis(t,offer,code,ref,index,facts) for code in codes[:8])
                from itertools import chain
                for result in chain(trials,technical_proposals(t,offer,facts)):
                    if not result:continue
                    draft,evidence,model_count=result
                    pid=proposal_key(draft)
                    p=proposals.setdefault(pid,dict(id=pid,draft=draft,evidence=evidence,
                        catalog_model_count=model_count,examples=[],_cards=set(),_names=set()))
                    p['_cards'].add(ck);p['_names'].add((offer['supplier_id'],name))
                    if len(p['examples'])<8 and not any(e['name']==name and e['pid']==ck[2] for e in p['examples']):
                        p['examples'].append(dict(target=t['model'],color=t['color'],pid=ck[2],
                            supplier=offer['supplier_name'],name=name,reason=reason,
                            target_data={k:t[k] for k in ('category','model','color','lookup','legacy_stage')},
                            offer_data=offer))
                    status='code_hypothesis' if draft['field']=='model_code' else 'technical_hypothesis'
                    counts['trial_verified_pairs']+=1
                    break
            if status=='needs_evidence' and reason in ('4G/5G','SIM') and not codes:
                counts['variant_identifier_missing']+=1
            counts[status]+=1
            gkey=(t['category'],reason,status)
            g=groups.setdefault(gkey,dict(category=t['category'],reason=reason,status=status,pairs=0,_cards=set(),examples=[]))
            g['pairs']+=1;g['_cards'].add(ck)
            if len(g['examples'])<MAX_GROUP_EXAMPLES:
                g['examples'].append(dict(target=t['model'],color=t['color'],pid=ck[2],
                    supplier=offer['supplier_name'],name=name,conflicts=contradictions,
                    codes=list(codes),observed_codes=hits,linked_codes=linked))
    for g in groups.values():g['cards']=len(g.pop('_cards'))
    affected=set()
    for p in proposals.values():
        affected.update(p['_cards'])
        p['cards']=len(p.pop('_cards'));p['distinct_names']=len(p.pop('_names'))
    out=sorted(proposals.values(),key=lambda p:(-p['cards'],-bool(p['evidence']),-p['distinct_names'],p['id']))
    counts.update(targets=all_targets,proposal_cards=len(affected),proposals=len(out),
                  proposals_saved=min(len(out),MAX_PROPOSALS),target_limit=int(all_targets>MAX_TARGETS))
    return dict(counts,categories=dict(categories),seconds=round(time.monotonic()-start,2)),\
        sorted(groups.values(),key=lambda g:(-g['cards'],g['category'],g['reason'],g['status'])),out[:MAX_PROPOSALS]


def run(job_id,sheets,by_row,rate,connect):
    start=time.monotonic()
    targets=list(target_rows(sheets,by_row))
    if targets:
        with connect() as conn:
            knowledge.prepare(conn)
            refs,index=load_catalog(conn,targets[:MAX_TARGETS])
        facts=mf.Facts(mf.load(connect=connect) if os.getenv('MANUFACTURER_FACTS_ENABLED','1')=='1' else [])
        try:summary,groups,proposals=analyze(targets,refs,index,facts,rate)
        finally:code_tokens.cache_clear()
    else:
        summary,groups,proposals={'targets':0,'cards_analyzed':0,'proposals':0},[],[]
    summary['seconds']=round(time.monotonic()-start,2)
    from manufacturer_research import run as research
    try:summary['research']=research(proposals,connect=connect)
    except Exception as exc:
        log.warning('MANUFACTURER_RESEARCH failed: %s',type(exc).__name__)
        summary['research']={'state':'error'}
    with connect() as conn:
        knowledge.prepare(conn,True)
        # Fact tables are initialized by mf.load on the usual path.
        mf.init(conn);init(conn)
        conn.execute("""INSERT INTO procurement_bulk_runs(job_id,summary,groups,proposals)
            VALUES (%s,%s::jsonb,%s::jsonb,%s::jsonb)
            ON CONFLICT(job_id) DO UPDATE SET summary=EXCLUDED.summary,groups=EXCLUDED.groups,proposals=EXCLUDED.proposals""",
            (job_id,*[json.dumps(x,ensure_ascii=False) for x in (summary,groups,proposals)]))
    return {k:v for k,v in summary.items() if k!='categories'}


def latest(conn):
    if not knowledge.exists(conn,'procurement_bulk_runs'):return None
    return conn.execute("""SELECT b.job_id,b.summary,b.groups,b.proposals FROM procurement_bulk_runs b
        JOIN onliner_jobs j ON j.id=b.job_id WHERE j.state='completed' ORDER BY b.job_id DESC LIMIT 1""").fetchone()


def dashboard(offset=0,group_offset=0,*,connect=None):
    if type(offset) is not int or type(group_offset) is not int or not 0<=offset<=10000 or not 0<=group_offset<=10000:
        raise ValueError('Некорректная страница.')
    with knowledge.connection(connect) as conn:
        knowledge.prepare(conn)
        row=latest(conn)
        if not row:return dict(job_id=None,summary={},groups=[],proposals=[],total=0,groups_total=0)
        decided={r['proposal_id'] for r in conn.execute("SELECT proposal_id FROM procurement_bulk_decisions").fetchall()} if knowledge.exists(conn,'procurement_bulk_decisions') else set()
        newest=conn.execute('SELECT id,state FROM onliner_jobs ORDER BY id DESC LIMIT 1').fetchone()
        current=bool(newest and newest['id']==row['job_id'] and newest['state']=='completed')
        pending=[p for p in row['proposals'] if p['id'] not in decided]
        # Never expose raw quote/test internals to the client.
        visible=[]
        from manufacturer_research import cached,public_result
        page=pending[offset:8+offset]
        research=cached(conn,page)
        for p in page:
            visible.append(dict(p,blocked=not mf.safe_variant_fact(p['draft']) or (research.get(p['id']) or {}).get('state')=='contradicted',research=public_result(p,research.get(p['id'])),examples=[{k:v for k,v in e.items() if k not in ('target_data','offer_data')} for e in p['examples']]))
        return dict(job_id=row['job_id'],current=current,summary=row['summary'],groups=row['groups'][group_offset:group_offset+10],
                    proposals=visible,total=len(pending),groups_total=len(row['groups']))


def approve_batch(job_id,items,actor,*,connect=None):
    """Owner confirms each selected technical relation with its own source.
    Atomic batch, current run only, one fact per proposal, audit preserved.
    """
    if type(job_id) is not int or job_id<=0 or not isinstance(items,list) or not 1<=len(items)<=MAX_BATCH:
        raise ValueError('Выбери от 1 до 10 предложений.')
    if any(not isinstance(x,dict) or set(x)!={'id','source_url','evidence'} or
           not isinstance(x['id'],str) or not re.fullmatch(r'[0-9a-f]{64}',x['id']) for x in items):
        raise ValueError('Некорректное подтверждение.')
    if len({x['id'] for x in items})!=len(items):raise ValueError('Повтор предложения.')
    with knowledge.connection(connect) as conn:
        mf.prepare(conn)
        init(conn)
        row=latest(conn)
        if not row or row['job_id']!=job_id:raise ValueError('Сверка обновилась. Обнови аналитику.')
        # Do not approve from a superseded run even if bulk diagnostics failed
        # on the newer job or a new job is currently running.
        newest=conn.execute("SELECT id,state FROM onliner_jobs ORDER BY id DESC LIMIT 1").fetchone()
        if not newest or newest['id']!=job_id or newest['state']!='completed':
            raise ValueError('Есть более новая сверка. Нужен её результат.')
        proposals={p['id']:p for p in row['proposals']}
        active=[dict(mf.validate(r['data']),id=r['id']) for r in conn.execute(
            "SELECT id,data FROM manufacturer_facts WHERE active ORDER BY id LIMIT %s",(mf.MAX_FACTS+1,)).fetchall()]
        if len(active)+len(items)>mf.MAX_FACTS:raise ValueError('Лимит фактов.')
        out=[]
        for item in items:
            p=proposals.get(item['id'])
            if not p or conn.execute("SELECT 1 FROM procurement_bulk_decisions WHERE proposal_id=%s",(item['id'],)).fetchone():
                raise ValueError('Предложение уже подтверждено или изменилось.')
            data=mf.validate(dict(p['draft'],source_url=item['source_url'],evidence=item['evidence']))
            if not mf.safe_variant_fact(data):raise ValueError('Нельзя определить SIM/4G/5G только по названию семейства. Нужен отдельный заводской код.')
            from manufacturer_research import cached
            evidence_row=cached(conn,[p]).get(p['id'])
            if evidence_row and evidence_row['state']=='contradicted':raise ValueError('Найдено противоречащее техническое свидетельство. Подтверждение заблокировано.')
            if not data['source_url'].startswith('https://'):raise ValueError('Нужна ссылка производителя.')
            facts=mf.Facts(active)
            # Refuse overlapping code facts in the same model scope, even
            # when a different spelling was submitted through another UI.
            for e in p['examples']:
                t=e['target_data']
                if any(f['field']==data['field'] and
                       {literal(x) for x in f['selectors']} & {literal(x) for x in data['selectors']}
                       for f in facts.scoped(t)):
                    raise ValueError('Связь уже существует. Обнови аналитику.')
            trial=mf.Facts(active+[dict(data,id=-1)])
            if not p['examples'] or not all(any(f['id']==-1 for f in fp.verify(e['target_data'],e['offer_data'],trial))
                                            for e in p['examples']):
                raise ValueError('Повторная техническая проверка не пройдена.')
            # This confirms only the fact. The next sync must rediscover and
            # verify live supplier rows; no saved sample becomes a price.
            saved=conn.execute("INSERT INTO manufacturer_facts(data,actor_id) VALUES (%s::jsonb,%s) RETURNING *",
                               (json.dumps(data,ensure_ascii=False),actor)).fetchone()
            mf.audit(conn,saved,'accepted',actor)
            conn.execute("""INSERT INTO procurement_bulk_decisions(proposal_id,job_id,fact_id,actor_id,snapshot)
                VALUES (%s,%s,%s,%s,%s::jsonb)""",(p['id'],job_id,saved['id'],actor,json.dumps(p,ensure_ascii=False)))
            active.append(dict(data,id=saved['id']))
            out.append(saved['id'])
        return {'ids':out}
