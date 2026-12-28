"""Owner-provided authorized MTS CSV; no website requests or publication."""
import csv
import io
import re
from datetime import datetime,timezone,timedelta
from decimal import Decimal
from onliner.retail_stock import valid_url

REQUIRED={'name','price','currency','url','category','delivery_workdays','observed_at','vat_included','available'}
CATEGORIES={'smartphones','tablets','watches','headphones','laptops'}
MAX_BYTES=3_000_000

def prepare(data,now=None):
    if not isinstance(data,(bytes,bytearray)) or not 0<len(data)<=MAX_BYTES:
        raise ValueError('Недопустимый размер CSV')
    text=data.decode('utf-8-sig')
    header=text.splitlines()[0]
    delimiter=';' if ';' in header else ','
    reader=csv.DictReader(io.StringIO(text),delimiter=delimiter)
    if not reader.fieldnames or set(reader.fieldnames)!=REQUIRED or len(reader.fieldnames)!=len(REQUIRED):
        raise ValueError('Неверные колонки CSV: '+', '.join(sorted(REQUIRED)))
    now=now or datetime.now(timezone.utc)
    rows={}
    seen=set()
    for i,r in enumerate(reader,2):
        if i>20001:raise ValueError('Лимит 20000 строк')
        if None in r or any(v is None for v in r.values()):raise ValueError(f'Строка {i}: неверное число колонок')
        r={k:v.strip() for k,v in r.items()}
        url=r['url'];name=r['name'];category=r['category']
        try:
            if not valid_url('shop.mts.by',url) or not name or len(name)>300 or category not in CATEGORIES:raise ValueError()
            if r['currency']!='BYN' or r['vat_included'].casefold()!='true':raise ValueError()
            if not re.fullmatch(r'\d{1,5}(?:[.,]\d{1,2})?',r['price']):raise ValueError()
            amount=Decimal(r['price'].replace(',','.'))
            if not 0<amount<100000:raise ValueError()
            observed=datetime.fromisoformat(r['observed_at'].replace('Z','+00:00'))
            if observed.tzinfo is None or not now-timedelta(hours=12)<=observed<=now+timedelta(minutes=5):raise ValueError()
            days=None if not r['delivery_workdays'] else int(r['delivery_workdays'])
            if days is not None and not 0<=days<=30:raise ValueError()
            if r['available'].casefold() not in ('true','false') or url in seen:raise ValueError()
            seen.add(url)
        except (ValueError,TypeError,ArithmeticError):
            raise ValueError(f'Строка {i}: неверная цена, дата, НДС, URL, наличие, категория либо дубль') from None
        if r['available'].casefold()=='false':continue
        if re.search(r'уценк|восстановлен|б/у|витринн',name,re.I):continue
        rows[url]=dict(url=url,original_name=name,price=amount,category=category,
                       delivery_workdays=days,observed_at=observed)
    if not rows:raise ValueError('Нет свежих доступных товаров; старый прайс сохранён')
    return rows

def save(data):
    from retail_external import import_scope,LOCKS
    rows=prepare(data)
    with LOCKS['shop.mts.by']:
        import_scope('shop.mts.by',rows)
    return len(rows)

async def handle(update,context):
    import os,asyncio
    message=update.effective_message
    owner=os.getenv('OWNER_TELEGRAM_ID','').strip()
    if not owner or str(update.effective_user.id)!=owner:
        await message.reply_text('🔒 Только владелец может импортировать официальный прайс.')
        return
    if not message.document or not (message.document.file_name or '').lower().endswith('.csv') or not 0<(message.document.file_size or 0)<=MAX_BYTES:
        await message.reply_text('Нужен официальный CSV до 3 МБ. Старый прайс не изменён.')
        return
    try:
        f=await context.bot.get_file(message.document.file_id)
        data=await f.download_as_bytearray()
        count=await asyncio.to_thread(save,data)
        await message.reply_text(f'МТС: в отдельный поиск загружено {count} свежих позиций. Публикация не изменена.')
    except ValueError as exc:
        await message.reply_text(str(exc)[:500])
    except Exception:
        import logging
        logging.getLogger(__name__).exception('MTS authorized feed import failed')
        await message.reply_text('Импорт МТС не выполнен. Старый прайс сохранён.')
