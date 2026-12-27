"""Bounded procurement shadow using reviewed literal pairs and explicit rules.

Never modify legacy candidate rows, pricing, supplier counts or publication.
A human same_variant label is evidence for review, not exact SKU proof.
"""
from collections import Counter, defaultdict
from decimal import Decimal
import logging
import os
import time
import re
from canonical_catalog import literal
from product_matching import known_color_key
import catalog_knowledge as knowledge
import review_quality
from . import availability as av, pricing, product_identity as identity

log=logging.getLogger(__name__)
MAX_REVIEWS=500
MAX_RULES=20
MAX_OFFERS=50
MAX_SECONDS=35

BASE="""SELECT o.original_name,o.supplier_id,o.price,o.price_with_vat,o.currency,
       o.tax_status,o.condition_tags,s.name AS supplier_name,s.delivery_workdays,o.updated_at AS offer_updated_at
       FROM offers o JOIN suppliers s ON s.id=o.supplier_id
       WHERE o.updated_at >= now()-s.validity_hours*interval '1 hour'
       AND o.price>0 AND o.currency IN ('USD','BYN')"""
PAIR_SQL=BASE+" AND o.supplier_id=%s AND o.original_name=%s ORDER BY o.price,o.original_name LIMIT %s"
RULE_SQL=BASE+" AND (%s=0 OR o.supplier_id=%s) AND o.original_name ILIKE %s ESCAPE '\\' ORDER BY o.price,o.supplier_id,o.original_name LIMIT %s"


def enabled():
    return os.getenv('PROCUREMENT_SHADOW_ENABLED','1')=='1'


def scope(lookup):
    sid=lookup.get('section_id')
    mid=lookup.get('manufacturer_id')
    pid=lookup.get('product_id')
    return (f'{sid}/{mid}',str(pid)) if sid and mid and pid else None


def key(category,model,color,scoped):
    return (*scoped,literal(category),literal(model),literal(color)) if scoped else None


def target_rows(sheets):
    out={}
    for title,lines in sheets:
        if title not in ('Можно добавить','Проверить') or not lines:continue
        header=lines[0]
        if 'Рекомендация цены' not in header:continue
        lc=header.index('Результат поиска в каталоге')
        pc=header.index('Рекомендация цены')
        for row in lines[1:]:
            lookup=row[lc];p=row[pc]
            if lookup.get('status')!='exact' or p.get('status')!='no_offer':continue
            k=key(row[0],row[1],row[2],scope(lookup))
            if k:
                out[k]=dict(category=row[0],model=row[1],color=row[2],lookup=lookup,
                            legacy_stage=p.get('failure_stage'))
    return out


def load(conn,targets):
    from supplier_recognition import _target_models
    mids=_target_models(conn) if knowledge.exists(conn,'product_draft_source_links') else {}
    for k,t in targets.items():t['model_id']=mids.get(k[:2])
    reviews=[]
    if knowledge.exists(conn,'product_review_decisions'):
        reviews=conn.execute("""SELECT case_key,revision,snapshot FROM product_review_decisions
            WHERE label='same_variant' ORDER BY updated_at DESC,case_key LIMIT %s""",(MAX_REVIEWS+1,)).fetchall()
    rules=knowledge.load(conn) if mids else []
    return reviews,rules


def review_target(review,targets):
    c=review['snapshot']
    k=key(c.get('category'),c.get('target'),c.get('target_color'),
          (str(c.get('scope')),str(c.get('pid'))))
    t=targets.get(k)
    if not t or not t.get('model_id') or t['model_id']!=c.get('target_model_id'):return None,None
    if type(c.get('supplier_id')) is not int or c['supplier_id']<=0 or not c.get('name'):return None,None
    return k,t


def physical_check(t,offer):
    """Reject clear contradictions; unknown values remain unknown."""
    name=offer['original_name']
    if not av.eligible_offer(offer):return 'ineligible'
    kind=pricing.cmp.category({'cat':t['category']})
    p=pricing._parse_cached(identity.normalize_device_name(name,kind))
    if p.get('warnings') or p.get('product_role')!='device' or set(p.get('condition') or ())&{'used','refurbished','activated','as_is'}:
        return 'condition_or_ambiguity'
    if identity.conflicting_codes(t['model'],name) or identity.conflicting_codes(t['lookup'].get('title') or '',name):
        return 'factory_code'
    check=review_quality.compare(dict(target=t['model'],name=name,category=t['category']),
                                 {'title':t['lookup'].get('title'),'source':'current_lookup'})
    if check['conflicts']:return 'explicit_conflict'
    if check['warnings']:return 'needs_clarification'
    return None


def color_rewrite(t,offer,rule):
    """Only explicit color rule, correct scope and target color, one literal span."""
    if rule['kind']!='attribute' or rule['field']!='color':return None
    target=known_color_key(t['color'])
    if not target or target!=known_color_key(rule['canonical_value']):return None
    # Match raw text, not a fuzzy substring. Do not remove technical words.
    name=offer['original_name']
    pattern=re.compile(r'(?<!\w)'+re.escape(rule['phrase'])+r'(?!\w)',re.I)
    matches=list(pattern.finditer(name))
    if len(matches)!=1:return None
    from .learning import supplier_color
    detected=supplier_color(name)
    source=known_color_key(rule['phrase'])
    if not source or not detected or known_color_key(detected)!=source:
        return None
    m=matches[0]
    return dict(offer,original_name=name[:m.start()]+t['color']+name[m.end():])


def evaluate(t,offer,rate,learned,*,review=None,rule=None,facts=None,fact_only=False,conflict_fields=None):
    from . import fact_procurement as fp, retail_stock
    # The secondary verifier may enrich identity, not bypass live retail stock.
    if retail_stock.is_retail(offer.get('supplier_name')):
        return 'retail_stock_unconfirmed',None
    if facts is not None:
        contradictions=fp.conflicts(t,offer['original_name'],facts)
        if contradictions:
            if conflict_fields is not None:conflict_fields.extend(contradictions)
            return 'manufacturer_color_conflict' if contradictions==['color'] else 'independent_conflict',None
    blocked=physical_check(t,offer)
    if blocked:return blocked,None
    days=offer.get('delivery_workdays')
    if days is None or not 0<=days<=2:return 'delivery',None
    p=pricing.purchase(offer,rate)
    if not p:return 'tax_or_price',None
    q=pricing.quote(p,t['lookup']['section_id'],rate)
    if not q:return 'tariff',None
    reason=pricing.offer_mismatch(offer,t['model'],t['color'],t['category'],t['lookup'],learned=learned)
    kind='strict_verified' if reason is None else 'reviewed_quote' if review else 'rule_review'
    if reason is not None and rule:
        changed=color_rewrite(t,offer,rule)
        if changed and not pricing.offer_mismatch(changed,t['model'],t['color'],t['category'],t['lookup'],learned=learned):
            kind='color_rule_verified'
    used_facts=[]
    if facts and reason is not None:
        matched=facts.matched(t,offer['original_name'])
        used_facts=fp.verify(t,offer,facts)
        if used_facts:
            kind='manufacturer_verified'
        elif matched:
            used_facts=fp.proof_rows(matched)
            if fact_only:kind='manufacturer_review'
    if fact_only and kind not in ('strict_verified','manufacturer_verified','manufacturer_review'):
        return 'fact_no_match',None
    # Quote always retains raw live original title/price, never edited title.
    data=dict(kind=kind,model=t['model'],color=t['color'],category=t['category'],
              product_id=str(t['lookup']['product_id']),supplier=offer['supplier_name'],
              supplier_id=offer['supplier_id'],name=offer['original_name'],days=days,
              cost_byn=q['cost_byn'],recommended_byn=q['recommended_byn'],
              old_stage=t['legacy_stage'],legacy_reason=reason,
              case_key=review['case_key'] if review else None,
              rule_id=rule['id'] if rule else None,
              facts=used_facts)
    if kind=='manufacturer_verified':
        data['_quote']=dict(q,manufacturer_proof=used_facts,verification='manufacturer_facts')
    return kind,data


def query(connect,sql,params):
    with connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute("SET LOCAL statement_timeout = '4s'")
        conn.execute("SET LOCAL lock_timeout = '2s'")
        return conn.execute(sql,params).fetchall()


def run(sheets,rate,learned,connect,*,verified=None):
    start=time.monotonic()
    counts=Counter()
    targets=target_rows(sheets)
    if not targets or not pricing.positive(rate):
        return dict(targets=len(targets),counts={},examples=[],seconds=0.0)
    with connect() as conn:
        knowledge.prepare(conn)
        reviews,rules=load(conn,targets)
    from manufacturer_facts import Facts,load as load_facts
    facts=Facts([])
    if os.getenv('MANUFACTURER_FACTS_ENABLED','1')=='1':
        try:
            fact_rows=load_facts(connect=connect)
            facts=Facts(fact_rows)
            counts['manufacturer_facts']=len(fact_rows)
        except Exception as exc:
            counts['manufacturer_fact_error']=1
            log.warning('MANUFACTURER_FACTS load: %s',type(exc).__name__)
    counts['review_limit']=int(len(reviews)>MAX_REVIEWS)
    counts['active_rules']=len(rules)
    best={}
    independent=Counter()
    from . import fact_procurement as fp
    priority={'strict_verified':0,'manufacturer_verified':1,'color_rule_verified':2,'reviewed_quote':3,'manufacturer_review':4,'rule_review':5}
    def add(k,t,offer,**proof):
        counts['offers_checked']+=1
        fields=[]
        status,result=evaluate(t,offer,rate,learned,facts=facts,conflict_fields=fields,**proof)
        counts[status]+=1
        independent.update(fields)
        if not result:return
        q=result.pop('_quote',None)
        if q is not None and verified is not None:
            item=verified.setdefault(k,dict(quote=q,suppliers=set()))
            item['suppliers'].add(q['supplier_id'])
            if fp.quote_rank(q)<fp.quote_rank(item['quote']):item['quote']=q
        old=best.get(k)
        rank=lambda r:(priority[r['kind']],Decimal(r['cost_byn']),r['days'],str(r['supplier_id']),r['name'])
        if old is None or rank(result)<rank(old):best[k]=result
    def expired():
        if time.monotonic()-start>=MAX_SECONDS:
            counts['time_limit']=1
            return True
        return False
    for review in reviews[:MAX_REVIEWS]:
        if expired():break
        k,t=review_target(review,targets)
        if not t:counts['review_not_current_target']+=1;continue
        c=review['snapshot']
        check=review_quality.compare(c,{'title':t['lookup'].get('title'),'source':'current_lookup'})
        if check['conflicts'] or check['warnings']:
            counts['review_conflict']+=1;continue
        counts['review_current_target']+=1
        try:offers=query(connect,PAIR_SQL,(c['supplier_id'],c['name'],MAX_OFFERS+1))
        except Exception as exc:
            counts['query_errors']+=1;log.warning('PROCUREMENT_SHADOW pair query: %s',type(exc).__name__);continue
        offers=[o for o in offers if o['supplier_name']==c.get('supplier')]
        if not offers:counts['review_offer_missing']+=1;continue
        if len(offers)>MAX_OFFERS:counts['offer_limit']+=1
        for offer in offers[:MAX_OFFERS]:add(k,t,offer,review=review)
    by_model=defaultdict(list)
    for k,t in targets.items():
        if t.get('model_id'):by_model[t['model_id']].append((k,t))
    applicable=[r for r in rules if r['model_id'] in by_model]
    counts['applicable_rules']=len(applicable)
    counts['rule_limit']=int(len(applicable)>MAX_RULES)
    matcher=knowledge.Knowledge(rules)
    for rule in applicable[:MAX_RULES]:
        if expired():break
        # SQL retrieves a literal substring only; exact rule matching is
        # checked again by Knowledge. Limits and timeouts are explicit.
        phrase=rule['phrase']
        escaped=phrase.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
        sid=rule['supplier_id']
        try:offers=query(connect,RULE_SQL,(sid,sid,'%'+escaped+'%',MAX_OFFERS+1))
        except Exception as exc:
            counts['query_errors']+=1;log.warning('PROCUREMENT_SHADOW rule query: %s',type(exc).__name__);continue
        if len(offers)>MAX_OFFERS:counts['offer_limit']+=1
        # Check all active aliases, not just this rule, for overlap.
        for offer in offers[:MAX_OFFERS]:
            if expired():break
            matches=matcher.matches(offer['original_name'],offer['supplier_id'])
            if not any(r['id']==rule['id'] for r in matches):continue
            alias_targets={r['model_id'] for r in matches if r['kind']=='model_alias'}
            if alias_targets and alias_targets!={rule['model_id']}:
                counts['rule_conflict']+=1;continue
            if rule['kind']=='attribute':
                values={r['canonical_value'] for r in matches if r['model_id']==rule['model_id'] and r['kind']=='attribute' and r['field']==rule['field']}
                if len(values)>1:counts['rule_conflict']+=1;continue
            for k,t in by_model[rule['model_id']]:
                if expired():break
                add(k,t,offer,rule=rule)
    # Separate bounded pass over confirmed literal manufacturer selectors,
    # including cards outside the human review sample. No million-row scan.
    fact_start=time.monotonic()
    fact_groups=defaultdict(dict)
    for k,t in targets.items():
        for f in facts.scoped(t):
            if f['mode']=='palette':continue
            for selector in f['selectors']:
                fact_groups[selector][k]=t
    counts['manufacturer_selectors']=len(fact_groups)
    for selector,group in list(fact_groups.items())[:24]:
        if time.monotonic()-fact_start>=25:
            counts['manufacturer_time_limit']=1;break
        escaped=selector.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
        try:offers=query(connect,RULE_SQL,(0,0,'%'+escaped+'%',MAX_OFFERS+1))
        except Exception as exc:
            counts['manufacturer_query_errors']+=1
            log.warning('MANUFACTURER_FACTS query: %s',type(exc).__name__);continue
        if len(offers)>MAX_OFFERS:counts['manufacturer_offer_limit']+=1
        for offer in offers[:MAX_OFFERS]:
            for k,t in group.items():
                if time.monotonic()-fact_start>=25:break
                if facts.matched(t,offer['original_name']):
                    add(k,t,offer,fact_only=True)
    counts['manufacturer_selector_limit']=int(len(fact_groups)>24)
    totals=Counter(v['kind'] for v in best.values())
    result=sorted(best.values(),key=lambda x:(priority[x['kind']],Decimal(x['cost_byn']),x['product_id']))
    return dict(targets=len(targets),counts=dict(counts),independent_conflicts=dict(independent),cards=dict(totals),examples=result[:20],
                examples_total=len(result),seconds=round(time.monotonic()-start,2))


