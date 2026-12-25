"""Read-only replay of color failures. No changes to review or publication."""
from collections import Counter, defaultdict
import logging
import os
import json
import re
import time

from . import learning, pricing, supplier_index
from .scan_performance import ModelPrefixIndex

log = logging.getLogger(__name__)
REASON = 'цвет не подтверждён'


def alternative(name):
    """Unknown parenthetical phrases are hypotheses only, never learned here."""
    known = learning.supplier_color(name)
    if known:
        return known, 'known'
    phrases = re.findall(r'\(([A-Za-zА-Яа-яЁё]+(?:[ -][A-Za-zА-Яа-яЁё]+){0,2})\)', name)
    if len(phrases) == 1 and len(phrases[0]) >= 4:
        return pricing.cmp.nrm(phrases[0]), 'unverified_phrase'
    return None, None


def audit(rows, offers, rules, rate, deadline, focus_id=None, examples=None):
    accepted, denied = rules
    prefixes = ModelPrefixIndex()
    models = defaultdict(set)
    counts = Counter()
    groups = defaultdict(set)
    focus = Counter()
    targets = []
    for row in rows:
        meta = row['pricing']
        count = meta.get('rejection_reasons', {}).get(REASON, 0)
        if meta.get('status') != 'no_offer' or not count:
            continue
        category, model, color = row['category'], row['model'], row['color']
        lookup = row['catalog_lookup']
        i = len(targets)
        kind = pricing.cmp.category({'cat': category})
        base = pricing._attrs(pricing.cat.strip_color(model, color), kind)['base']
        targets.append((model, color, category, lookup, kind, base))
        counts['historical_pairs'] += count
        counts['target_rows'] += 1
        key = pricing.av.candidate_key(model, color)
        if key:
            models[key['model']].add(i)
        if kind in ('smartphone', 'tablet', 'headphones', 'watch'):
            if base.startswith(('apple iphone ', 'xiaomi redmi ', 'apple ipad ', 'apple airpods ',
                                'samsung galaxy ', 'tecno pova ')):
                prefixes.add(base.split(' ', 1)[1], i)
            if base.startswith('samsung galaxy '):
                prefixes.add('samsung ' + base.removeprefix('samsung galaxy '), i)
            prefixes.add(base, i)
    log.info('COLOR_AUDIT targets=%s', dict(counts))
    for offer in offers:
        if time.monotonic() > deadline:
            counts['partial'] = 1
            break
        counts['scanned'] += 1
        if counts['scanned'] % 25000 == 0:
            log.info('COLOR_AUDIT progress=%s', counts['scanned'])
        if not pricing.av.eligible_offer(offer):
            continue
        name = offer['original_name']
        payload = supplier_index.derive(name)
        key = payload['variant']
        selected = set(models.get(key['model'], ())) if key else set()
        for normalized in payload['names']:
            selected.update(prefixes.find(normalized))
        for i in selected:
            model, color, category, lookup, kind, base = targets[i]
            if kind not in ('smartphone', 'tablet', 'headphones', 'watch'):
                target = pricing.av.candidate_key(model, color)
                if not target or not key or not pricing.av.matches(target, key, check_ram=False):
                    continue
            if kind == 'smartphone' and pricing.identity.discovery_conflict(base, name):
                continue
            pid = str(lookup.get('product_id'))
            reason = pricing.offer_mismatch(offer, model, color, category, lookup, learned=accepted)
            if pid == focus_id:
                focus[reason or 'identity_ok'] += 1
            if reason not in (REASON, None):
                continue
            if reason == REASON:
                counts['current_color_pairs'] += 1
            cost = pricing.purchase(offer, rate)
            if not cost or not pricing.quote(cost, lookup['section_id'], rate):
                if not reason and pid == focus_id:
                    focus['ineligible'] += 1
                continue
            if not reason:
                groups['eligible_now'].add(pid)
                if pid == focus_id:
                    focus['eligible_now'] += 1
                continue
            alt, source = alternative(name)
            if not alt or not color:
                counts['unparsed'] += 1
                continue
            keys = learning.rule_keys(lookup, category, model, color, offer['supplier_id'])
            if not keys or any(alt in denied.get(k, ()) for k in keys) or learning.obvious_conflict(color, alt):
                counts['blocked'] += 1
                continue
            changed = learning.substitute_color(name, alt, color)
            if changed == name or pricing.offer_mismatch(dict(offer, original_name=changed),
                                                         model, color, category, lookup) is not None:
                counts['other_difference'] += 1
                continue
            if examples is not None and len(examples) < 5000 and len(name) <= 220:
                examples.append(dict(candidate_id=rows[i]['id'], pid=pid, base=base, target=color,
                                     color=alt, source=source, name=name,
                                     supplier_id=offer['supplier_id'], supplier=offer['supplier_name'],
                                     days=offer['delivery_workdays'], price=str(offer['price']),
                                     currency=offer['currency']))
            counts[source] += 1
            groups[source].add(pid)
    review = (groups['known'] | groups['unverified_phrase']) - groups['eligible_now']
    if examples is not None:
        examples[:] = [e for e in examples if e['pid'] in review]
    return dict(counts, focus=dict(focus), eligible_cards=len(groups['eligible_now']),
                review_cards=len(review), sample_ids=sorted(review)[:15])


def save_review(connect, job_id, examples):
    # Separate diagnostic snapshot, never update live approvals or supplier offers.
    with connect() as conn:
        conn.execute("SET LOCAL lock_timeout='3s'")
        conn.execute('''CREATE TABLE IF NOT EXISTS onliner_color_review_snapshot (
            job_id bigint PRIMARY KEY REFERENCES onliner_jobs(id) ON DELETE CASCADE,
            examples jsonb NOT NULL)''')
        conn.execute('''INSERT INTO onliner_color_review_snapshot(job_id,examples)
            VALUES (%s,%s::jsonb) ON CONFLICT(job_id) DO UPDATE SET examples=excluded.examples''',
            (job_id, json.dumps(examples)))
    pairs = Counter((e['base'],e['target'],e['color'],e['source']) for e in examples)
    for i in range(0,len(pairs),12):
        log.info('FINISH_PAIRS %s %s',job_id,json.dumps(pairs.most_common()[i:i+12],ensure_ascii=False))


def run(job_id, focus_id=None):
    time.sleep(15)
    examples = [] if os.getenv('ONLINER_COLOR_REVIEW_JOB') == str(job_id) else None
    from . import store
    try:
        with store.connect() as conn:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            conn.execute("SET LOCAL statement_timeout = '35s'")
            conn.execute("SET LOCAL lock_timeout = '2s'")
            job = conn.execute('SELECT id,state FROM onliner_jobs ORDER BY id DESC LIMIT 1').fetchone()
            if not job or job['id'] != job_id or job['state'] != 'completed':
                log.info('COLOR_AUDIT skipped: snapshot no longer current')
                return
            rate = conn.execute("""SELECT usd_sale_byn FROM bsb_exchange_rates
                WHERE rate_date=(now() AT TIME ZONE 'Europe/Minsk')::date""").fetchone()
            if not rate:
                log.info('COLOR_AUDIT skipped: no current quote')
                return
            rows = conn.execute("""SELECT id,category,model,color,catalog_lookup,pricing
                FROM onliner_candidates WHERE last_job_id=%s AND pricing->>'status'='no_offer'
                AND catalog_lookup->>'status'='exact'""", (job_id,)).fetchall()
            rules = learning.load_rules(conn.execute('SELECT * FROM onliner_color_learning').fetchall()
                        + conn.execute('SELECT * FROM onliner_supplier_color_learning').fetchall()
                        + conn.execute('SELECT category,family,colors FROM onliner_model_palettes').fetchall())
            with conn.cursor(name='color_audit') as cur:
                cur.itersize = 3000
                cur.execute(supplier_index.LEGACY_SQL)
                result = audit(rows, cur, rules, rate['usd_sale_byn'], time.monotonic()+1200, focus_id, examples)
        if examples is not None and not result.get('partial'):
            save_review(store.connect, job_id, examples)
        log.info('COLOR_AUDIT job=%s result=%s', job_id, result)
        from . import color_review
        groups = color_review.dashboard(True)['items']
        stats = {key:sum(bool(g.get(key)) for g in groups) for key in ('wide','covered')}
        stats['palette'] = sum(bool(g['palette'].get('colors')) for g in groups)
        stats['pending'] = sum(g['state']=='pending' and g['level']!='conflict' and not g['resolved'] and not g.get('covered') for g in groups)
        for level in ('conflict','ambiguous','verified','likely','check'):
            stats[level] = sum(g['level']==level for g in groups)
        log.info('COLOR_REVIEW stats=%s', stats)
        log.info('COLOR_REVIEW groups=%s resolved=%s allowed=%s', len(groups),
                 sum(g['resolved'] for g in groups),sum(g['allowed'] for g in groups))
    except Exception as exc:
        log.warning('COLOR_AUDIT failed: %s', type(exc).__name__)
