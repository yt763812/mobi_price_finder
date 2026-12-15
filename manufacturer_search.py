"""Search provider adapters and durable per-provider monthly request budgets.

Only technical search terms go to providers. No automatic paid-mode upgrade.
Count reservations before HTTP, including failed attempts; never refund.
"""
import json
import os
import time
import catalog_knowledge as knowledge

PROVIDERS={
    'exa':('EXA_API_KEY',2000),
    'tavily':('TAVILY_API_KEY',800),
    'brave':('BRAVE_SEARCH_API_KEY',800),
}


def configured():
    order=os.getenv('MANUFACTURER_SEARCH_PROVIDERS','exa,tavily,brave')
    out=[]
    for name in dict.fromkeys(x.strip().lower() for x in order.split(',')):
        if name not in PROVIDERS:continue
        env,default=PROVIDERS[name]
        key=os.getenv(env,'').strip()
        if not key:continue
        try:limit=int(os.getenv('MANUFACTURER_'+name.upper()+'_MONTHLY_LIMIT',str(default)))
        except ValueError:limit=0
        # The default is also a hard ceiling in this free-credit pilot.
        limit=max(0,min(default,limit))
        if limit:out.append((name,key,limit))
    return out


def reserve(connect,provider,limit):
    if provider not in PROVIDERS or not 1<=limit<=PROVIDERS[provider][1]:return None
    with knowledge.connection(connect) as conn:
        knowledge.prepare(conn,True)
        conn.execute("""CREATE TABLE IF NOT EXISTS manufacturer_search_usage (
            provider text NOT NULL, month_start date NOT NULL,
            requests integer NOT NULL CHECK(requests>=0),
            PRIMARY KEY(provider,month_start))""")
        row=conn.execute("""INSERT INTO manufacturer_search_usage(provider,month_start,requests)
            VALUES (%s,date_trunc('month',now() AT TIME ZONE 'UTC')::date,1)
            ON CONFLICT(provider,month_start) DO UPDATE SET requests=manufacturer_search_usage.requests+1
            WHERE manufacturer_search_usage.requests<%s RETURNING requests""",(provider,limit)).fetchone()
        return row['requests'] if row else None


def read_limited(response,limit):
    chunks=[];size=0;started=time.monotonic()
    for chunk in response.iter_content(chunk_size=16384):
        if time.monotonic()-started>8:raise ValueError('body_timeout')
        size+=len(chunk)
        if size>limit:raise ValueError('body_limit')
        chunks.append(chunk)
    return b''.join(chunks)


def search(session,provider,key,query,domains):
    """Use only the basic search endpoint. Return URLs, not search snippets."""
    common=dict(timeout=(3,6),allow_redirects=False,stream=True)
    if provider=='exa':
        response=session.post('https://api.exa.ai/search',
            headers={'x-api-key':key,'Accept':'application/json'},
            json={'query':query,'type':'lite','numResults':5,'includeDomains':domains},**common)
    elif provider=='tavily':
        response=session.post('https://api.tavily.com/search',
            headers={'Authorization':'Bearer '+key,'Accept':'application/json'},
            json={'query':query,'search_depth':'basic','max_results':5,'include_domains':domains,
                  'include_answer':False,'include_raw_content':False,'auto_parameters':False},**common)
    elif provider=='brave':
        # Brave uses one site filter per request. Always validate returned URLs.
        response=session.get('https://api.search.brave.com/res/v1/web/search',
            headers={'X-Subscription-Token':key,'Accept':'application/json'},
            params={'q':query+' site:'+domains[0],'count':5},**common)
    else:raise ValueError('unknown_search_provider')
    with response as r:
        if r.status_code!=200:raise ValueError('search_http_'+str(r.status_code))
        data=json.loads(read_limited(r,250000))
        rows=data.get('web',{}).get('results',[]) if provider=='brave' else data.get('results',[])
        if not isinstance(rows,list):raise ValueError('search_result_format')
        return [r['url'] for r in rows[:5] if isinstance(r,dict) and isinstance(r.get('url'),str)]
