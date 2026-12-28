#!/usr/bin/env python3
"""Read-only A1 catalogue crawler. stdlib, NO database writes.

Prices are *advertised catalogue* prices and may be conditional; never silently
interpret monthly instalments as full payment. Not a verified B2B price.
"""
import argparse
import json
import re
import time
import sys
import os
import subprocess
from decimal import Decimal
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit, parse_qs, urlencode
from urllib.request import Request, urlopen
from retail_web import a1_offline_urls

BASE = 'https://shop.a1.by'
SECTIONS = {
    'smartphones': '/catalog/phones/smartphones',
    'tablets': '/catalog/tablets-and-books/tablets',
    'laptops': '/catalog/computers-and-gaming/laptops',
    'watches_sim': '/catalog/smart-watch/smart-watch-with-sim',
    'watches_no_sim': '/catalog/smart-watch/smart-watch-without-sim',
    'headphones_wireless': '/catalog/accessories/headphones/wireless-headphones',
    'headphones_wired': '/catalog/accessories/headphones/wired-headphones',
}
PRICE = re.compile(r'(?<![\d.,])((?:\d{1,3}(?:[\s\u00a0\u202f]\d{3})+|\d{1,7})[,.]\d{2})\s*(?:руб\.?|BYN)(?:\s*/\s*мес\.?|\s*в\s*мес\.)?', re.I)
PROMO = re.compile(r'промокод|wi-fi\s*\+\s*sim|wi-fi\s*\+\s*сим|с\s*тарифом|по\s*тарифу|акци|успей\s*купить|неделя\s+\S+', re.I)

def canonical_url(url):
    u = urlsplit(urljoin(BASE, url))
    if u.hostname not in ('shop.a1.by', 'www.shop.a1.by') or not u.path.startswith('/catalog/p/'):
        return None
    return urlunsplit(('https', 'shop.a1.by', u.path.rstrip('/'), '', ''))

def money_to_decimal(raw):
    return Decimal(raw.replace(' ', '').replace('\u00a0','').replace('\u202f','').replace(',', '.'))

def parse_advertised_price(text):
    """Parse prices only from one product anchor; never from whole page.
    The last full-payment amount before an instalment is the displayed offer
    on the A1 samples, but promotional terms still require human validation.
    """
    found = []
    for m in PRICE.finditer(text):
        trailing = text[m.end():m.end()+15].lower()
        raw_segment = m.group(0).lower()
        monthly = bool(re.search(r'/\s*мес|в\s*мес', raw_segment)) or bool(re.match(r'^\s*/\s*мес', trailing))
        if not monthly:
            found.append(money_to_decimal(m.group(1)))
    if not found:
        return None, [], 'no_full_price'
    # Only the prices preceding the product name are relevant for displayed offer;
    # if more than two amounts or unusual data, flag for manual review.
    price = found[-1]
    flags = []
    if len(found) > 1:
        flags.append('multiple_full_prices')
    if PROMO.search(text):
        flags.append('promotional_terms')
    if len(found) > 2:
        flags.append('price_sequence_review')
    return price, found, ','.join(flags)

class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.anchors=[]; self.a=None; self.depth=0
        self.script=None; self.jsonld=[]
    def handle_starttag(self, tag, attrs):
        attrs=dict(attrs)
        if tag=='a' and self.a is None:
            self.a={'href':attrs.get('href',''),'text':[]}; self.depth=1
        elif tag=='a' and self.a is not None:
            self.depth+=1
        if tag=='script' and attrs.get('type','').lower()=='application/ld+json':
            self.script=[]
    def handle_data(self, data):
        if self.script is not None: self.script.append(data)
        if self.a is not None: self.a['text'].append(data)
    def handle_endtag(self, tag):
        if tag=='script' and self.script is not None:
            try: self.jsonld.append(json.loads(''.join(self.script)))
            except (ValueError,TypeError): pass
            self.script=None
        if tag=='a' and self.a is not None:
            self.depth-=1
            if self.depth==0:
                self.a['text']=' '.join(' '.join(self.a['text']).split())
                self.anchors.append(self.a); self.a=None

def _single_fetch(url, timeout):
    """Runs in an isolated child process, so its socket can be forcibly closed."""
    request = Request(url, headers={
        'User-Agent': 'Mozilla/5.0 (compatible; A1CatalogueAudit/1.0)',
        'Accept-Language': 'ru-RU,ru;q=0.9',
    })
    opener = urlopen
    if os.getenv('A1_POLICY_REQUIRED') == '1':
        from retail_robots import UA, NoRedirect
        from urllib.request import build_opener
        request.add_header('User-Agent', UA)
        opener = build_opener(NoRedirect()).open
    with opener(request, timeout=timeout) as response:
        if response.status != 200:
            raise RuntimeError('HTTP ' + str(response.status))
        if '/catalog/p/' in urlsplit(url).path and canonical_url(response.geturl()) != canonical_url(url):
            raise RuntimeError('Product detail redirected to a different offer')
        data = response.read(10_000_001)
        if len(data) > 10_000_000:
            raise RuntimeError('HTML exceeds 10 MB safety limit')
        return data.decode(response.headers.get_content_charset() or 'utf-8', errors='replace')


def fetch(url, timeout=25, retries=2):
    """Hard-deadline HTTP fetch, also safe from threads used by Telegram.

    Separate subprocess makes the limit real even when DNS/TLS stalls.
    No database access or persistent state in the child process.
    """
    deadline = min(max(int(timeout), 3), 12) + 5
    retries = min(max(int(retries), 1), 2)
    last_error = None
    for attempt in range(1, retries + 1):
        if os.getenv('A1_POLICY_REQUIRED') == '1':
            from retail_robots import authorize
            authorize(url)
        print(f'A1 FETCH attempt={attempt}/{retries} deadline={deadline}s url={url}', flush=True)
        try:
            proc = subprocess.run(
                [sys.executable, os.path.abspath(__file__), '--_fetch-url', url,
                 '--_socket-timeout', str(deadline - 5)],
                capture_output=True, timeout=deadline, check=False,
            )
            if proc.returncode != 0:
                details = proc.stderr.decode('utf-8', errors='replace').strip().splitlines()
                if os.getenv('A1_POLICY_REQUIRED') == '1' and details and (details[-1].startswith('PermissionError:') or re.search(r'HTTP Error (403|429)\b', details[-1])):
                    from retail_robots import block
                    block()
                    raise PermissionError('A1 access refused; collection stopped')
                raise RuntimeError((details[-1] if details else 'child fetch failed')[:240])
            return proc.stdout.decode('utf-8', errors='replace')
        except PermissionError:
            raise
        except subprocess.TimeoutExpired:
            last_error = f'HTTP hard timeout after {deadline}s'
        except Exception as exc:
            last_error = f'{type(exc).__name__}: {exc}'
        print(f'A1 FETCH FAILED attempt={attempt}/{retries}: {last_error}', flush=True)
        if attempt < retries:
            time.sleep(0.5)
    raise RuntimeError(f'A1 fetch failed for {url}: {last_error}')

def expected_count(parser):
    for obj in parser.jsonld:
        if isinstance(obj,dict) and obj.get('@type')=='ItemList':
            try: return int(obj['numberOfItems'])
            except (ValueError,KeyError,TypeError): pass
    return None

def page_url(path,page):
    return BASE+path+(('?'+urlencode({'page':page})) if page>1 else '')

def _page_choices(raw):
    parsed = PageParser()
    parsed.feed(raw)
    choices = {}
    for anchor in parsed.anchors:
        url = canonical_url(anchor['href'])
        if not url:
            continue
        text = anchor['text']
        if url not in choices or len(text) > len(choices[url]):
            choices[url] = text
    parsed.offline_urls = a1_offline_urls(raw)
    return parsed, choices


def reconcile_missing(section, path, items, pages, expected, timeout, pause, issues, warnings):
    """Bounded second sweep to recover product links displaced by live pagination.

    Revisit the entire previously traversed category: missing links can shift
    across more than just the page on which an overlap was observed. Do not
    accept inconsistent prices, invented products or stale saved DB records.
    """
    if expected is None or len(items) >= expected or pages < 2:
        return 0
    print(f'A1 {section}: RECONCILE expected={expected} found={len(items)} '
          f'missing={expected-len(items)} sweep_pages=1..{pages}', flush=True)
    recovered = 0
    price_conflicts = set()
    failed_pages = []
    for page in range(1, pages + 1):
        url = page_url(path, page)
        print(f'A1 {section}: reconcile page={page}/{pages} found={len(items)}', flush=True)
        try:
            parsed, choices = _page_choices(fetch(url, timeout))
        except PermissionError:
            raise
        except Exception as exc:
            failed_pages.append(page)
            warnings.append(f'Reconcile page {page} fetch failed: {type(exc).__name__}: {exc}')
            time.sleep(max(pause, 0))
            continue
        if not choices:
            failed_pages.append(page)
            warnings.append(f'Reconcile page {page} has no product links')
        for product_url, txt in choices.items():
            price, amounts, flags = parse_advertised_price(txt)
            value = str(price) if price is not None else None
            offline = product_url in parsed.offline_urls
            if product_url in items:
                items[product_url]['offline_only'] = bool(items[product_url].get('offline_only') or offline)
                # Only contradictory *known* prices are a hard conflict.
                old_value = items[product_url]['price_byn']
                if old_value is not None and value is not None and old_value != value:
                    price_conflicts.add(product_url)
                # A second observation with a recognized public full price
                # can fill an originally unpriced listing.
                if old_value is None and value is not None:
                    items[product_url].update(text=txt, price_byn=value,
                        full_price_candidates=[str(v) for v in amounts],
                        flags=flags.split(',') if flags else [])
                continue
            items[product_url] = {
                'url': product_url, 'text': txt, 'price_byn': value, 'offline_only': offline,
                'full_price_candidates': [str(v) for v in amounts],
                'flags': flags.split(',') if flags else [], 'section': section,
            }
            recovered += 1
            print(f'A1 {section}: RECOVERED {len(items)}/{expected} {product_url}', flush=True)
        if page < pages:
            time.sleep(max(pause, 0))
    if failed_pages:
        issues.append('Reconciliation pages failed: ' + ', '.join(map(str, failed_pages)))
    if price_conflicts:
        issues.append(f'Reconciliation found conflicting public prices on {len(price_conflicts)} product links; '
                      'sample: ' + ', '.join(sorted(price_conflicts)[:3]))
    warnings.append(f'Reconciliation recovered {recovered} new distinct links; '
                    f'now {len(items)}/{expected}')
    print(f'A1 {section}: RECONCILE DONE recovered={recovered} '
          f'found={len(items)}/{expected} price_conflicts={len(price_conflicts)}', flush=True)
    return recovered


def crawl(section, max_pages, timeout, pause):
    """Crawl A1 with per-page reconciliation. Never fill missing slots from stale runs.

    Some middle pages intermittently contain 17-19 products instead of 20.
    Re-fetch suspicious pages, then keep the best current response. A
    persistent shortfall still blocks database updates in prepare_snapshot().
    """
    path = SECTIONS[section]
    items = {}
    seen_page_keys = set()
    issues, warnings = [], []
    pages = 0
    expected = None
    limit_hit = False
    page_retries = 0
    for page in range(1, max_pages + 1):
        url = page_url(path, page)
        print(f'A1 {section}: starting page={page}', flush=True)
        parsed, choices = _page_choices(fetch(url, timeout))
        if page == 1:
            expected = expected_count(parsed)
        next_link = lambda doc: any(
            'page=' + str(page + 1) in a['href'] and '/catalog/' in a['href']
            for a in doc.anchors
        )
        has_next = next_link(parsed)
        overlap = len(set(choices) & set(items))
        # Middle pages normally have 20 distinct products. A shorter page
        # or cross-page overlap can result from an in-flight catalogue update.
        # Retry this page and retain the best (largest, least-overlapping)
        # single response; never merge partial/stale page responses.
        suspicious = has_next and (len(choices) < 20 or overlap > 0)
        if suspicious:
            observed_offline=set(parsed.offline_urls)
            best = (parsed, choices, has_next)
            def quality(candidate):
                _, links, _ = candidate
                return (len(set(links) - set(items)), len(links))
            for attempt in range(2):
                print(f'A1 {section}: short/overlap page={page}; reread={attempt+1}/2', flush=True)
                time.sleep(max(pause, 0.3))
                try:
                    alternative_parsed, alternative_choices = _page_choices(fetch(url, timeout))
                except PermissionError:
                    raise
                except Exception as exc:
                    warnings.append(f'Page {page} reread {attempt + 1} failed: {type(exc).__name__}')
                    continue
                page_retries += 1
                observed_offline.update(alternative_parsed.offline_urls)
                candidate = (alternative_parsed, alternative_choices, next_link(alternative_parsed))
                if quality(candidate) > quality(best):
                    best = candidate
                if len(set(best[1]) - set(items)) >= 20:
                    break
            parsed, choices, has_next = best
            parsed.offline_urls.update(observed_offline)
            if len(choices) < 20 or len(set(choices) & set(items)) > 0:
                warnings.append(
                    f'Page {page}: {len(choices)} products, '
                    f'{len(set(choices) & set(items))} overlaps after rereads'
                )
        if not choices:
            if page == 1:
                issues.append('No product links on first page: ' + url)
            break
        fingerprint = frozenset(choices)
        if fingerprint in seen_page_keys:
            print(f'A1 {section}: repeated page {page}; ending at {pages}', flush=True)
            break
        seen_page_keys.add(fingerprint)
        pages += 1
        for product_url, txt in choices.items():
            price, amounts, flags = parse_advertised_price(txt)
            normalized_price = str(price) if price is not None else None
            offline = product_url in parsed.offline_urls
            if product_url not in items:
                items[product_url] = {
                    'url': product_url, 'text': txt, 'price_byn': normalized_price, 'offline_only': offline,
                    'full_price_candidates': [str(p) for p in amounts],
                    'flags': flags.split(',') if flags else [], 'section': section,
                }
            else:
                items[product_url]['offline_only'] = bool(items[product_url].get('offline_only') or offline)
                if items[product_url]['price_byn'] != normalized_price:
                    issues.append('Conflicting price for ' + product_url)
        print(
            f'A1 {section}: pages={pages} unique={len(items)} '
            f'priced={sum(x["price_byn"] is not None for x in items.values())} '
            f'next={has_next}', flush=True
        )
        if not has_next:
            if len(choices) < 20:
                break
            warnings.append(f'Page {page} full but no next link; probing next page')
        if page == max_pages:
            limit_hit = has_next or len(choices) == 20
            break
        time.sleep(pause)
    if expected is not None and len(items) < expected and not issues and not limit_hit:
        reconcile_missing(section, path, items, pages, expected, timeout, pause,
                          issues, warnings)
    if expected is not None and len(items) < expected:
        warnings.append(f'JSON-LD advertises {expected} items; found {len(items)} distinct links')
    if limit_hit:
        issues.append('max-pages limit reached; result potentially incomplete')
    if pages == 0:
        issues.append('No pages successfully parsed')
    missing = sum(x['price_byn'] is None for x in items.values())
    if missing:
        warnings.append(f'{missing} products have no recognized full-price amount')
    return {
        'section': section, 'pages': pages, 'expected_items': expected,
        'found': len(items), 'priced': len(items) - missing,
        'offline_only': sum(bool(x.get('offline_only')) for x in items.values()),
        'page_retries': page_retries,
        'issues': issues, 'warnings': warnings, 'products': list(items.values()),
    }

def main():
    ap=argparse.ArgumentParser(description='Read-only A1 catalogue extraction. NO DATABASE WRITES.')
    ap.add_argument('--sections',nargs='+',choices=sorted(SECTIONS),default=list(SECTIONS))
    ap.add_argument('--max-pages',type=int,default=100)
    ap.add_argument('--timeout',type=int,default=25)
    ap.add_argument('--pause',type=float,default=1.0)
    ap.add_argument('--json',default='/tmp/a1_catalog_dryrun.json')
    args=ap.parse_args()
    results=[]; allproducts={}; cross_conflicts=[]
    for section in args.sections:
        print('START',section,BASE+SECTIONS[section],flush=True)
        try: result=crawl(section,args.max_pages,args.timeout,args.pause)
        except Exception as exc:
            result={'section':section,'issues':[f'{type(exc).__name__}: {exc}'],'pages':0,'products':[],'warnings':[]}
        for item in result['products']:
            if item['url'] in allproducts and item['price_byn']!=allproducts[item['url']]['price_byn']:
                cross_conflicts.append(item['url'])
            else: allproducts.setdefault(item['url'],item)
        print('RESULT',json.dumps({k:v for k,v in result.items() if k!='products'},ensure_ascii=False),flush=True)
        results.append(result)
        time.sleep(args.pause)
    summary={'unique_products':len(allproducts),'priced':sum(p['price_byn'] is not None for p in allproducts.values()),
             'cross_section_conflicts':cross_conflicts,'failed_sections':[r['section'] for r in results if r['issues']],
             'note':'DRY RUN ONLY; sale and promo prices are catalogue observations, not verified unconditional/B2B prices.'}
    with open(args.json,'w',encoding='utf-8') as f: json.dump({'summary':summary,'sections':results},f,ensure_ascii=False,indent=2)
    print('SUMMARY',json.dumps(summary,ensure_ascii=False),flush=True)
    print('REPORT',args.json,flush=True)
    print('NO DB WRITES',flush=True)
if __name__ == '__main__':
    if len(sys.argv) >= 4 and sys.argv[1] == '--_fetch-url':
        # Internal child entrypoint; never invoke main() or import the database.
        try:
            sys.stdout.buffer.write(_single_fetch(sys.argv[2], int(sys.argv[4])).encode('utf-8'))
        except Exception as exc:
            print(f'{type(exc).__name__}: {exc}', file=sys.stderr)
            sys.exit(2)
    else:
        main()



