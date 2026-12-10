"""Private, authorized read-only catalogue browsing; owner-only draft profiles."""
import asyncio
import json
import logging
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import CommandHandler, CallbackQueryHandler
import reference_catalog as catalog
import catalog_profiles as profiles

log=logging.getLogger(__name__)
PAGE=12
SOURCE={'onliner':'Onliner','mobistore':'MobiStore'}


def panel_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('📊 Общая статистика',callback_data='cat:stats')],
        [InlineKeyboardButton('🔍 Поиск по справочнику',callback_data='cat:search')],
        [InlineKeyboardButton('🗂 Категории',callback_data='cat:category:0'),
         InlineKeyboardButton('🏭 Производители',callback_data='cat:brand:0')],
        [InlineKeyboardButton('📋 Характеристики категорий',callback_data='cat:profiles')],
        [InlineKeyboardButton('🧠 Этапы обучения',callback_data='cat:learning')],
    ])


def home_keyboard():
    return InlineKeyboardMarkup([[InlineKeyboardButton('⬅️ Справочник',callback_data='cat:home')]])


def short(value,n=120):
    return ' '.join(str(value or '').split())[:n] or '—'


def profile_text(row):
    if not row:
        return 'Профиль категории не задан. Точное совпадение по новой схеме пока не подтверждается.'
    lines=[f"📋 {short(row['category'])} · версия {row['revision']}",
           'Черновой профиль. Не влияет на действующий поиск.']
    for f in row['fields']:
        lines.append(f"{'Обяз.' if f['required'] else 'Доп.'} {short(f['label'],70)} ({f['key']})"
                     + (f", {f['unit']}" if f['unit'] else ''))
    return '\n'.join(lines)


async def show_panel(message):
    await message.reply_text('📚 База знаний о товарах\n'
        'Записи источников, не подтверждённые уникальные товары и не наличие у поставщиков.',
        reply_markup=panel_keyboard())


async def show_search(message, query):
    if len(query)>200:
        await message.reply_text('Запрос до 200 символов.',reply_markup=home_keyboard())
        return
    rows=await asyncio.to_thread(catalog.discover,query,limit=11)
    lines=[f'🔍 Справочник: {short(query,200)}',
           'Кандидаты по токенам, не подтверждённые совпадения.']
    for row in rows[:10]:
        lines.append(f"\n{SOURCE.get(row['source'],row['source'])} · {short(row['category'],70)}"
                     f"\n{short(row['brand'],55)} · {short(row['title'],130)}"
                     + (f" · {short(row['variant_label'],65)}" if row['variant_label'] else '')
                     + f"\nID: {short(row['external_id'],45)} · сверка #{row['last_job_id']}")
    if not rows:lines.append('Нет записей. Это не означает, что товара нет у поставщиков.')
    if len(rows)>10:lines.append('\nПервые 10 записей. Уточни запрос.')
    await message.reply_text('\n'.join(lines),reply_markup=home_keyboard())


def private(update):
    return bool(update.effective_chat and update.effective_chat.type=='private')


def register(app, allowed, is_owner):
    async def command(update,context):
        if not allowed(update) or not private(update):
            await update.effective_message.reply_text('🔒 Справочник доступен авторизованным пользователям в личном чате.')
            return
        query=' '.join(context.args).strip()
        try:
            if query:await show_search(update.effective_message,query)
            else:await show_panel(update.effective_message)
        except Exception as exc:
            log.warning('Catalog command failed: %s',type(exc).__name__)
            await update.effective_message.reply_text('Справочник недоступен. Если он ещё пуст, запусти сверку Onliner.',reply_markup=home_keyboard())

    async def schema(update,context):
        if not allowed(update) or not private(update):
            await update.effective_message.reply_text('🔒 Нет доступа.')
            return
        message=update.effective_message
        raw=(message.text or '').split(maxsplit=1)
        if len(raw)<2:
            await message.reply_text('Просмотр: /catalog_schema Ноутбуки\n'
                'Владелец может сохранить черновой профиль:\n'
                '/catalog_schema Категория | [{"key":"mpn","label":"Артикул","kind":"code","required":true}]\n'
                'Типы: text, code, number, boolean. Для number можно указать unit.')
            return
        category,sep,payload=raw[1].partition('|')
        category=category.strip()
        if sep and not is_owner(update):
            await message.reply_text('🔒 Изменять профиль может только владелец.')
            return
        try:
            if sep:
                row=await asyncio.to_thread(profiles.save_profile,category,json.loads(payload),update.effective_user.id)
            else:
                row=await asyncio.to_thread(profiles.get_profile,category)
            await message.reply_text(profile_text(row),reply_markup=home_keyboard())
        except ValueError as exc:
            await message.reply_text(f'Некорректный профиль: {str(exc)[:200]}')
        except Exception as exc:
            log.warning('Catalog schema failed: %s',type(exc).__name__)
            await message.reply_text('Не удалось получить или сохранить профиль.')

    async def callback(update,context):
        query=update.callback_query
        if not allowed(update) or not private(update):
            await query.answer('Нет доступа',show_alert=True)
            return
        await query.answer()
        message=query.message
        action=(query.data or '').split(':')
        try:
            kind=action[1]
            if kind=='home':
                await show_panel(message)
            elif kind=='search':
                await message.reply_text('Напиши /catalog и название, например:\n/catalog iPhone 16 Pro\n'
                    '/catalog Bosch WGG\nОбычный /find по-прежнему ищет у поставщиков.',reply_markup=home_keyboard())
            elif kind=='stats':
                data=await asyncio.to_thread(catalog.overview)
                lines=['📊 Накопленные записи справочника',f"Всего: {data['total']}",
                       f"Категорий (исходные названия): {data['categories']}",
                       f"Производителей: {data['brands']}",f"Последняя сверка: {data['last_job'] or '—'}"]
                lines.extend(f"{SOURCE.get(k,k)}: {v}" for k,v in data['sources'].items())
                lines.append('Не количество уникальных товаров.')
                await message.reply_text('\n'.join(lines),reply_markup=home_keyboard())
            elif kind in ('category','brand') and len(action)==3:
                offset=int(action[2])
                rows=await asyncio.to_thread(catalog.groups,kind,offset=offset,limit=PAGE+1)
                lines=['🗂 Категории' if kind=='category' else '🏭 Производители',
                       'Количество записей источников:']
                lines.extend(f"{short(r['label'],85)} — {r['n']} (O: {r['onliner']}, M: {r['mobistore']})" for r in rows[:PAGE])
                if not rows:lines.append('Нет записей.')
                nav=[]
                if offset>0:nav.append(InlineKeyboardButton('◀️',callback_data=f'cat:{kind}:{max(0,offset-PAGE)}'))
                if len(rows)>PAGE:nav.append(InlineKeyboardButton('▶️',callback_data=f'cat:{kind}:{offset+PAGE}'))
                keys=[nav] if nav else []
                keys.append([InlineKeyboardButton('⬅️ Справочник',callback_data='cat:home')])
                await message.reply_text('\n'.join(lines),reply_markup=InlineKeyboardMarkup(keys))
            elif kind=='profiles':
                rows=await asyncio.to_thread(profiles.profiles)
                lines=['📋 Черновые профили категорий (до 200)', 'Просмотр: /catalog_schema Название категории']
                lines.extend(f"{short(r['category'],70)} · v{r['revision']} · {len(r['fields'])} полей" for r in rows[:30])
                if len(rows)>30:lines.append('Другие профили доступны по названию через /catalog_schema.')
                await message.reply_text('\n'.join(lines),reply_markup=home_keyboard())
            elif kind=='learning':
                await message.reply_text('🧠 Универсальное обучение ещё не подключено.\n'
                    'Справочник и профили — фундамент. Старое обучение цветам остаётся в /onliner.',
                    reply_markup=home_keyboard())
        except Exception as exc:
            log.warning('Catalog action failed: %s',type(exc).__name__)
            await message.reply_text('Не удалось прочитать справочник. Попробуй позже.',reply_markup=home_keyboard())

    app.add_handler(CommandHandler('catalog',command))
    app.add_handler(CommandHandler('catalog_schema',schema))
    app.add_handler(CallbackQueryHandler(callback,pattern=r'^cat:'))
