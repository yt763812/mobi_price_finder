"""Bounded read-only enrichment of exact phone cards; never infer supplier features."""
import logging
import re
import time
from html.parser import HTMLParser

log=logging.getLogger(__name__)
SEARCH='https://catalog.api.onliner.by/search/products'
URL=re.compile(r'https://catalog\.onliner\.by/mobile/[a-z0-9_-]+/[a-z0-9_-]+\Z',re.I)
NEG=r'(?<!\w)(?:без[\s-]+nfc|without[\s-]+nfc|no[\s-]+nfc|non[\s-]+nfc|nfc[\s:()-]+(?:нет|отсутствует|no|not supported))(?!\w)'
POS=r'(?<!\w)(?:(?:с|with)\s+)?nfc(?!\w)'

def split_nfc(name):
    """Keep unknown, positive, negative and contradictory labels distinct."""
    text=str(name or '')
    # Negative phrases must be removed before looking for positive NFC.
    remaining,n=re.subn(NEG,' ',text,flags=re.I)
    remaining,p=re.subn(POS,' ',remaining,flags=re.I)
    return ('conflict' if n and p else False if n else True if p else None),remaining.strip()

class _Table(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.canon=set();self.rows=[];self.row=None;self.cell=None;self.text=[];self.icons=set()
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='link' and 'canonical' in a.get('rel','').split():self.canon.add(a.get('href'))
        if tag=='tr':self.row=[]
        if tag in ('td','th') and self.row is not None:
            self.cell=tag;self.text=[];self.icons=set()
        if self.cell:
            self.icons.update(set(a.get('class','').split())&{'i-tip','i-x'})
            if tag=='br':self.text.append('\n')
    def handle_data(self,data):
        if self.cell:self.text.append(data)
    def handle_endtag(self,tag):
        if tag==self.cell:
            self.row.append((''.join(self.text).strip(),set(self.icons)));self.cell=None
        if tag=='tr' and self.row is not None:
            if len(self.row)==2:self.rows.append(self.row)
            self.row=None;self.cell=None

def parse_page(html,url):
    """Only explicit labels/icons and listed 5G NR bands are evidence."""
    table=_Table();table.feed(html)
    if table.canon!={url}:return {}
    nfc=set();radio5=set();radio4=set()
    for (label,_),(value,icons) in table.rows:
        label=' '.join(label.casefold().split())
        flag=True if icons=={'i-tip'} else False if icons=={'i-x'} else None
        if label=='nfc' and flag is not None:nfc.add(flag)
        if label in ('поддержка 5g','поддержка 5g (nr)','поддержка 5g nr') and flag is not None:radio5.add(flag)
        if label=='поддержка 4g (lte)' and flag is not None:radio4.add(flag)
        if label=='поддерживаемые частоты и полосы' and re.search(r'(?im)\b5g\s*:\s*n\d+',value):radio5.add(True)
    out={}
    if len(nfc)==1:out['nfc']=next(iter(nfc))
    if radio5=={True}:out['radio']='5g'
    elif radio5=={False} and radio4=={True}:out['radio']='4g'
    return out

def _norm(s):
    return ' '.join(re.sub(r'[^\w]+',' ',str(s or '').casefold().replace('ё','е')).split())

def valid_url(url):
    return isinstance(url,str) and bool(URL.fullmatch(url))

def facts(lookup):
    f=lookup.get('phone_specs')
    if not isinstance(f,dict) or lookup.get('status')!='exact':return {}
    if (str(f.get('product_id'))!=str(lookup.get('product_id')) or
        _norm(f.get('title'))!=_norm(lookup.get('title')) or
        str(f.get('manufacturer_id'))!=str(lookup.get('manufacturer_id')) or
        str(lookup.get('section_id'))!='181' or not valid_url(f.get('source'))):return {}
    return {k:v for k,v in f.items() if (k=='radio' and v in ('4g','5g')) or (k=='nfc' and type(v) is bool)}

class Details:
    def __init__(self,session,max_requests=24,max_seconds=45):
        self.session=session;self.requests=0;self.deadline=time.monotonic()+max_seconds
        self.max_requests=max_requests;self.searches={}
    def request(self,url,**kwargs):
        if self.requests>=self.max_requests or time.monotonic()>=self.deadline:return None
        self.requests+=1
        r=self.session.get(url,timeout=(3,5),allow_redirects=False,**kwargs)
        if r.status_code!=200:return None
        return r
    def get(self,query,lookup):
        pid=str(lookup.get('product_id') or '')
        if not pid.isdigit() or str(lookup.get('section_id'))!='181':return {}
        if query not in self.searches:
            found={};self.searches[query]=found
            for page in range(1,3):
                r=self.request(SEARCH,params={'query':query,'limit':100,'page':page},headers={'Accept':'application/json'})
                if r is None:break
                data=r.json()
                for row in data.get('products',[]):
                    if isinstance(row,dict):found[str(row.get('id'))]=row
                if not (data.get('page') or {}).get('next_items'):break
        row=self.searches[query].get(pid)
        if not row or _norm(row.get('name'))!=_norm(lookup.get('title')):return {}
        if str((row.get('manufacturer') or {}).get('id'))!=str(lookup.get('manufacturer_id')):return {}
        if (row.get('schema') or {}).get('id')!=181:return {}
        url=row.get('html_url')
        if not valid_url(url):return {}
        r=self.request(url,headers={'Accept':'text/html','User-Agent':'Mozilla/5.0'})
        if r is None or len(r.content)>2_500_000:return {}
        values=parse_page(r.text,url)
        if not values:return {}
        return dict(values,product_id=pid,title=lookup['title'],manufacturer_id=str(lookup['manufacturer_id']),source=url)

# Prioritize the two diagnosed live cards, then prior radio failures and
# new explicit NFC variants. No model-specific technical claim is hardcoded.
PRIORITY_IDS={'5348408','5099788'}
def enrich(rows,lookups,connect):
    from . import catalog_lookup as cat, comparison as cmp
    import requests
    prior=set()
    try:
        with connect() as conn:
            prior={str(x['pid']) for x in conn.execute("""SELECT DISTINCT catalog_lookup->>'product_id' AS pid
                FROM onliner_candidates WHERE last_job_id=(SELECT max(id) FROM onliner_jobs WHERE state='completed')
                AND catalog_lookup->>'status'='exact' AND pricing->>'status'<>'ok'
                AND (pricing->'rejection_reasons' ? '4G/5G' OR pricing->'rejection_reasons' ? '4G/5G не указано' OR pricing->'rejection_reasons' ? '4G/5G карточки не подтверждено')""").fetchall()}
    except Exception as exc:log.warning('PHONE_SPECS prior unavailable: %s',type(exc).__name__)
    queued={}
    for row,lookup in zip(rows,lookups):
        if cmp.category({'cat':row[0]})!='smartphone':continue
        pid=str(lookup.get('product_id') or '')
        target=cat.attrs(cat.strip_color(row[1],row[2]),'smartphone')
        base=target['base']
        if not base or 'iphone' in base:continue
        if pid not in PRIORITY_IDS and pid not in prior and target.get('nfc') is None:continue
        priority=0 if pid in PRIORITY_IDS else 1 if pid in prior else 2
        queued.setdefault(pid,(priority,base,[]))[2].append(lookup)
    checked=confirmed=0
    with requests.Session() as session:
        details=Details(session)
        for pid,(priority,base,group) in sorted(queued.items(),key=lambda x:(x[1][0],x[0]))[:12]:
            if time.monotonic()>=details.deadline or details.requests>=details.max_requests:break
            checked+=1
            # Never accept an unlabelled variant while a targeted card's
            # missing radio fact is being resolved. Explicit title radio is
            # still sufficient to use the normal verifier.
            if pid=='5348408' or pid in prior:
                for lookup in group:lookup['phone_radio_check']=True
            try:
                f=details.get(base,group[0])
                if f:
                    for lookup in group:lookup['phone_specs']=dict(f)
                    confirmed+=1
            except Exception as exc:log.warning('PHONE_SPECS card=%s unavailable: %s',pid,type(exc).__name__)
        result=dict(queued=len(queued),checked=checked,confirmed=confirmed,requests=details.requests)
    log.info('PHONE_SPECS %s',result)
    return result
