"""Conservative A1 access policy shared by catalogue and detail requests."""
import threading
import time
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.robotparser import RobotFileParser

UA = 'MobiPriceFinder/0.1'
BASE = 'https://shop.a1.by'
_lock = threading.Lock()
_rules = None
_disallows = []
_expires = 0
_last = 0
_blocked_until = 0

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise PermissionError('A1 redirect not automatically followed')

def block():
    global _blocked_until
    with _lock:
        _blocked_until = time.monotonic() + 3600

def authorize(url):
    global _rules, _disallows, _expires, _last, _blocked_until
    p = urlsplit(url)
    if p.scheme != 'https' or p.netloc != 'shop.a1.by' or not p.path.startswith('/catalog/'):
        raise PermissionError('A1 URL outside authorized catalogue')
    with _lock:
        now = time.monotonic()
        if now < _blocked_until:
            raise PermissionError('A1 access paused')
        if _rules is None or now >= _expires:
            try:
                request = Request(BASE+'/robots.txt', headers={'User-Agent': UA})
                with build_opener(NoRedirect()).open(request, timeout=8) as response:
                    raw = response.read(65537)
                    if response.status != 200 or len(raw)>65536:
                        raise ValueError('invalid robots response')
                lines = raw.decode('utf-8-sig').splitlines()
                if not any(line.strip().lower().startswith('user-agent:') for line in lines):
                    raise ValueError('no robots groups')
                # Apply wildcard disallows ourselves; do not let an Allow
                # override a matching prohibition when semantics are ambiguous.
                import re
                active = False
                seen_rule = False
                disallows = []
                for line in lines:
                    key, sep, val = line.split('#',1)[0].partition(':')
                    key, val = key.strip().lower(), val.strip()
                    if key == 'user-agent':
                        if seen_rule: active = False; seen_rule = False
                        if val and (val == '*' or val.lower() in UA.lower()): active = True
                    elif key in ('allow','disallow','crawl-delay','request-rate'):
                        seen_rule = True
                        if active and key == 'disallow' and val:
                            end = val.endswith('$')
                            pattern = re.escape(val[:-1] if end else val).replace(r'\*','.*')
                            disallows.append(re.compile('^'+pattern+('$' if end else '')))
                _disallows = disallows
                rules = RobotFileParser()
                rules.parse(lines)
                _rules = rules
                _expires = now + 3600
            except Exception:
                _blocked_until = now + 3600
                raise PermissionError('A1 robots policy unavailable') from None
        target = p.path + ('?'+p.query if p.query else '')
        if any(rule.search(target) for rule in _disallows) or not _rules.can_fetch(UA,url) or not _rules.can_fetch('*',url):
            raise PermissionError('A1 robots policy disallows URL')
        delay = 1.0
        for agent in (UA,'*'):
            delay = max(delay, _rules.crawl_delay(agent) or 0)
            rate = _rules.request_rate(agent)
            if rate:
                delay = max(delay,rate.seconds/rate.requests)
        if delay > 30:
            raise PermissionError('A1 robots rate exceeds supported interval')
        time.sleep(max(0,delay-(time.monotonic()-_last)))
        _last = time.monotonic()
