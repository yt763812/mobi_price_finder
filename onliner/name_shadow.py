"""Measure missed Android model spellings. Never return offers to pricing."""
from collections import Counter, defaultdict
import re
import time

from . import pricing

WORD = re.compile(r'\w+')
LABEL = re.compile(r'^(?:смартфон|мобильный телефон|smartphone|mobile phone)\s*[:\-]?\s+', re.I)
BRANDS = {'самсунг':'samsung', 'сяоми':'xiaomi', 'ксиаоми':'xiaomi',
          'редми':'redmi', 'хонор':'honor', 'реалми':'realme', 'поко':'poco'}
SEPARATOR = re.compile(r'(?:\s+|\s*[-‐‑]\s*)')
MAX_CHECKS = 30000
MAX_SECONDS = 25


def forms(base):
    yield base
    for brand in ('samsung galaxy ', 'xiaomi redmi '):
        if base.startswith(brand):
            yield base.split(' ', 1)[1]
    if base.startswith('samsung galaxy '):
        yield 'samsung ' + base[len('samsung galaxy '):]


class NameShadow:
    def __init__(self, rows, lookups, rate, learned):
        self.rows, self.lookups = rows, lookups
        self.rate, self.learned = rate, learned
        self.index = defaultdict(lambda: defaultdict(list))
        self.winners = {}
        self.counts = Counter()
        self.elapsed = 0
        self.stopped = False
        for i, row in enumerate(rows):
            if pricing.cmp.category({'cat': row[0]}) != 'smartphone':
                continue
            base = pricing._attrs(pricing.cat.strip_color(row[1], row[2]), 'smartphone')['base']
            if (not re.fullmatch(r'\w+(?: \w+)+', base) or not re.search(r'\d', base)
                    or 'iphone' in base or '+' in row[1]):
                continue
            for form in forms(base):
                self.index[form.replace(' ', '')][base].append(i)

    def observe(self, offer):
        if self.stopped:
            return
        start = time.monotonic()
        try:
            self._observe(offer)
        except Exception as exc:
            self.counts['error_' + type(exc).__name__] += 1
            self.stopped = True
        finally:
            self.elapsed += time.monotonic() - start
            if self.elapsed >= MAX_SECONDS:
                self.stopped = True

    def _observe(self, offer):
        name = offer['original_name'].strip()
        if not name or len(name) > 250 or not name[0].isalnum():
            return
        name = LABEL.sub('', name, count=1)
        key = ''
        hit = None
        for j, match in enumerate(WORD.finditer(name)):
            if j >= 10 or (j and not SEPARATOR.fullmatch(name[end:match.start()])):
                break
            token = match.group().casefold()
            if j and re.fullmatch(r'[ахс]\d{1,3}[a-z]?', token):
                token = token.translate(str.maketrans('ахс', 'axc'))
            key += BRANDS.get(token, token) if j == 0 else token
            end = match.end()
            if key in self.index:
                hit = self.index[key], end
        if not hit:
            return
        models, end = hit
        if len(models) != 1:
            self.counts['ambiguous_model'] += 1
            return
        base, indices = next(iter(models.items()))
        suffix = name[end:]
        if not suffix or not suffix[0].isspace() or name[:end].casefold() == base:
            return
        # Keep every character after the model. Never drop SKU, radio, or condition.
        self.counts['candidate_rows'] += 1
        cost = pricing.purchase(offer, self.rate)
        if not cost:
            return
        trial = dict(offer, original_name=base + suffix)
        matches = {}
        for i in indices:
            if self.counts['checks'] >= MAX_CHECKS:
                self.stopped = True
                return
            self.counts['checks'] += 1
            row, lookup = self.rows[i], self.lookups[i]
            args = row[1], row[2], row[0], lookup
            if pricing.offer_mismatch(trial, *args, learned=self.learned) is not None:
                continue
            if not pricing.quote(cost, lookup['section_id'], self.rate):
                continue
            matches.setdefault(str(lookup['product_id']), []).append(i)
        if len(matches) > 1:
            self.counts['ambiguous_card'] += 1
        elif matches:
            pid, ids = next(iter(matches.items()))
            for i in ids:
                row = self.rows[i]
                if pricing.offer_mismatch(offer, row[1], row[2], row[0],
                                          self.lookups[i], learned=self.learned) is not None:
                    self.counts['new_pairs'] += 1
                    self.winners[i] = pid

    def summary(self):
        # Called after manufacturer facts have had their opportunity to price.
        priced = {str(lookup.get('product_id')) for row, lookup in zip(self.rows, self.lookups)
                  if row[-1].get('status') == 'ok'}
        extra = sorted({pid for i, pid in self.winners.items()
                        if self.rows[i][-1].get('status') == 'no_offer'} - priced)
        return dict(self.counts, additional_cards=len(extra), sample_ids=extra[:20],
                    partial=self.stopped, seconds=round(self.elapsed, 3),
                    scope='eligible_stream_android')
