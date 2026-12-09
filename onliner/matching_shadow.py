"""Read-only adapter between legacy Onliner extraction and shared matching core.

Shadow results never change the legacy status/product_id or publication decisions.
"""
import re
from collections import Counter

from product_matching import Candidate, CandidateIndex, ProductIdentity, compare
from . import product_identity as legacy_identity
from .sim_types import split_sim

VERSION = 'v1'
_REGION = re.compile(r'\b(?:china|chinese|cn|китайская|китайский|китай|global|international|международная|международный|глобальная|глобальный|eu|европейская|европейский|india|indian|индийская|индийский)\b', re.I)


def from_catalog_attrs(raw, attrs, color):
    # Do not silently turn absent SIM/region into positive evidence.
    sim, _ = split_sim(raw)
    apple = attrs.get('base','').startswith('apple iphone ')
    region = attrs.get('region') if _REGION.search(raw) or '🇨🇳' in raw else None
    return ProductIdentity.from_fields(
        'smartphone', attrs.get('base'), storage=attrs.get('storage'),
        ram=attrs.get('ram'), color=color, radio=attrs.get('radio'),
        sim=sim if apple else None, region=region,
        codes=legacy_identity.factory_codes(raw))


def required_fields(identity):
    # Keep the existing business policy for Android SIM. Require documented
    # iPhone SIM and Android RAM; missing evidence stays in review.
    apple = identity.model[:2] == ('apple','iphone')
    return ('storage','color','sim') if apple else ('storage','color','ram')


def index_entry(index, pid, title, raw, attrs, color):
    index.add(Candidate(str(pid), title, from_catalog_attrs(raw, attrs, color)))


def evaluate(index, raw, attrs, color, check_deadline=lambda: None):
    query = from_catalog_attrs(raw, attrs, color)
    result = index.find(query, required=required_fields(query), check_deadline=check_deadline)
    result['version'] = VERSION
    return result


def summarize(sheets):
    counts, reasons = Counter(), Counter()
    examples = []
    for title, rows in sheets:
        if title not in ('Можно добавить','Проверить','Уже на Onliner') or not rows:
            continue
        if 'Результат поиска в каталоге' not in rows[0]:
            continue
        col = rows[0].index('Результат поиска в каталоге')
        for row in rows[1:]:
            old = row[col]
            new = old.get('matching_shadow')
            if not new:
                continue
            counts['evaluated'] += 1
            old_status, new_status = old.get('status'), new['status']
            if old_status == new_status == 'exact':
                key = 'same_exact' if str(old.get('product_id')) == str(new.get('product_id')) else 'different_id'
            elif old_status != 'exact' and new_status == 'exact':
                key = 'new_exact'
            elif old_status == 'exact':
                key = 'old_exact_needs_review'
            elif new_status == 'ambiguous' and old_status == 'not_found':
                key = 'new_review'
            else:
                key = 'other'
            counts[key] += 1
            if key not in ('same_exact','other'):
                options = new.get('options', [])
                if options:
                    reasons.update(options[0].get('missing', []))
                    reasons.update(options[0].get('conflicts', []))
                if len(examples) < 20:
                    examples.append({'model':str(row[1])[:160],'color':str(row[2])[:60],
                                     'old':old_status,'new':new_status,'kind':key,
                                     'old_id':old.get('product_id'),'new_id':new.get('product_id'),
                                     'top':options[:2]})
    return dict(counts), dict(reasons.most_common()), examples
