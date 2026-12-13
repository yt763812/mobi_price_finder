"""Private, authorized read-only catalogue browsing; owner-only draft profiles."""
import asyncio
import json
import logging
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from price_history_webapp import public_url
from telegram.ext import CommandHandler, CallbackQueryHandler
import reference_catalog as catalog
import catalog_profiles as profiles
import canonical_catalog as canonical
import supplier_recognition as recognition
import catalog_knowledge as knowledge
import manufacturer_facts as manufacturer
import catalog_fact_candidates as technical

log=logging.getLogger(__name__)
PAGE=12
SOURCE={'onliner':'Onliner','mobistore':'MobiStore'}


def learning_link():
    url=public_url()
    return [[InlineKeyboardButton('🧠 Центр обучения · Web App',web_app=WebAppInfo(url=url+'/learning'))]] if url else []


def panel_keyboard():
    return InlineKeyboardMarkup(learning_link()+[
        [InlineKeyboardButton('📊 Общая статистика',callback_data='cat:stats')],
        [InlineKeyboardButton('🔍 Поиск по справочнику',callback_data='cat:search')],
        [InlineKeyboardButton('🗂 Категории',callback_data='cat:category:0'),
         InlineKeyboardButton('🏭 Производители',callback_data='cat:brand:0')],
        [InlineKeyboardButton('📋 Характеристики категорий',callback_data='cat:profiles')],
        [InlineKeyboardButton('🧩 Модели и модификации',callback_data='cat:models')],
        [InlineKeyboardButton('🔬 Распознавание поставщиков',callback_data='cat:recognition')],
        [InlineKeyboardButton('🧠 База знаний и обучение',callback_data='cat:learning')],
        [InlineKeyboardButton('🏭 Технические факты производителей',callback_data='cat:facts:0')],
        [InlineKeyboardButton('📥 Технические сведения каталогов',callback_data='cat:techhints')],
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


def draft_summary(data):
    if not data:return 'Группы ещё не построены. Владелец может нажать «Построить» без новой сверки.'
    return (f"🧩 Черновые группы · версия {data['version']}\nМоделей: {data['models']}\n"
            f"Модификаций: {data['variants']}\nСвязанных записей: {data['observations']}\n"
            f"Групп с обоими источниками: {data.get('multi_source_variants',0)}\n"
            'Это гипотезы, не подтверждённые закупочные совпадения.')


def draft_keyboard(owner):
    rows=[[InlineKeyboardButton('🔍 Как искать модели',callback_data='cat:modelhelp')]]
    if owner:rows.append([InlineKeyboardButton('🔄 Построить / обновить',callback_data='cat:build')])
    rows.append([InlineKeyboardButton('⬅️ Справочник',callback_data='cat:home')])
    return InlineKeyboardMarkup(rows)


def recognition_keyboard(owner):
    rows=[[InlineKeyboardButton('📊 Последний тест',callback_data='cat:recognitionlast')],
          [InlineKeyboardButton('📋 Примеры теста',callback_data='cat:recognitionexamples')]]
    if owner:
        rows.append([InlineKeyboardButton('🔬 Тест по последней сверке',callback_data='cat:recognitionrun')])
        rows.append([InlineKeyboardButton('🔁 Повторить исходный тест v1',callback_data='cat:recognitionreplay')])
        rows.append([InlineKeyboardButton('🧠 Тест с обучением',callback_data='cat:recognitionlearned')])
    rows.append([InlineKeyboardButton('⬅️ Справочник',callback_data='cat:home')])
    return InlineKeyboardMarkup(rows)


def recognition_summary(data):
    if not data:return 'Диагностический тест ещё не запускался.'
    c=data['counts']
    result=(f"🔬 Сверка #{data['job_id']} · тест v{data.get('version',1)}\n"
            f"Проверено примеров: {data['sampled']} из {data['report_rows']} карточек с ID без цены\n"
            f"Целевая модель первая: {c.get('target_top1',0)}\n"
            f"Целевая модель на позициях 2–8: {c.get('target_top8',0)}\n"
            f"Целевая модель не найдена среди кандидатов: {c.get('target_not_retrieved',0)}\n"
            f"Нет кандидатов: {c.get('no_candidates',0)}\n"
            f"Целевой группы нет в справочнике: {c.get('target_not_in_drafts',0)}\n"
            f"Ограниченная выдача: {c.get('bounded_results',0)}\n"
            f"Время: {data['seconds']} сек.\n"
            'Это оценка поиска модели, не доказательство точного совпадения или закупки.')
    if data.get('version',1)>=2:
        result+= (f"\n\nПричины пропуска цели:\nНет в отборе: {c.get('miss_no_posting',0)}"
                  f"\nНе прошла фильтр: {c.get('miss_filtered',0)}"
                  f"\nЗа пределами пула: {c.get('miss_outside_pool',0)}"
                  f"\nНиже топ-8: {c.get('miss_below_top8',0)}"
                  f"\nОграничение пула: {c.get('pool_limited',0)}; выдачи: {c.get('output_limited',0)}")
    if data.get('learned'):
        result+=f"\nРежим с подтверждёнными знаниями: использовано в {c.get('knowledge_used',0)} примерах. Не независимая оценка обучения."
    paired=data.get('comparison')
    if paired:
        n=paired.get('comparable',0)
        result+=(f"\n\nПовтор исходной выборки (текущий справочник)\nСопоставимых целей: {n}"
                 f"\nИзменившиеся/неизвестные группы: {paired.get('changed_targets',0)}"
                 f"\nТоп-1: {paired.get('before_top1',0)} → {paired.get('after_top1',0)}"
                 f"\nТоп-8: {paired.get('before_top8',0)} → {paired.get('after_top8',0)}"
                 f"\nУлучшено: {paired.get('improved',0)}; потеряно: {paired.get('regressed',0)}")
    return result


def knowledge_keyboard():
    return InlineKeyboardMarkup(learning_link()+[
        [InlineKeyboardButton('📋 Группы для обучения',callback_data='cat:kgroups:0')],
        [InlineKeyboardButton('📚 Правила',callback_data='cat:krules:0'),
         InlineKeyboardButton('🕘 История',callback_data='cat:khistory:0')],
        [InlineKeyboardButton('❔ Как обучать',callback_data='cat:khelp')],
        [InlineKeyboardButton('⬅️ Справочник',callback_data='cat:home')]])


def knowledge_page(kind,offset,more,size):
    nav=[]
    if offset:nav.append(InlineKeyboardButton('◀️',callback_data=f'cat:{kind}:{max(0,offset-size)}'))
    if more:nav.append(InlineKeyboardButton('▶️',callback_data=f'cat:{kind}:{offset+size}'))
    rows=[nav] if nav else []
    rows.append([InlineKeyboardButton('⬅️ Обучение',callback_data='cat:learning')])
    return InlineKeyboardMarkup(rows)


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

    async def models(update,context):
        if not allowed(update) or not private(update):
            await update.effective_message.reply_text('🔒 Нет доступа.')
            return
        message=update.effective_message
        query=' '.join(context.args).strip()
        try:
            if not query:
                await message.reply_text(draft_summary(await asyncio.to_thread(canonical.overview)),
                                         reply_markup=draft_keyboard(is_owner(update)))
                return
            if len(query)>200:
                await message.reply_text('Запрос до 200 символов.')
                return
            rows=await asyncio.to_thread(canonical.discover_models,query)
            lines=['🧩 Черновые модели, не точные совпадения.']
            if not rows:lines.append('Нет групп. Построй справочник или уточни запрос.')
            for row in rows[:8]:
                lines.append(f"{short(row['brand'],40)} {short(row['model'],100)}\n"
                    f"{short(row['category'],50)} · групп {row['variants']} · записей {row['observations']}\n"
                    f"/catalog_model {row['model_id']}")
            if len(rows)>8:lines.append('Первые 8 групп. Уточни запрос.')
            await message.reply_text('\n\n'.join(lines),reply_markup=home_keyboard())
        except Exception as exc:
            log.warning('Draft model search failed: %s',type(exc).__name__)
            await message.reply_text('Не удалось прочитать группы.',reply_markup=home_keyboard())

    async def model(update,context):
        if not allowed(update) or not private(update):
            await update.effective_message.reply_text('🔒 Нет доступа.')
            return
        message=update.effective_message
        try:
            item,rows=await asyncio.to_thread(canonical.model_details,' '.join(context.args))
            if not item or not rows:
                await message.reply_text('Активная группа не найдена.',reply_markup=home_keyboard())
                return
            lines=[f"🧩 {short(item['brand'])} {short(item['model'])}",short(item['category']),
                   'Черновые модификации:']
            for row in rows[:10]:
                desc=', '.join(f'{k}: {short(v,70)}' for k,v in row['evidence'].items()) or 'Характеристики не выделены'
                lines.append(f"• {desc} · {row['observations']} записей ({', '.join(row['sources'])})")
            if len(rows)>10:lines.append('Первые 10 групп.')
            await message.reply_text('\n'.join(lines),reply_markup=home_keyboard())
        except ValueError:
            await message.reply_text('Используй ID из /catalog_models Название.')
        except Exception as exc:
            log.warning('Draft model details failed: %s',type(exc).__name__)
            await message.reply_text('Не удалось открыть группу.')

    async def match(update,context):
        if not allowed(update) or not private(update):
            await update.effective_message.reply_text('🔒 Нет доступа.')
            return
        message=update.effective_message
        name=' '.join(context.args).strip()
        supplier_id=None
        # Optional stable supplier ID, e.g. /catalog_match 17 | original title.
        prefix,sep,rest=name.partition('|')
        if sep and prefix.strip().isdigit():
            supplier_id=int(prefix.strip());name=rest.strip()
        if not name or len(name)>300:
            await message.reply_text('Используй /catalog_match и оригинальное название поставщика (до 300 символов).')
            return
        try:
            result=await asyncio.to_thread(recognition.recognize,name,supplier_id=supplier_id)
            lines=[f'🔬 {short(name,200)}','Кандидаты, не подтверждённые совпадения.']
            if result['status']=='no_catalog':lines.append('Сначала построй модели и модификации.')
            elif not result['models']:lines.append('Кандидатов нет в ограниченной выдаче.')
            for m in result['models'][:5]:
                lines.append(f"\n{short(m['brand'],40)} {short(m['model'],110)} · {short(m['category'],55)}")
                if m.get('knowledge_rule_ids'):lines.append('Подсказка модели: правило '+', '.join(map(str,m['knowledge_rule_ids'])))
                for fact in m.get('knowledge_facts',[])[:3]:
                    lines.append(f"Знание #{fact['id']}: {short(fact['field'],35)} · {short(fact['phrase'],45)} → {short(fact['value'],45)} (не отменяет конфликт)")
                if m['missing_model_tokens']:lines.append('Не указано в модели поставщика: '+short(' '.join(m['missing_model_tokens']),100))
                if m['remaining_tokens']:lines.append('Требуют проверки: '+short(' '.join(m['remaining_tokens']),100))
                for v in m['variants'][:2]:
                    evidence=', '.join(f'{k}={short(val,50)}' for k,val in v['evidence'].items()) or 'нет выделенных полей'
                    reasons=', '.join(v['conflicts']) or 'нет явного конфликта'
                    lines.append('• '+short(evidence,110)+'; '+short(reasons,80))
                    if v['missing']:lines.append('  Не подтверждено: '+short(', '.join(v['missing']),90))
            if result.get('truncated') or len(result['models'])>5:lines.append('Показана ограниченная выдача.')
            await message.reply_text('\n'.join(lines)[:3800],reply_markup=recognition_keyboard(is_owner(update)))
        except Exception as exc:
            log.warning('Recognition failed: %s',type(exc).__name__)
            await message.reply_text('Не удалось выполнить диагностику.',reply_markup=home_keyboard())

    async def rule(update,context):
        if not allowed(update) or not private(update) or not is_owner(update):
            await update.effective_message.reply_text('🔒 Обучение доступно владельцу в личном чате.')
            return
        message=update.effective_message
        raw=(message.text or '').split(maxsplit=1)
        try:
            parts=[p.strip() for p in raw[1].split('|')] if len(raw)==2 else []
            if len(parts)==5 and parts[0]=='model_alias':
                kind,mid,sid,phrase,evidence=parts
                kwargs={}
            elif len(parts)==7 and parts[0]=='attribute':
                kind,mid,sid,field,phrase,value,evidence=parts
                kwargs=dict(field=field,value=value)
            else:raise ValueError('Формат см. в разделе «Как обучать».')
            row=await asyncio.to_thread(knowledge.accept,mid,int(sid),kind,phrase,evidence,
                                        update.effective_user.id,**kwargs)
            await message.reply_text(f"✅ Правило #{row['id']} сохранено. Только диагностика.",
                                     reply_markup=knowledge_keyboard())
        except ValueError as exc:
            await message.reply_text(str(exc)[:300],reply_markup=knowledge_keyboard())
        except Exception as exc:
            log.warning('Knowledge save failed: %s',type(exc).__name__)
            await message.reply_text('Не удалось сохранить правило.',reply_markup=knowledge_keyboard())

    async def revoke_rule(update,context):
        if not allowed(update) or not private(update) or not is_owner(update):
            await update.effective_message.reply_text('🔒 Нет доступа.')
            return
        try:
            if len(context.args)!=1:raise ValueError('Используй /catalog_revoke ID.')
            rid=int(context.args[0])
            if not 0<rid<=9223372036854775807:raise ValueError('Некорректный ID.')
            await asyncio.to_thread(knowledge.revoke,rid,update.effective_user.id)
            await update.effective_message.reply_text(f'Правило #{rid} отозвано. История сохранена.',
                                                     reply_markup=knowledge_keyboard())
        except ValueError as exc:
            await update.effective_message.reply_text(str(exc)[:300],reply_markup=knowledge_keyboard())
        except Exception as exc:
            log.warning('Knowledge revoke failed: %s',type(exc).__name__)
            await update.effective_message.reply_text('Не удалось отозвать правило.')

    async def hints_command(update,context):
        if not allowed(update) or not private(update):return
        msg=update.effective_message
        query=' '.join(context.args)
        try:
            rows=await asyncio.to_thread(technical.search,query)
            lines=['📥 Наблюдения каталогов. Не подтверждённые производителем факты.']
            for r in rows:
                lines.append(f"{short(r['brand'],40)} · {short(r['title'],140)}\n"
                             f"Коды: {short(', '.join(r['codes']),100)}; поля: {short(r['fields'],160)}\n"
                             f"{r['source']} {r['scope']}/{r['external_id']} · сверка #{r['last_job_id']}")
            if not rows:lines.append('Ничего не найдено.')
            await msg.reply_text('\n\n'.join(lines)[:3900],reply_markup=home_keyboard())
        except ValueError as exc:
            await msg.reply_text(str(exc))
        except Exception as exc:
            log.warning('Catalog technical search: %s',type(exc).__name__)
            await msg.reply_text('Не удалось прочитать наблюдения.')

    async def fact_command(update,context):
        if not allowed(update) or not private(update) or not is_owner(update):
            await update.effective_message.reply_text('🔒 Изменять факты может только владелец.')
            return
        msg=update.effective_message
        raw=(msg.text or '').split(maxsplit=1)
        if len(raw)<2:
            await msg.reply_text('Формат /catalog_fact JSON. Поля: kind, model, source_model, selectors, field, value, mode, replacement, source_url, evidence. Вносить только проверенные факты.')
            return
        try:
            if len(raw[1])>3500:raise ValueError('Слишком длинная запись.')
            fact_id=await asyncio.to_thread(manufacturer.accept,json.loads(raw[1]),update.effective_user.id)
            await msg.reply_text(f'Факт #{fact_id} сохранён. Только теневая проверка; публикации нет.')
        except ValueError as exc:
            await msg.reply_text(str(exc)[:300])
        except Exception as exc:
            log.warning('Manufacturer fact save: %s',type(exc).__name__)
            await msg.reply_text('Не удалось сохранить факт.')

    async def fact_revoke(update,context):
        if not allowed(update) or not private(update) or not is_owner(update):
            await update.effective_message.reply_text('🔒 Нет доступа.')
            return
        try:
            fact_id=int(context.args[0])
            await asyncio.to_thread(manufacturer.revoke,fact_id,update.effective_user.id)
            await update.effective_message.reply_text(f'Факт #{fact_id} отозван.')
        except (ValueError,IndexError):
            await update.effective_message.reply_text('Используй /catalog_fact_revoke ID активного факта.')
        except Exception as exc:
            log.warning('Manufacturer fact revoke: %s',type(exc).__name__)
            await update.effective_message.reply_text('Не удалось отозвать факт.')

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
            elif kind=='models':
                await message.reply_text(draft_summary(await asyncio.to_thread(canonical.overview)),
                                         reply_markup=draft_keyboard(is_owner(update)))
            elif kind=='modelhelp':
                await message.reply_text('Напиши /catalog_models iPad Pro или /catalog_models AirPods Max.\n'
                    'Для подробностей скопируй команду /catalog_model с ID группы.',
                    reply_markup=draft_keyboard(is_owner(update)))
            elif kind=='build':
                if not is_owner(update):
                    await message.reply_text('🔒 Построить группы может только владелец.')
                    return
                await message.reply_text('Построение из сохранённых каталогов, без прохода по прайсам.')
                data=await asyncio.to_thread(canonical.build)
                await message.reply_text(draft_summary(data),reply_markup=draft_keyboard(True))
            elif kind=='recognition':
                await message.reply_text('🔬 Распознавание товаров поставщиков (тестовый режим)\n'
                    'Для проверки названия: /catalog_match Apple iPad Pro 11 M5 256 Silver Wi-Fi (MDWL4)\n'
                    'Тест по последней сверке использует сохранённые строки отказов, без прохода по всем прайсам.',
                    reply_markup=recognition_keyboard(is_owner(update)))
            elif kind in ('recognitionrun','recognitionreplay','recognitionlearned'):
                if not is_owner(update):
                    await message.reply_text('🔒 Запуск теста доступен владельцу.')
                    return
                learned=kind=='recognitionlearned'
                replay=kind!='recognitionrun'
                await message.reply_text('Повторяю исходную выборку v1.' if replay else 'Проверяю сохранённые примеры последней сверки.')
                try:
                    data=await asyncio.to_thread(recognition.run_sample,replay=replay,learned=learned)
                except ValueError as exc:
                    await message.reply_text(str(exc),reply_markup=recognition_keyboard(True))
                    return
                await message.reply_text(recognition_summary(data),reply_markup=recognition_keyboard(True))
            elif kind=='recognitionlast':
                data,_=await asyncio.to_thread(recognition.last_sample)
                await message.reply_text(recognition_summary(data),reply_markup=recognition_keyboard(is_owner(update)))
            elif kind=='recognitionexamples':
                _,examples=await asyncio.to_thread(recognition.last_sample)
                lines=['📋 Примеры последнего теста. Это не подтверждённые соответствия.']
                # First show missed targets, then retrieved ones.
                examples=sorted(examples,key=lambda e:e['status'] in ('target_top1','target_top8'))
                for e in examples[:5]:
                    lines.append(f"\n{short(e['target'],100)} · {short(e['target_color'],50)}\n"
                        f"{short(e['supplier'],50)}: {short(e['name'],140)}\n"
                        f"Старый отказ: {short(e['legacy_reason'],70)} · тест: {e['status']}"
                        f" · этап: {e.get('trace',{}).get('stage','—')}")
                    for option in e['options'][:2]:
                        lines.append(f"• {short(option['brand'],35)} {short(option['model'],100)}")
                if not examples:lines.append('Нет примеров.')
                await message.reply_text('\n'.join(lines)[:3800],reply_markup=recognition_keyboard(is_owner(update)))
            elif kind=='profiles':
                rows=await asyncio.to_thread(profiles.profiles)
                lines=['📋 Черновые профили категорий (до 200)', 'Просмотр: /catalog_schema Название категории']
                lines.extend(f"{short(r['category'],70)} · v{r['revision']} · {len(r['fields'])} полей" for r in rows[:30])
                if len(rows)>30:lines.append('Другие профили доступны по названию через /catalog_schema.')
                await message.reply_text('\n'.join(lines),reply_markup=home_keyboard())
            elif kind=='learning':
                data=await asyncio.to_thread(knowledge.overview)
                await message.reply_text(f"🧠 База знаний\nАктивных правил: {data['active']}\n"
                    f"Псевдонимов моделей: {data['aliases']}\nСвязей характеристик: {data['attributes']}\n"
                    f"Отозвано: {data['revoked']}\nТолько диагностика. Старое обучение цветам в /onliner не изменено.",
                    reply_markup=knowledge_keyboard())
            elif kind=='techhints':
                data=await asyncio.to_thread(technical.overview)
                lines=['📥 Технические сведения каталогов (черновые наблюдения)',
                       f"Записей: {data['total']}; с кодами: {data['codes']}; с характеристиками: {data['fields']}",
                       f"Брендов: {data['brands']}; категорий: {data['categories']}",
                       'Не число подтверждённых фактов; возможны неоднозначные обозначения.']
                lines.extend(f"{short(r['category'],80)} — {r['n']}" for r in data['groups'])
                lines.append('Поиск: /catalog_hints код или модель. Для рабочего факта требуется источник производителя.')
                await message.reply_text('\n'.join(lines)[:3900],reply_markup=home_keyboard())
            elif kind=='facts' and len(action)==3:
                offset=int(action[2])
                data=await asyncio.to_thread(manufacturer.overview,offset)
                lines=[f"🏭 Технические факты · активных {data['active']}",
                       'Сведения производителей, а не подтверждённые закупки.']
                rows=data['rows']
                for r in rows[:5]:
                    f=r['data']
                    lines.append(f"#{r['id']} · {'активно' if r['active'] else 'отозвано'} · {short(f['model'],100)}\n"
                                 f"{f['field']}: {short(f['value'],160)} · {f['mode']}\n"
                                 f"{short(', '.join(f['selectors']),160)}\n{f['source_url']}")
                if not rows:lines.append('Факты появятся после первой теневой сверки.')
                nav=[]
                if offset:nav.append(InlineKeyboardButton('◀️',callback_data=f'cat:facts:{max(0,offset-5)}'))
                if len(rows)>5:nav.append(InlineKeyboardButton('▶️',callback_data=f'cat:facts:{offset+5}'))
                keyboard=([nav] if nav else [])+[[InlineKeyboardButton('⬅️ Справочник',callback_data='cat:home')]]
                if is_owner(update):lines.append('Добавить: /catalog_fact JSON; отозвать: /catalog_fact_revoke ID.')
                await message.reply_text('\n\n'.join(lines)[:3900],reply_markup=InlineKeyboardMarkup(keyboard),disable_web_page_preview=True)
            elif kind=='khelp':
                await message.reply_text('Сначала проверь реальное соответствие модели, а не только похожее название.\n'
                    'Владелец сохраняет подтверждённый псевдоним:\n'
                    '/catalog_rule model_alias | ID модели | ID поставщика | фраза модели | основание\n\n'
                    'Связь характеристики (пока отображается как знание):\n'
                    '/catalog_rule attribute | ID модели | ID поставщика | ключ поля | фраза | эталонное значение | основание\n\n'
                    'ID поставщика 0 — только для осознанно общей связи. Псевдоним действует в поиске модели, не подтверждает модификацию.\n'
                    'Проверка с поставщиком: /catalog_match ID поставщика | название\n'
                    'Отзыв: /catalog_revoke ID правила. Сохраняется история.',
                    reply_markup=knowledge_keyboard())
            elif kind=='kgroups' and len(action)==3:
                offset=int(action[2])
                rows=await asyncio.to_thread(knowledge.review_groups,offset)
                lines=['📋 Группы примеров для проверки (не готовые правила)']
                for g in rows[:3]:
                    lines.append(f"\n{short(g['target'],100)} · {short(g['category'],50)}\n"
                        f"{short(g['supplier'],60)} · ID поставщика: {g['supplier_id'] or 'не найден'}\n"
                        f"Строк: {len(g['names'])}; пропусков: {g['misses']}\n"
                        f"ID модели: {g['model_id']}")
                    lines.extend('• '+short(n,150) for n in g['names'][:2])
                    lines.append('Проверь: /catalog_model '+g['model_id'])
                if not rows:lines.append('Нет примеров. Сначала выполни тест распознавания.')
                await message.reply_text('\n'.join(lines)[:3800],reply_markup=knowledge_page(kind,offset,len(rows)>3,3))
            elif kind in ('krules','khistory') and len(action)==3:
                offset=int(action[2])
                history=kind=='khistory'
                rows=await asyncio.to_thread(knowledge.list_rules,offset,history)
                lines=['🕘 История решений' if history else '📚 Подтверждённые правила']
                for r in rows[:5]:
                    if history:
                        snap=r['snapshot']
                        lines.append(f"#{r['rule_id']} · {r['action']} · {r['changed_at']}\n{short(snap['phrase'],120)}")
                    else:
                        lines.append(f"#{r['id']} · {'активно' if r['active'] else 'отозвано'} · {short(r['brand'],30)} {short(r['model'],80)}\n"
                            f"Поставщик: {short(r['supplier'],50) if r['supplier_id'] else 'общая связь'} · {short(r['phrase'],100)}"
                            + (f" → {short(r['canonical_value'],60)}" if r['kind']=='attribute' else '')
                            + f"\nОснование: {short(r['evidence'],120)}")
                if not rows:lines.append('Пока нет записей.')
                await message.reply_text('\n\n'.join(lines)[:3800],reply_markup=knowledge_page(kind,offset,len(rows)>5,5))
        except Exception as exc:
            log.warning('Catalog action failed: %s',type(exc).__name__)
            await message.reply_text('Не удалось прочитать справочник. Попробуй позже.',reply_markup=home_keyboard())

    app.add_handler(CommandHandler('catalog',command))
    app.add_handler(CommandHandler('catalog_schema',schema))
    app.add_handler(CommandHandler('catalog_models',models))
    app.add_handler(CommandHandler('catalog_model',model))
    app.add_handler(CommandHandler('catalog_match',match))
    app.add_handler(CommandHandler('catalog_rule',rule))
    app.add_handler(CommandHandler('catalog_revoke',revoke_rule))
    app.add_handler(CommandHandler('catalog_hints',hints_command))
    app.add_handler(CommandHandler('catalog_fact',fact_command))
    app.add_handler(CommandHandler('catalog_fact_revoke',fact_revoke))
    app.add_handler(CallbackQueryHandler(callback,pattern=r'^cat:'))
