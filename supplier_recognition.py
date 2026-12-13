"""Bounded supplier-name discovery and persisted diagnostic samples.

Draft candidates never authorize a purchase. The legacy matcher is untouched.
A sample from the previous report measures retrieval, not identity accuracy.
"""
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
import heapq
import json
import math
import re
import time
import catalog_knowledge as knowledge

from product_matching import model_key, text_key, known_color_key
from canonical_catalog import explicit_capacity, literal
from reference_catalog import tokens

VERSION=3
MAX_QUERY=300
MAX_TOKENS=40
MAX_POSTING=3000
MAX_POOL=600
MAX_MODELS=8
MAX_VARIANTS=12
MAX_SAMPLE=120


@dataclass(frozen=True)
class Model:
    model_id: str
    category: str
    brand: str
    model: str
    terms: tuple

    @classmethod
    def from_row(cls,row):
        # Brand is not part of the intrinsic model. It is separate evidence.
        return cls(row['model_id'],row['category'],row['brand'],row['model'],
                   model_key(row['model']))


def adjacent(terms):
    # Discovery only. Preserve compound model codes and adjacent words;
    # reordered terms can still enter the pool through single-token postings.
    return set(zip(terms,terms[1:]))


class Index:
    """Bounded weighted retrieval over active drafts; never confirms identity."""
    def __init__(self, rows, rules=()):
        self.knowledge=knowledge.Knowledge(rules)
        self.models={}
        self.postings=defaultdict(set)
        self.pairs=defaultdict(set)
        self.brand_terms={}
        self.model_terms={}
        self.model_pairs={}
        self.category_keys={}
        self.brand_keys={}
        for row in rows:
            m=Model.from_row(row)
            if not m.terms:continue
            mid=m.model_id
            self.models[mid]=m
            self.model_terms[mid]=Counter(m.terms)
            self.brand_terms[mid]=Counter(model_key(m.brand))
            self.model_pairs[mid]=adjacent(m.terms)
            self.category_keys[mid]=text_key(m.category)
            self.brand_keys[mid]=text_key(m.brand)
            for token in set(m.terms)|set(self.brand_terms[mid]):
                self.postings[token].add(mid)
            for pair in self.model_pairs[mid]:
                self.pairs[pair].add(mid)
        self.single_brands={b for b in self.brand_keys.values() if b and ' ' not in b}
        total=len(self.models)
        # Corpus-specific weights: frequent labels are less discriminative.
        # Cap rare terms to avoid one typo overpowering a complete model.
        self.weights={t:min(5.0,1.0+math.log((total+1)/(len(ids)+1)))
                      for t,ids in self.postings.items()}
        self.pair_weights={p:min(5.0,1.0+math.log((total+1)/(len(ids)+1)))
                           for p,ids in self.pairs.items()}
        self.model_weight={mid:sum(self.weights[t]*n for t,n in mt.items())
                           for mid,mt in self.model_terms.items()}

    def candidates(self,name,*,limit=MAX_MODELS,category=None,brand=None,trace=None,supplier_id=None):
        """Trace reports a target's path but never influences retrieval/ranking."""
        if not 1<=limit<=MAX_MODELS:raise ValueError('Invalid candidate limit')
        terms=model_key(name)
        target=trace.get('target') if trace is not None else None
        if trace is not None:trace.update(stage='no_posting',rank=None,pool_clipped=False,output_clipped=False)
        if not terms or len(name)>MAX_QUERY or len(terms)>MAX_TOKENS:return [],False
        q=Counter(terms)
        qkeys=set(q)
        qp=adjacent(terms)
        words=[t for t in qkeys if not t.isdecimal() and len(t)>=2 and t in self.postings]
        # Single-letter model prefixes are valid when paired with a number,
        # e.g. A56. A lone number is never enough to retrieve a model.
        compound_pairs=[p for p in qp if p in self.pairs
                        and any(not t.isdecimal() for t in p)]
        alias,alias_rules=self.knowledge.alias_target(name,supplier_id)
        if alias not in self.models:alias,alias_rules=None,[]
        if not words and not compound_pairs and not alias:return [],False
        counts=set()
        if alias:counts.add(alias)
        clipped=False
        for p in sorted(compound_pairs,key=lambda p:(len(self.pairs[p]),p)):
            ids=self.pairs[p]
            if len(ids)<=MAX_POSTING:
                counts.update(ids)
            else:clipped=True
        for word in sorted(words,key=lambda t:(len(self.postings[t]),t)):
            ids=self.postings[word]
            if len(ids)<=MAX_POSTING:
                counts.update(ids)
                continue
            # Intersect with every other known query token, not just four
            # arbitrarily selected rare tokens. Work is bounded by MAX_TOKENS.
            for token in sorted(qkeys-{word}):
                other=self.postings.get(token)
                if not other:continue
                intersection=ids & other
                if len(intersection)<=MAX_POSTING:counts.update(intersection)
                else:clipped=True
            if len(qkeys)==1:clipped=True
        cat=text_key(category) if category else None
        brand_key=text_key(brand) if brand else None
        explicit_brands=self.single_brands & qkeys
        qweight=sum(self.weights.get(t,1.0)*n for t,n in q.items())
        # Only single-token brand hints are used here, and only as a soft
        # ranking feature: an omitted or ambiguous brand cannot veto discovery.
        def features(mid):
            mt=self.model_terms[mid]
            # Avoid building Counter objects, lists and residuals for every
            # candidate. Only the displayed eight need full explanations.
            common=[(t,min(n,q[t])) for t,n in mt.items() if t in q]
            shared=sum(n for _,n in common)
            lexical_count=sum(1 for t,_ in common if not t.isdecimal() and len(t)>=2)
            pair_hits=self.model_pairs[mid]&qp
            learned=mid==alias
            if not learned and (not shared or (not lexical_count and not pair_hits)):return None
            coverage=shared/len(self.models[mid].terms)
            if not learned and coverage<.40 and lexical_count<2 and not pair_hits:return None
            weight=sum(self.weights[t]*n for t,n in common)
            weighted_coverage=weight/self.model_weight[mid]
            missing_weight=self.model_weight[mid]-weight
            bt=self.brand_terms[mid]
            brand_seen=bool(bt) and all(q[t]>=n for t,n in bt.items())
            brand_other=bool(explicit_brands and self.brand_keys[mid] not in explicit_brands and not brand_seen)
            # q - mt - bt is equivalent to subtracting the matched brand
            # tokens from the already unmatched query weight.
            brand_overlap=sum(self.weights.get(t,1.0)*min(n,max(0,q[t]-mt[t]))
                              for t,n in bt.items() if t in q)
            extra_weight=max(0.0,qweight-weight-brand_overlap)
            pair_weight=sum(self.pair_weights[p] for p in pair_hits)
            score=(2.0*weight+.85*pair_weight+.8*weighted_coverage
                   -.30*missing_weight-.12*extra_weight
                   +1.25*brand_seen-2.0*brand_other)
            return score,shared,weighted_coverage,brand_seen,coverage,learned
        eligible=[]
        for mid in counts:
            if cat and self.category_keys[mid]!=cat:continue
            if brand_key and self.brand_keys[mid]!=brand_key:continue
            f=features(mid)
            if f is not None:eligible.append((mid,f))
        # All eligible candidates receive the same lightweight score before
        # the 600-entry pool cutoff; no expensive per-model fuzzy comparisons.
        # Thus a short generic title cannot monopolize a rough shortlist.
        if trace is not None and target in counts:trace['stage']='filtered'
        rank_key=lambda item:(-int(item[1][5]),-round(item[1][0],9),-item[1][1],-item[1][2],item[0])
        pool=heapq.nsmallest(MAX_POOL+1,eligible,key=rank_key)
        if trace is not None:
            trace['pool_clipped']=clipped or len(pool)>MAX_POOL
            if any(mid==target for mid,_ in eligible):
                trace['stage']='outside_pool'
                for rank,(mid,_) in enumerate(pool[:MAX_POOL],1):
                    if mid==target:
                        trace.update(stage='top8' if rank<=limit else 'below_top8',rank=rank)
                        break
            trace['output_clipped']=len(pool)>limit
        clipped=clipped or len(pool)>limit
        return [dict(model_id=mid,category=self.models[mid].category,brand=self.models[mid].brand,
                     model=self.models[mid].model,missing_model_tokens=list((self.model_terms[mid]-q).elements()),
                     remaining_tokens=list((q-self.model_terms[mid]-self.brand_terms[mid]).elements()),
                     brand_seen=f[3],coverage=round(f[4],3),score=round(f[0],3),
                     knowledge_rule_ids=alias_rules if f[5] else []) for mid,f in pool[:limit]],clipped


def color_evidence(name, model):
    # Remove tokens already accounted for by the model/brand; a model named
    # Black Shark must not be interpreted as a black product.
    remaining=Counter(text_key(name).split())-Counter(text_key(model['model']).split())-Counter(text_key(model['brand']).split())
    words=text_key(name).split()
    found=set()
    used=set()
    # Longest first: "sky blue" must not also be treated as plain blue.
    for size in (3,2,1):
        for i in range(len(words)-size+1):
            positions=set(range(i,i+size))
            part=words[i:i+size]
            if positions&used or any(remaining[t]<n for t,n in Counter(part).items()):continue
            color=known_color_key(' '.join(part))
            if color:
                found.add(color);used.update(positions)
                remaining.subtract(part)
    return next(iter(found)) if len(found)==1 else None


def variant_evidence(name, model, evidence):
    conflicts=[];missing=[];hints=[]
    capacity,_=explicit_capacity(literal(name))
    expected=evidence.get('capacity_gb_candidate')
    if expected is not None:
        if capacity is None:
            # Bare numbers are only hints, never interpreted as proven storage.
            if str(expected) in model['remaining_tokens']:hints.append('bare_capacity')
            missing.append('capacity')
        elif capacity!=expected:conflicts.append('capacity')
    elif capacity is not None:missing.append('catalog_capacity')
    color=color_evidence(name,model)
    expected_color=evidence.get('literal_color')
    if expected_color:
        if color is None:missing.append('color')
        elif color!=expected_color:conflicts.append('color')
    elif color is not None:missing.append('catalog_color')
    if evidence.get('unresolved_variant_label'):
        missing.append('unresolved_catalog_label')
    if model['missing_model_tokens']:missing.append('model_tokens')
    if not model['brand_seen']:missing.append('brand')
    # Never infer eSIM/dual eSIM, generation, connectors or marketing palette.
    if model['remaining_tokens']:missing.append('unverified_supplier_tokens')
    return dict(status='conflict' if conflicts else 'review',conflicts=conflicts,missing=missing,hints=hints)


def connection(connect):
    if connect is None:
        from onliner.store import connect
    return connect()


def _index(conn,*,learned=False):
    rows=conn.execute("""SELECT m.model_id,m.category,m.brand,m.model
        FROM product_model_drafts m WHERE EXISTS (
            SELECT 1 FROM product_variant_drafts v JOIN product_draft_source_links l USING(variant_id)
            WHERE v.model_id=m.model_id)""").fetchall()
    return Index(rows,knowledge.load(conn) if learned else ())


def _prepare(conn,readonly=True):
    if readonly:conn.execute("SET TRANSACTION READ ONLY")
    conn.execute("SET LOCAL statement_timeout = '15s'")
    conn.execute("SET LOCAL lock_timeout = '3s'")


def _has_drafts(conn):
    return bool(conn.execute("SELECT to_regclass('product_model_drafts') AS name").fetchone()['name'])


def _variants(conn, model_ids):
    if not model_ids:return {}
    # Rank by source count only for display. Never make a match decision from
    # the truncated variant list.
    rows=conn.execute("""SELECT * FROM (
        SELECT v.model_id,v.variant_id,v.evidence,
            count(*) AS observations, row_number() OVER (PARTITION BY v.model_id
                ORDER BY count(*) DESC,v.variant_id) AS rank
        FROM product_variant_drafts v JOIN product_draft_source_links l USING(variant_id)
        WHERE v.model_id=ANY(%s) GROUP BY v.variant_id
        ) ranked WHERE rank<=%s ORDER BY model_id,rank""",(model_ids,MAX_VARIANTS+1)).fetchall()
    grouped=defaultdict(list)
    for row in rows:grouped[row['model_id']].append(row)
    return grouped


def describe(conn,index,name,category=None,brand=None,supplier_id=None):
    models,clipped=index.candidates(name,category=category,brand=brand,supplier_id=supplier_id)
    facts=index.knowledge.matches(name,supplier_id)
    variants=_variants(conn,[m['model_id'] for m in models])
    for m in models:
        m['knowledge_facts']=[dict(id=r['id'],field=r['field'],value=r['canonical_value'],phrase=r['phrase'])
                              for r in facts if r['kind']=='attribute' and r['model_id']==m['model_id']][:10]
        candidates=variants.get(m['model_id'],[])
        m['variants_truncated']=len(candidates)>MAX_VARIANTS
        evaluated=[]
        for row in candidates[:MAX_VARIANTS]:
            ev=variant_evidence(name,m,row['evidence'])
            evaluated.append(dict(variant_id=row['variant_id'],evidence=row['evidence'],**ev))
        evaluated.sort(key=lambda r:(len(r['conflicts']),len(r['missing']),r['variant_id']))
        m['variants']=evaluated[:3]
    return dict(name=name,status='review' if models else 'not_found',models=models,truncated=clipped)


def recognize(name,*,category=None,brand=None,supplier_id=None,connect=None):
    if not name or len(name)>MAX_QUERY:raise ValueError('Название до 300 символов')
    started=time.monotonic()
    with connection(connect) as conn:
        _prepare(conn)
        if not _has_drafts(conn):return dict(name=name,status='no_catalog',models=[],truncated=False)
        index=_index(conn,learned=True)
        result=describe(conn,index,name,category,brand,supplier_id)
    result['seconds']=round(time.monotonic()-started,3)
    return result


def sample_cases(rows,limit=MAX_SAMPLE):
    """Stratified bounded sample from actual failed procurement examples."""
    buckets=defaultdict(deque)
    seen=set()
    for row in rows:
        lookup=row['catalog_lookup'] or {}
        p=row['pricing'] or {}
        pid=str(lookup.get('product_id') or '')
        sid=str(lookup.get('section_id') or '')
        mid=str(lookup.get('manufacturer_id') or '')
        if not pid or not sid or not mid:continue
        for ex in p.get('fast_rejection_examples',[])+p.get('rejection_examples',[])+p.get('confirmed_examples',[]):
            name=str(ex.get('name') or '').strip()
            if not name or len(name)>MAX_QUERY:continue
            key=(sid,mid,pid,name)
            if key in seen:continue
            seen.add(key)
            reason=str(ex.get('reason') or p.get('failure_stage') or 'unknown')
            case=dict(name=name,supplier=str(ex.get('supplier') or ''),category=row['category'],
                      target=row['model'],target_color=row['color'],scope=f'{sid}/{mid}',pid=pid,
                      legacy_reason=reason,days=ex.get('days'),official_title=lookup.get('title'),
                      failure_stage=p.get('failure_stage'),example_price=ex.get('price'),example_currency=ex.get('currency'))
            buckets[(row['category'],reason)].append(case)
    out=[]
    while buckets and len(out)<limit:
        for key in list(buckets):
            out.append(buckets[key].popleft())
            if not buckets[key]:del buckets[key]
            if len(out)>=limit:break
    return out


def _target_models(conn):
    return {(r['scope'],r['external_id']):r['model_id'] for r in conn.execute(
        """SELECT l.scope,l.external_id,v.model_id
            FROM product_draft_source_links l JOIN product_variant_drafts v USING(variant_id)
            WHERE l.source='onliner'""").fetchall()}


def evaluate_cases(index,cases,targets,suppliers=None):
    counts=Counter()
    examples=[]
    for case in cases:
        target=targets.get((case['scope'],case['pid']))
        trace={'target':target}
        models,clipped=index.candidates(case['name'],trace=trace,supplier_id=(suppliers or {}).get(case.get('supplier')))
        ids=[m['model_id'] for m in models]
        if not target:status='target_not_in_drafts'
        elif target in ids:status='target_top1' if ids[0]==target else 'target_top8'
        elif models:status='target_not_retrieved'
        else:status='no_candidates'
        counts[status]+=1
        if any(m.get('knowledge_rule_ids') for m in models):counts['knowledge_used']+=1
        if clipped:counts['bounded_results']+=1
        if trace['pool_clipped']:counts['pool_limited']+=1
        if trace['output_clipped']:counts['output_limited']+=1
        if target and status not in ('target_top1','target_top8'):
            counts['miss_'+trace['stage']]+=1
        # Retain all sampled cases (bounded by MAX_SAMPLE) for later learning;
        # no approval or alias is written.
        examples.append(dict(case,status=status,trace=trace,options=[
            {k:m[k] for k in ('model_id','brand','model','category','missing_model_tokens','remaining_tokens')}
            for m in models[:3]],target_model_id=target))
    return dict(counts),examples


def compare_replay(baseline,examples):
    """Paired metrics only for unchanged target group IDs. Catalogue may evolve."""
    old=baseline['examples']
    if len(old)!=len(examples):raise ValueError('Размер контрольной выборки изменился.')
    result=Counter()
    for before,after in zip(old,examples):
        if any(before.get(k)!=after.get(k) for k in ('scope','pid','name')):
            raise ValueError('Контрольные строки изменились.')
        if not before.get('target_model_id') or before['target_model_id']!=after.get('target_model_id'):
            result['changed_targets']+=1
            continue
        result['comparable']+=1
        b=before['status'] in ('target_top1','target_top8')
        a=after['status'] in ('target_top1','target_top8')
        result['before_top8']+=int(b)
        result['after_top8']+=int(a)
        result['before_top1']+=int(before['status']=='target_top1')
        result['after_top1']+=int(after['status']=='target_top1')
        result['improved']+=int(a and not b)
        result['regressed']+=int(b and not a)
    return dict(result,baseline_run_id=baseline['id'])


def run_sample(*,connect=None,replay=False,learned=False):
    started=time.monotonic()
    with connection(connect) as conn:
        _prepare(conn,readonly=False)
        conn.execute("SELECT pg_advisory_xact_lock(742901683)")
        if not _has_drafts(conn):raise ValueError('Сначала построй модели и модификации.')
        baseline=None
        if replay:
            exists=conn.execute("SELECT to_regclass('product_recognition_runs') AS name").fetchone()['name']
            if not exists:raise ValueError('Нет сохранённого исходного теста.')
            baseline=conn.execute("""SELECT id,job_id,summary,examples FROM product_recognition_runs
                WHERE summary->>'version'='1' ORDER BY id LIMIT 1""").fetchone()
            if not baseline:raise ValueError('Нет сохранённого теста версии 1.')
            # Keep the original cases even after new Onliner jobs clear the
            # review queue. Never choose cases based on the new ranker.
            cases=baseline['examples']
            job_id=baseline['job_id']
            report_rows=baseline['summary']['report_rows']
        else:
            job=conn.execute("SELECT id,state FROM onliner_jobs ORDER BY id DESC LIMIT 1").fetchone()
            if not job or job['state']!='completed':raise ValueError('Нужна последняя завершённая сверка.')
            job_id=job['id']
            rows=conn.execute("""SELECT category,model,color,catalog_lookup,pricing FROM onliner_candidates
                WHERE last_job_id=%s AND catalog_lookup->>'status'='exact'
                AND pricing->>'status'='no_offer' ORDER BY category,id LIMIT 3000""",(job_id,)).fetchall()
            cases=sample_cases(rows)
            report_rows=len(rows)
        index=_index(conn,learned=learned)
        suppliers={}
        if learned:
            names=list({c['supplier'] for c in cases if c.get('supplier')})
            if names:suppliers={r['name']:r['id'] for r in conn.execute('SELECT id,name FROM suppliers WHERE name=ANY(%s)',(names,)).fetchall()}
        counts,examples=evaluate_cases(index,cases,_target_models(conn),suppliers)
        summary=dict(version=VERSION,job_id=job_id,sampled=len(cases),report_rows=report_rows,
                     counts=counts,learned=learned,seconds=round(time.monotonic()-started,2))
        if baseline:
            summary['comparison']=compare_replay(baseline,examples)
        conn.execute("""CREATE TABLE IF NOT EXISTS product_recognition_runs (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            job_id bigint NOT NULL, summary jsonb NOT NULL, examples jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now())""")
        conn.execute("""INSERT INTO product_recognition_runs(job_id,summary,examples)
            VALUES (%s,%s::jsonb,%s::jsonb)""",(job_id,json.dumps(summary),json.dumps(examples,ensure_ascii=False)))
        return summary


def last_sample(*,connect=None):
    with connection(connect) as conn:
        _prepare(conn)
        if not conn.execute("SELECT to_regclass('product_recognition_runs') AS name").fetchone()['name']:return None,[]
        row=conn.execute("""SELECT summary,examples FROM product_recognition_runs ORDER BY id DESC LIMIT 1""").fetchone()
        return (row['summary'],row['examples']) if row else (None,[])
