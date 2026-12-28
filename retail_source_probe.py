"""Bounded read-only inspection of public catalogue pages from the EU worker."""
import json
import logging
import re
import time
from collections import Counter
from urllib.parse import urlsplit, urljoin
from urllib.request import Request, build_opener
from urllib.robotparser import RobotFileParser
from retail_robots import NoRedirect, UA

log = logging.getLogger(__name__)
PAGES = {
    'agroup.by': ('https://agroup.by/elektronika/audiotehnika/naushniki/',),
    'stox.by': ('https://stox.by/catalogs/nausniki-i-garnitury', 'https://stox.by/f/catalogs/discount-hit'),
    'www.amd.by': ('https://www.amd.by/naushniki-i-garnitury/',),
}

def fetch(url, max_bytes=8_000_000):
    request = Request(url, headers={'User-Agent':UA,'Accept-Language':'ru-RU,ru;q=0.9'})
    with build_opener(NoRedirect()).open(request,timeout=10) as response:
        if response.status != 200: raise OSError('HTTP '+str(response.status))
        data=response.read(max_bytes+1)
        if len(data)>max_bytes: raise ValueError('response limit')
        return data.decode(response.headers.get_content_charset() or 'utf-8',errors='strict')

class Policy:
    def __init__(self,host):
        self.host=host
        raw=fetch('https://'+host+'/robots.txt',65536)
        lines=raw.splitlines()
        if not any(x.strip().lower().startswith('user-agent:') for x in lines):
            raise PermissionError('robots policy missing')
        self.parser=RobotFileParser()
        self.parser.parse(lines)
        self.rules=[]
        active=False
        seen_rule=False
        for line in lines:
            key,_,val=line.split('#',1)[0].partition(':')
            key,val=key.strip().lower(),val.strip()
            if key=='user-agent':
                if seen_rule: active=False;seen_rule=False
                if val and (val=='*' or val.lower() in UA.lower()):active=True
            elif key in ('allow','disallow','crawl-delay','request-rate'):
                seen_rule=True
                if active and key=='disallow' and val:
                    end=val.endswith('$')
                    pattern=re.escape(val[:-1] if end else val).replace(r'\*','.*')
                    self.rules.append(re.compile('^'+pattern+('$' if end else '')))
        self.delay=1.5
        for agent in (UA,'*'):
            self.delay=max(self.delay,self.parser.crawl_delay(agent) or 0)
            rate=self.parser.request_rate(agent)
            if rate:
                self.delay=max(self.delay,rate.seconds/rate.requests)
        if self.delay>30:raise PermissionError('robots delay not supported')
        self.last=time.monotonic()

    def authorize(self,url):
        p=urlsplit(url)
        if p.scheme!='https' or p.netloc!=self.host or p.fragment:
            raise PermissionError('outside source')
        target=p.path+('?'+p.query if p.query else '')
        if any(rule.search(target) for rule in self.rules) or not all(self.parser.can_fetch(agent,url) for agent in (UA,'*')):
            raise PermissionError('robots policy disallows path')

    def read(self,url):
        self.authorize(url)
        time.sleep(max(0,self.delay-(time.monotonic()-self.last)))
        self.last=time.monotonic()
        return fetch(url)

def inspect(html,url):
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(html,'html.parser')
    host=urlsplit(url).netloc
    def clean(link):
        p=urlsplit(urljoin(url,link or ''))
        return p.geturl() if p.scheme=='https' and p.netloc==host and not p.fragment else None
    data=[]
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            item=json.loads(script.string or script.get_text())
        except (ValueError,TypeError):
            continue
        def walk(v):
            if isinstance(v,dict):
                if v.get('@type') in ('Product','ItemList','Offer') if isinstance(v.get('@type'),str) else False:
                    data.append({k:v[k] for k in ('@type','name','url','sku','price','priceCurrency','availability','numberOfItems') if k in v})
                for k in v:
                    if k not in ('description','image'):walk(v[k])
            elif isinstance(v,list):
                for i in v:walk(i)
        walk(item)
    links=[]
    classes=Counter()
    for a in soup.select('a[href]'):
        u=clean(a.get('href'))
        if not u:continue
        txt=' '.join(a.stripped_strings)
        if (host=='stox.by' and urlsplit(u).path.startswith('/product/')) or (host!='stox.by' and 'наушники' in txt.casefold() and len(txt)>15):
            if u not in [x['url'] for x in links]:
                chain=[]
                for parent in list(a.parents)[:5]:
                    cl=' '.join(parent.get('class',[]))
                    chain.append(cl)
                    if cl:classes[cl]+=1
                links.append({'url':u,'name':txt[:140],'parents':chain})
    next_links=[]
    for a in soup.select('a[href],link[rel=next]'):
        u=clean(a.get('href'))
        rel=a.get('rel',[])
        txt=' '.join(a.stripped_strings).casefold()
        if u and ('next' in rel or txt in ('следующая','далее','2','→','»','следующая страница')):
            if u not in next_links: next_links.append(u)
    meta=Counter(a.get('itemprop') for a in soup.select('[itemprop]'))
    price_classes=Counter(' '.join(t.get('class',[])) for t in soup.select('[class]') if 'price' in ' '.join(t.get('class',[])).lower())
    return {'size':len(html),'jsonld_count':len(data),'jsonld':data[:5],
            'links':len(links),'samples':links[:3],'next':next_links[:4],
            'itemprop':meta.most_common(14),'price_classes':price_classes.most_common(12),
            'h1':soup.h1.get_text(' ',strip=True)[:150] if soup.h1 else None}

def run():
    for host,urls in PAGES.items():
        try:
            policy=Policy(host)
            for url in urls:
                try:
                    result=inspect(policy.read(url),url)
                    log.info('RETAIL_SOURCE_PROBE %s',json.dumps({'host':host,'url':url,**result},ensure_ascii=False,default=str))
                    for link in result['next'][:1]:
                        try:policy.authorize(link); allowed=True
                        except PermissionError:allowed=False
                        log.info('RETAIL_SOURCE_PAGINATION host=%s permitted=%s url=%s',host,allowed,link)
                    if host=='stox.by' and result['samples']:
                        detail=result['samples'][0]['url']
                        result=inspect(policy.read(detail),detail)
                        log.info('RETAIL_SOURCE_DETAIL %s',json.dumps({'host':host,'url':detail,**result},ensure_ascii=False,default=str))
                except PermissionError as exc:
                    log.info('RETAIL_SOURCE_STOP host=%s path=%s reason=%s',host,urlsplit(url).path,exc)
                    break
        except Exception as exc:
            log.info('RETAIL_SOURCE_STOP host=%s type=%s reason=%s',host,type(exc).__name__,str(exc)[:160])
    log.info('RETAIL_SOURCE_PROBE_COMPLETE')
