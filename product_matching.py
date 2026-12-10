"""Source-independent product identity and bounded candidate retrieval.

No prices, database, network, or publication decisions belong in this module.
A similarity score is for discovery only, never evidence of exact identity.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
import re
import unicodedata


def text_key(value):
    text = unicodedata.normalize('NFKC', str(value or '')).casefold().replace('ё', 'е')
    return ' '.join(re.findall(r'[^\W_]+', text, flags=re.UNICODE))


def model_key(value):
    # Split letter/digit boundaries for A56 / A 56 and GT7 / GT 7.
    # Preserve all words, order, suffixes and numbers; + is a variant tier.
    value = str(value or '').replace('+', ' plus ')
    return tuple(re.findall(r'[^\W\d_]+|\d+', text_key(value)))


# Literal language aliases only. Never collapse marketing shades into basic colors.
_COLOR_GROUPS = (
    ('black','черный','черная','черное','blk'),
    ('white','белый','белая','белое'),
    ('blue','синий','синяя'), ('light blue','голубой','голубая','sky blue'),
    ('dark blue','темно синий','темно синяя'), ('green','зеленый','зеленая'),
    ('red','красный','красная'), ('yellow','желтый','желтая'),
    ('orange','оранжевый','оранжевая'), ('pink','розовый','розовая'),
    ('purple','фиолетовый','фиолетовая'), ('lilac','сиреневый','сиреневая'),
    ('gray','grey','серый','серая'), ('silver','серебристый','серебристая'),
    ('graphite','графит','графитовый','графитовая'),
    ('gold','золотой','золотистый','золотистая'), ('beige','бежевый','бежевая'),
    ('brown','коричневый','коричневая'), ('teal','бирюзовый','бирюзовая'),
    ('ultramarine','ультрамарин'), ('natural titanium','природный титан'),
    ('desert titanium','пустынный титан'), ('black titanium','черный титан'),
    ('white titanium','белый титан'), ('blue titanium','синий титан'),
)
_COLOR_KEYS = {text_key(alias): group[0] for group in _COLOR_GROUPS for alias in group}


def color_key(value):
    key = text_key(value)
    return _COLOR_KEYS.get(key, key) or None


def known_color_key(value):
    return _COLOR_KEYS.get(text_key(value))


@dataclass(frozen=True)
class ProductIdentity:
    category: str
    model: tuple
    storage: int | None = None
    ram: int | None = None
    color: str | None = None
    radio: str | None = None
    sim: str | None = None
    region: str | None = None
    connectivity: str | None = None
    anc: str | None = None
    codes: frozenset = frozenset()
    blocked: bool = False

    @classmethod
    def from_fields(cls, category, base, *, storage=None, ram=None, color=None,
                    radio=None, sim=None, region=None, connectivity=None,
                    anc=None, codes=(), blocked=False):
        return cls(category, model_key(base), storage, ram, color_key(color),
                   radio, sim, region, connectivity, anc,
                   frozenset(text_key(code).replace(' ', '') for code in codes if code),
                   bool(blocked))


@dataclass(frozen=True)
class Evidence:
    status: str
    conflicts: tuple
    missing: tuple


FIELDS = ('storage','ram','color','radio','sim','region','connectivity','anc')


def compare(first, second, *, required=('storage','color')):
    conflicts, missing = [], []
    if first.blocked or second.blocked:
        conflicts.append('condition_or_type')
    if first.category != second.category:
        conflicts.append('category')
    if not first.model or not second.model:
        missing.append('model')
    elif first.model != second.model:
        conflicts.append('model')
    if first.codes and second.codes and first.codes.isdisjoint(second.codes):
        conflicts.append('factory_code')
    for field in FIELDS:
        a, b = getattr(first, field), getattr(second, field)
        if a is not None and b is not None:
            if a != b:
                conflicts.append(field)
        elif a is not None or b is not None or field in required:
            missing.append(field)
    return Evidence('conflict' if conflicts else 'uncertain' if missing else 'exact',
                    tuple(conflicts), tuple(missing))


def _grams(model):
    # Keep word boundaries: generation and suffixes are still scored separately.
    s = ' '.join(model)
    return frozenset(s[i:i+3] for i in range(len(s)-2))


@dataclass(frozen=True)
class Candidate:
    product_id: str
    title: str
    identity: ProductIdentity


class CandidateIndex:
    """Exact model lookup plus capped trigram retrieval for review suggestions."""
    def __init__(self):
        self.by_model = defaultdict(list)
        self.by_gram = defaultdict(set)
        self.entries = {}

    def add(self, candidate):
        if not candidate.identity.model:
            return
        self.entries[candidate.product_id] = candidate
        key = candidate.identity.model
        self.by_model[key].append(candidate.product_id)
        for gram in _grams(key):
            self.by_gram[gram].add(candidate.product_id)

    def find(self, query, *, limit=20, fuzzy_pool=60, check_deadline=lambda: None,
             required=('storage','color')):
        exact_ids = self.by_model.get(query.model, ())
        evaluated = []
        # Never truncate exact model variants before checking ambiguity.
        for i, pid in enumerate(exact_ids):
            if i % 100 == 0:
                check_deadline()
            candidate = self.entries[pid]
            evidence = compare(query, candidate.identity, required=required)
            evaluated.append((candidate, evidence, 1.0))
        confirmed = [c for c,e,_ in evaluated if e.status == 'exact']
        uncertain = [c for c,e,_ in evaluated if e.status == 'uncertain']
        if len(confirmed) == 1 and not uncertain:
            status = 'exact'
        elif len(confirmed) > 1 or uncertain:
            status = 'ambiguous'
        else:
            status = 'not_found'
        # Fuzzy proposals only if exact-model search cannot confirm a variant.
        if status == 'not_found':
            query_grams = _grams(query.model)
            counts = Counter()
            # Rarest grams first, with bounded postings for common fragments.
            for gram in sorted(query_grams, key=lambda g: (len(self.by_gram.get(g, ())), g))[:24]:
                ids = self.by_gram.get(gram, ())
                if len(ids) <= 2000:
                    counts.update(ids)
            exact_set = set(exact_ids)
            pool = sorted(((-count,pid) for pid,count in counts.items() if pid not in exact_set))[:fuzzy_pool]
            for i, (_,pid) in enumerate(pool):
                if i % 20 == 0:
                    check_deadline()
                candidate = self.entries[pid]
                score = SequenceMatcher(None, ' '.join(query.model),
                                        ' '.join(candidate.identity.model), autojunk=False).ratio()
                if score >= .62:
                    evaluated.append((candidate, compare(query, candidate.identity, required=required), score))
        evaluated.sort(key=lambda item: (
            {'exact':0,'uncertain':1,'conflict':2}[item[1].status],
            item[1].conflicts != ('model',), len(item[1].conflicts),
            len(item[1].missing), -item[2], item[0].product_id))
        result = {'status':status, 'exact_count':len(confirmed), 'uncertain_count':len(uncertain),
                  'options':[{'product_id':c.product_id,'title':c.title,'status':e.status,
                              'conflicts':list(e.conflicts),'missing':list(e.missing),
                              'similarity':round(score,3)} for c,e,score in evaluated[:limit]]}
        if status == 'exact':
            result['product_id'] = confirmed[0].product_id
        return result
