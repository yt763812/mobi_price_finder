"""Bounded manufacturer-document research; cached hints, never auto approval.

Only trusted manufacturer host suffixes, public HTTPS, bounded HTML downloads.
Search results and excerpts are hypotheses. No supplier data leaves the DB.
"""
import hashlib
import ipaddress
import json
import logging
import os
import re
import socket
import subprocess
import sys
import time
from collections import Counter
from urllib.parse import urlsplit,urljoin,urlunsplit
import requests
from bs4 import BeautifulSoup
import catalog_knowledge as knowledge

log=logging.getLogger(__name__)
from manufacturer_search import configured, reserve, search
MAX_BODY=1_000_000
MAX_PDF=2_000_000
MAX_QUERIES=6
MAX_DOWNLOADS=12
SOFT_SECONDS=30
# Domains are data and configurable for future categories. No model exceptions.
DOMAINS={'apple':['apple.com'],'samsung':['samsung.com'],'qcy':['qcy.com','qcy.com.tw'],
         'jbl':['jbl.com','jbl.com.au','harmanaudio.com'],'oneplus':['oneplus.com'],
         'realme':['realme.com'],'xiaomi':['mi.com'],'redmi':['mi.com'],'poco':['po.co','mi.com'],
         'honor':['honor.com'],'huawei':['huawei.com'],'lenovo':['lenovo.com'],
         'asus':['asus.com'],'acer':['acer.com'],'hp':['hp.com'],'dell':['dell.com'],
         'sony':['sony.com'],'lg':['lg.com'],'bosch':['bosch-home.com'],'philips':['philips.com'],
         'electrolux':['electrolux.com'],'haier':['haier.com'],'motorola':['motorola.com'],
         'garmin':['garmin.com'],'nothing':['nothing.tech'],'tecno':['tecno-mobile.com'],
         'infinix':['infinixmobility.com'],'oppo':['oppo.com'],'vivo':['vivo.com']}


def domains_for(model):
    # First word is only a routing hint. A configured allowlist is not
    # evidence that every page on that site describes the intended SKU.
    brand=str(model or '').strip().casefold().split(' ',1)[0]
    table=dict(DOMAINS)
    raw=os.getenv('MANUFACTURER_RESEARCH_DOMAINS','')
    if raw:
        try:
            extra=json.loads(raw)
            if isinstance(extra,dict):
                for k,v in extra.items():
                    if isinstance(k,str) and isinstance(v,list):
                        table[k.casefold()]=[x.lower() for x in v if isinstance(x,str) and re.fullmatch(r'[a-z0-9-]+(?:\.[a-z0-9-]+)+',x.lower())][:8]
        except ValueError:log.warning('Invalid MANUFACTURER_RESEARCH_DOMAINS')
    return table.get(brand,[])


def allowed_url(url,domains):
    try:
        p=urlsplit(url)
        host=p.hostname or ''
        if p.scheme!='https' or p.username or p.password or p.port not in (None,443) or len(url)>500:return False
        return any(host==d or host.endswith('.'+d) for d in domains)
    except ValueError:return False


def public_host(host):
    try:
        addresses=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
        return bool(addresses) and all(ipaddress.ip_address(a[4][0]).is_global for a in addresses)
    except (OSError,ValueError):return False


def read_limited(response,limit):
    chunks=[];size=0;started=time.monotonic()
    for chunk in response.iter_content(chunk_size=16384):
        if time.monotonic()-started>8:raise ValueError('body_timeout')
        size+=len(chunk)
        if size>limit:raise ValueError('body_limit')
        chunks.append(chunk)
    return b''.join(chunks)


def extract_pdf(body):
    # Separate process with no inherited application secrets, memory/CPU
    # limits and a wall-clock timeout. No OCR or execution of PDF content.
    result=subprocess.run([sys.executable,'-m','manufacturer_pdf_extract'],input=body,
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=6,check=True,
                          env={'PATH':os.defpath,'PYTHONIOENCODING':'utf-8'})
    return result.stdout.decode('utf-8',errors='replace')[:180000]


def fetch_html(session,url,domains):
    for _ in range(3):
        if not allowed_url(url,domains) or not public_host(urlsplit(url).hostname):raise ValueError('source_not_allowed')
        with session.get(url,timeout=(3,5),allow_redirects=False,stream=True,
                         headers={'Accept':'text/html,application/xhtml+xml,application/pdf','User-Agent':'PriceFinder technical reference research/1.0'}) as r:
            if r.status_code in (301,302,303,307,308):
                url=urljoin(url,r.headers.get('Location',''))
                continue
            if r.status_code!=200:raise ValueError('source_http_'+str(r.status_code))
            content_type=r.headers.get('Content-Type','').lower()
            if 'application/pdf' in content_type:
                text=extract_pdf(read_limited(r,MAX_PDF))
                # PDF file names are not model proof; require both anchors
                # in the actual extracted document body.
                return url,'PDF · техническая документация',text
            if 'html' not in content_type:raise ValueError('unsupported_document')
            body=read_limited(r,MAX_BODY)
            soup=BeautifulSoup(body,'html.parser')
            structured=[]
            # Product JSON-LD is page data, not executable code. Bind SKU to
            # its own Product.name, never concatenate unrelated script text.
            for script in soup.find_all('script',type='application/ld+json',limit=20):
                try:
                    data=json.loads(script.string or '')
                    nodes=data if isinstance(data,list) else [data]
                    for node in list(nodes):
                        if isinstance(node,dict) and isinstance(node.get('@graph'),list):nodes.extend(node['@graph'][:30])
                    for node in nodes[:60]:
                        if not isinstance(node,dict) or 'Product' not in ([node.get('@type')] if isinstance(node.get('@type'),str) else node.get('@type') or []):continue
                        if not isinstance(node.get('name'),str):continue
                        fields=[node[k][:100] for k in ('sku','mpn','model','productID') if isinstance(node.get(k),str)]
                        if fields:structured.append(node['name'][:180]+' '+ ' '.join(fields))
                except (ValueError,TypeError):continue
            for n in soup(['script','style','noscript','nav','footer','header','aside']):n.decompose()
            title=soup.title.get_text(' ',strip=True)[:200] if soup.title else ''
            text=' '.join(structured)+' '+ ' '.join(soup.stripped_strings)
            return url,title,text[:180000]
    raise ValueError('redirect_limit')


def terms(draft):
    field=draft['field'];value=str(draft['value'])
    model=draft['source_model']
    if field=='model_code':return model,str(value),'model number'
    if field=='sim':
        return model,draft['selectors'][0],('nano SIM' if value=='physical' else 'eSIM')
    if field=='radio':return model,'5G','specifications'
    if field=='generation':return model,draft['selectors'][0],value
    if field=='connector':return model,'USB-C',draft['selectors'][0]
    return None


def excerpt(draft,title,text):
    """Literal co-occurrence in a local window, not semantic proof."""
    from onliner.comparison import nrm
    from manufacturer_facts import pattern
    vals=terms(draft)
    if not vals:return None
    model,term,qualifier=vals
    # For generation/connector, extract the year or chip from a longer
    # literal selector; never invent it.
    if draft['field']=='connector':
        m=re.search(r'\b20[0-4]\d\b',qualifier)
        if not m:return None
        qualifier=m.group()
    if draft['field']=='model_code':qualifier=None
    if draft['field']=='radio':qualifier=None
    normalized=nrm(text)
    anchors=[pattern(nrm(model))]
    # Manufacturer domain already constrains brand; brand may be omitted
    # in the actual page title. Still require the complete remaining model.
    words=nrm(model).split()
    if len(words)>=3 and words[0] in DOMAINS:anchors.append(pattern(' '.join(words[1:])))
    target=pattern(nrm(term))
    check=pattern(nrm(qualifier)) if qualifier else None
    title_ok=any(anchor.search(nrm(title)) for anchor in anchors)
    for m in target.finditer(normalized):
        lo=max(0,m.start()-250);hi=min(len(normalized),m.end()+250)
        window=normalized[lo:hi]
        if not (title_ok or any(anchor.search(window) for anchor in anchors)):continue
        if check and not check.search(window):continue
        # The excerpt is normalized text, clearly marked as a search hint.
        # Negation, comparisons and other models still need human review.
        return window[:600]
    return None


def contradiction(draft,title,text):
    """Conservative counterevidence: same exact code in alternate variant title.
    4G bands on a 5G device are not evidence of a separate 4G SKU.
    """
    from manufacturer_facts import pattern
    from onliner.comparison import nrm
    if draft['field']!='radio':return None
    other='4g' if draft['value']=='5g' else '5g'
    s=nrm(title)
    if not pattern(other).search(s) or pattern(str(draft['value'])).search(s):return None
    model=nrm(draft['source_model'])
    if not (pattern(model).search(s) or (len(model.split())>=3 and pattern(model.split(' ',1)[1]).search(s))):return None
    normalized=nrm(text)
    for selector in draft['selectors']:
        m=pattern(nrm(selector)).search(normalized)
        if m:return (s+' · '+normalized[max(0,m.start()-120):m.end()+120])[:600]
    return None


def init(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS manufacturer_research_cache (
      proposal_id text PRIMARY KEY, draft_hash text NOT NULL, state text NOT NULL,
      source_url text, source_title text, excerpt text, checked_at timestamptz NOT NULL DEFAULT now(),
      retry_at timestamptz NOT NULL, error text)""")


def draft_hash(draft):
    # Invalidate old negative search cache after extractor improvement.
    return hashlib.sha256(('v2:'+json.dumps(draft,sort_keys=True,ensure_ascii=False)).encode()).hexdigest()


def cached(conn,proposals):
    if not proposals or not knowledge.exists(conn,'manufacturer_research_cache'):return {}
    ids=[p['id'] for p in proposals]
    rows=conn.execute("""SELECT proposal_id,draft_hash,state,source_url,source_title,excerpt,checked_at,retry_at,
        retry_at>now() AS fresh,error FROM manufacturer_research_cache WHERE proposal_id=ANY(%s)""",(ids,)).fetchall()
    return {r['proposal_id']:r for r in rows}


def public_result(p,row):
    if not row:return None
    if row['state']=='contradicted':return {'state':'contradicted','source_url':row['source_url'],'excerpt':row['excerpt']}
    if row['draft_hash']!=draft_hash(p['draft']):return None
    if row['state']!='found' or not row['fresh']:return {'state':row['state'] if row['fresh'] else 'expired','reason':row.get('error')}
    if not allowed_url(row['source_url'],domains_for(p['draft']['model'])):return {'state':'expired'}
    return dict(state='found',source_url=row['source_url'],title=row['source_title'],
                excerpt=row['excerpt'],checked_at=row['checked_at'].isoformat(),
                evidence=('Предлагаемая связь '+p['draft']['field']+' = '+str(p['draft']['value'])+
                          '. Фрагмент документа (нормализован): '+row['excerpt'])[:700])


def save(connect,p,state,source=None,error=None):
    url,title,part=source or (None,None,None)
    with knowledge.connection(connect) as conn:
        knowledge.prepare(conn,True);init(conn)
        conn.execute("""INSERT INTO manufacturer_research_cache
            (proposal_id,draft_hash,state,source_url,source_title,excerpt,retry_at,error)
            VALUES (%s,%s,%s,%s,%s,%s,now()+%s*interval '1 day',%s)
            ON CONFLICT(proposal_id) DO UPDATE SET draft_hash=EXCLUDED.draft_hash,state=EXCLUDED.state,
            source_url=EXCLUDED.source_url,source_title=EXCLUDED.source_title,excerpt=EXCLUDED.excerpt,
            checked_at=now(),retry_at=EXCLUDED.retry_at,error=EXCLUDED.error""",
            (p['id'],draft_hash(p['draft']),state,url,title,part,30 if state=='found' else 3,error))


def run(proposals,*,connect=None):
    start=time.monotonic()
    if os.getenv('MANUFACTURER_RESEARCH_ENABLED','1')!='1':return {'state':'disabled'}
    if not proposals:return {'state':'no_proposals','queries':0}
    providers=configured()
    if not providers:return {'state':'no_api_key','queries':0}
    with knowledge.connection(connect) as conn:
        knowledge.prepare(conn)
        old=cached(conn,proposals)
    stats={'state':'ok','queries':0,'downloads':0,'found':0,'cached':0,'unresolved':0,
           'unsupported_brand':0,'providers':{},'monthly_usage':{}}
    unavailable=set()
    rejected=Counter()
    def limited():
        return stats['queries']>=MAX_QUERIES or stats['downloads']>=MAX_DOWNLOADS or time.monotonic()-start>=SOFT_SECONDS
    with requests.Session() as session:
        session.trust_env=False
        for p in proposals:
            r=old.get(p['id'])
            if r and (r['state']=='contradicted' or (r['draft_hash']==draft_hash(p['draft']) and r['fresh'])):
                stats['cached']+=1;continue
            d=p['draft'];domains=domains_for(d['model']);parts=terms(d)
            if not domains or not parts:stats['unsupported_brand']+=1;continue
            if limited():
                stats['limited']=1;break
            # Query contains only the technical model and feature terms.
            query=' '.join('"'+str(x).replace('"','')+'"' for x in parts[:2])+' '+str(parts[2])
            domain=domains[0] if not r else domains[int(r['checked_at'].timestamp())%len(domains)]
            ordered_domains=[domain]+[x for x in domains if x!=domain]
            found=None;counter=None;complete=True;successful=False;seen=set();local=Counter()
            # Search the literal code alone as an alternative to quoted
            # family syntax; for radio also search for an alternate version.
            alternative=str(parts[1])+' '+str(parts[0])
            if d['field']=='radio':alternative=str(d['selectors'][0])+' '+str(parts[0])+' 4G LTE 5G model'
            queries=[query,alternative] if alternative!=query else [query]
            for provider,key,limit,search_query in [(n,k,l,q) for q in queries for n,k,l in providers]:
                if provider in unavailable:complete=False;continue
                if limited():complete=False;stats['limited']=1;break
                # A DB failure must stop requests rather than bypass the cap.
                used=reserve(connect,provider,limit)
                if used is None:
                    unavailable.add(provider);complete=False
                    stats.setdefault('quota_exhausted',[]).append(provider);continue
                stats['monthly_usage'][provider]=used
                stats['queries']+=1
                stats['providers'][provider]=stats['providers'].get(provider,0)+1
                try:urls=search(session,provider,key,search_query[:300],ordered_domains)
                except Exception as exc:
                    unavailable.add(provider);complete=False
                    stats.setdefault('provider_errors',[]).append(provider)
                    log.warning('MANUFACTURER_RESEARCH %s failed: %s',provider,type(exc).__name__)
                    continue
                successful=True;attempted=0
                for url in dict.fromkeys(urls):
                    if url in seen:continue
                    if not allowed_url(url,domains):local['domain_rejected']+=1;continue
                    if stats['downloads']>=MAX_DOWNLOADS or time.monotonic()-start>=SOFT_SECONDS:
                        complete=False;stats['limited']=1;break
                    seen.add(url);stats['downloads']+=1;attempted+=1
                    try:
                        final,title,text=fetch_html(session,url,domains)
                        contrary=contradiction(d,title,text)
                        if contrary:counter=(final,title,contrary);break
                        part=excerpt(d,title,text)
                        if part:
                            found=(final,title,part)
                            if d['field']!='radio':break
                        else:local['no_literal_evidence']+=1
                    except ValueError as exc:
                        reason=str(exc)
                        local[reason if re.fullmatch(r'(?:source_http_\d{3}|source_not_allowed|unsupported_document|body_limit|body_timeout|redirect_limit)',reason) else 'parse_error']+=1
                    except Exception as exc:local[type(exc).__name__]+=1
                    if attempted>=3:break
                if counter or (found and d['field']!='radio'):break
            rejected.update(local)
            if counter:
                save(connect,p,'contradicted',counter);stats['contradicted']=stats.get('contradicted',0)+1
            elif found and (d['field']!='radio' or complete):
                save(connect,p,'found',found);stats['found']+=1
            elif complete and successful:
                save(connect,p,'unresolved',error=json.dumps(dict(local),ensure_ascii=False));stats['unresolved']+=1
            else:
                stats['deferred']=stats.get('deferred',0)+1
            if len(unavailable)==len(providers):
                stats['state']='provider_error' if stats.get('provider_errors') else 'quota_exhausted'
                break
    stats['document_rejections']=dict(rejected)
    stats['seconds']=round(time.monotonic()-start,2)
    return stats
