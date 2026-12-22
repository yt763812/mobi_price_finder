"""Restricted Telegram interface for manual sync and one-of-two review."""
import asyncio
import logging
import io
from functools import wraps
from .publication_draft import parse_price, final_price, draft_workbook
from telegram import InlineKeyboardButton,InlineKeyboardMarkup,WebAppInfo
from telegram.ext import CommandHandler,CallbackQueryHandler
from . import store, promo, competitor

log = logging.getLogger(__name__)


def can_launch(update):
    return bool(update.effective_user and update.effective_user.id in store.launch_ids())


def can_approve(update):
    return bool(update.effective_user and update.effective_user.id in store.approval_ids())


def panel_keyboard(counts=None):
    counts=counts or {}
    def label(text,key):
        return text+(' · '+str(counts[key]) if key in counts else '')
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('🔄 Запустить сверку',callback_data='onl:run')],
        [InlineKeyboardButton('📊 Статус',callback_data='onl:status'),
         InlineKeyboardButton('📦 Все',callback_data='onl:list:0')],
        [InlineKeyboardButton(label('🍏 Apple — готовые предложения','ready'),callback_data='onl:list:0:ready')],
        [InlineKeyboardButton('📥 Скачать согласованный черновик Apple',callback_data='onl:export')],
        [InlineKeyboardButton('🚀 Массовая публикация iPhone (Web App)',callback_data='onl:publishweb')],
        [InlineKeyboardButton('🤖 Автопилот iPhone',callback_data='onl:auto')],
        [InlineKeyboardButton('Публикация iPhone в чате',callback_data='onl:publishlist')],
        [InlineKeyboardButton('🎟 Настройки промокодов',callback_data='onl:promo')],
        [InlineKeyboardButton('📋 Журнал отправок',callback_data='onl:publishlog')],
        [InlineKeyboardButton(label('📋 Все рассчитанные предложения','ready_all'),callback_data='onl:list:0:ready_all')],
        [InlineKeyboardButton(label('💰 Есть ID, нет цены','procurement'),callback_data='onl:list:0:procurement')],
        [InlineKeyboardButton('📥 Скачать отчёт: ID есть, цены нет (Excel)',callback_data='onl:procexport')],
        [InlineKeyboardButton(label('⚡ Быстрые поставщики — проверка','fast_review'),callback_data='onl:list:0:fast_review')],
        [InlineKeyboardButton(label('🧠 Обучение: цвета','learning'),callback_data='onl:list:0:learning')],
        [InlineKeyboardButton(label('🔍 Нет точной карточки','missing'),callback_data='onl:list:0:missing')],
        [InlineKeyboardButton(label('🌐 Найдено в публичном каталоге','public_found'),callback_data='onl:list:0:public_found')],
        [InlineKeyboardButton(label('📱 Устаревшие без карточки','old_devices'),callback_data='onl:list:0:old_devices')],
        [InlineKeyboardButton(label('⚠️ Неоднозначные','ambiguous'),callback_data='onl:list:0:ambiguous')],
        [InlineKeyboardButton(label('🗂 Прочие ошибки ID','other'),callback_data='onl:list:0:other')],
        [InlineKeyboardButton('📈 Причины отказа закупки',callback_data='onl:procstats')]
    ])


async def show_panel(message):
    # Navigation remains available even if live queue counters cannot be read.
    try:
        counts=await asyncio.to_thread(store.queue_counts)
    except Exception:
        log.exception('Could not read Onliner menu counters')
        counts=None
    await message.reply_text('🛍 Onlíner — управление ассортиментом',reply_markup=panel_keyboard(counts))


def return_to_panel(handler):
    """Append exactly one fresh main menu after each authorized Onliner action."""
    @wraps(handler)
    async def wrapped(update,context):
        try:
            return await handler(update,context)
        finally:
            if can_launch(update) and update.effective_message:
                try:
                    await show_panel(update.effective_message)
                except Exception:
                    # Navigation failure must not mask the original action result.
                    log.exception('Could not return to Onliner menu')
    return wrapped


async def command(update,context):
    if not can_launch(update):
        await update.effective_message.reply_text('🔒 Раздел доступен только администраторам Onlíner.')
        return
    await show_panel(update.effective_message)


def catalog_label(item):
    result=item.get('catalog_lookup') or {}
    if result.get('status')=='exact':
        return f"productId: {result['product_id']}\nКарточка Onlíner: {result['title']}"
    text='productId: '+{'ambiguous':'неоднозначное совпадение','not_found':'точная карточка не найдена в B2B','api_error':'ошибка справочного API','section_unknown':'раздел не определён','brand_unknown':'производитель не определён'}.get(result.get('status'),'поиск ещё не выполнен')
    public=result.get('public_lookup') or {}
    status=public.get('status')
    if status=='public_exact':
        text+=f"\n🌐 Публичный каталог: productId {public['product_id']} — {public['title']}\n⚠️ Размещение по B2B не подтверждено."
    elif status:
        text+='\n🌐 Публичный каталог: '+{'public_ambiguous':'несколько совпадений','public_no_exact':'точное совпадение не найдено','api_error':'ошибка API','not_checked':'не проверено (лимит или остановка запросов)','brand_unverified':'бренд не подтверждён'}.get(status,status)
        for option in public.get('options',[])[:2]:
            text+=f"\n• {option['product_id']}: {option['title']}"+(' — '+', '.join(option.get('reasons',[])) if option.get('reasons') else '')
    return text


def pricing_label(item, detailed=False):
    p=item.get('pricing') or {}
    if p.get('status')!='ok':
        reason='Рекомендуемая цена: '+{'unresolved_id':'сначала уточнить productId','no_offer':'нет подтверждённой закупки до 2 рабочих дней','no_rate':'курс БСБ недоступен','no_tariff':'тариф категории не задан'}.get(p.get('status'),'повтори сверку')
        d=p.get('diagnostics') or {}
        if p.get('status')=='no_offer' and d:
            reason+=f"\nПроверено строк: {d.get('matched_rows',0)}; модификация не подтверждена: {d.get('variant',0)}; доставка: {d.get('delivery',0)}; НДС/цена: {d.get('tax_or_price',0)}"
        if p.get('failure_stage')=='no_model':
            reason+='\nВ поисковом индексе нет предложений модели (не доказательство отсутствия товара).'
        if detailed:
            fast_reasons=p.get('fast_rejection_reasons') or {}
            if fast_reasons:
                reason+='\nОтказы поставщиков с доставкой до 2 дней:'
                for k,n in fast_reasons.items():reason+=f'\n• {k}: {n}'
                for ex in p.get('fast_rejection_examples',[])[:3]:
                    reason+=f"\n{ex['supplier']}: {ex['name']} — {ex['reason']}"
            examples=p.get('confirmed_examples') or []
            if examples:
                reason+='\nПоставщики точной модификации (примеры):'
                for ex in examples[:5]:
                    days=ex['days'] if ex['days'] is not None else 'не указан'
                    reason+=f"\n• {ex['supplier']}: {ex['price']} {ex['currency']}; срок: {days} раб. дн."
            for k,n in (p.get('rejection_reasons') or {}).items():
                reason+=f'\n• {k}: {n}'
            for example in p.get('rejection_examples') or []:
                reason+=f"\n{example['supplier']}: {example['name']} — {example['reason']}"
        return reason
    tax='с НДС' if p['tax']=='with_vat' else 'без НДС'
    lines=[f"🏪 Поставщик: {p['supplier_name']}",f"🚚 Доставка: {p['delivery_workdays']} раб. дн.",
           f"💰 Закупка: {p['raw']} {p['currency']} ({tax})",
           f"Себестоимость с НДС: {p['cost_byn']} BYN",
           f"💵 Рекомендуемая цена: {p['recommended_byn']} BYN"]
    if p.get('manufacturer_proof'):
        lines.append('🏭 Закупка подтверждена техническими фактами: '+', '.join('#'+str(f['id'])+' '+str(f['field']) for f in p['manufacturer_proof']))
    lines.extend(competitor.labels(item))
    if item.get('manager_price_byn') is not None:
        lines.append(f"Цена менеджера: {item['manager_price_byn']} BYN")
        if final_price(item)<parse_price(p['recommended_byn']):lines.append('⚠️ Ниже рекомендуемой цены')
    if detailed:
        lines.extend([f"Позиция поставщика: {p['original_name']}",
            f"Курс БСБ: {p['rate']} BYN/USD",
            f"Наценка {p['markup_percent']}%: {p['markup_byn']} BYN",
            f"Комиссия {p['commission_percent']}%: {p['commission_byn']} BYN",
            f"Эквайринг 4%: {p['acquiring_byn']} BYN"])
    return '\n'.join(lines)


def supplier_label(item):
    p=item.get('pricing') or {}
    counts=p.get('supplier_counts')
    if counts is None:
        return f"Предварительно найдено поставщиков: {item.get('supplier_count',0)} (точный подбор не выполнен)"
    prefix=f"Поставщиков модели: {counts['model']}\n" if 'model' in counts else ''
    return (prefix+f"Поставщиков точной модификации: {counts['confirmed']}\n"
            f"С доставкой до 2 раб. дней: {counts['fast']}")


async def show_candidates(message,offset=0,group='all'):
    rows = await asyncio.to_thread(store.list_candidates,offset,5,group)
    if not rows:
        await message.reply_text('Нет кандидатов, ожидающих решения.')
        return
    if group in ('ready','ready_all'):
        try:
            await asyncio.to_thread(competitor.page_prices,rows)
        except Exception:
            log.exception('On-demand competitor lookup failed')
    discounts=await asyncio.to_thread(promo.get_settings)
    for item in rows:
        price = f'{item["price_byn"]} BYN' if item['price_byn'] is not None else 'не указана'
        text = (f'📦 #{item["id"]} · {item["category"]}\n{item["model"]}\n'
                f'Цвет: {item["color"] or "—"}\nЦена MobiStore: {price}\n'
                f'Статус: {item["status"]}\nПричина: {item["reason"][:250]}\n'
                + catalog_label(item))
        text += '\n'+pricing_label(item)
        text += promo.label(item,discounts)
        text += '\n'+supplier_label(item)
        text += f"\nСверка #{item['last_job_id']}"
        if item.get('assortment_priority')=='old_review':
            text += '\n⚠️ Старая модель — ручная проверка'
        keys = [[InlineKeyboardButton('🔎 Подробнее',callback_data=f'onl:item:{item["id"]}')]]
        if (item.get('catalog_lookup') or {}).get('status') in ('ambiguous','not_found'):
            keys.append([InlineKeyboardButton('🧭 Диагностика productId',callback_data=f'onl:diag:{item["id"]}')])
        if (item.get('pricing') or {}).get('color_suggestions'):
            keys.append([InlineKeyboardButton('🧠 Проверить цвета',callback_data=f'onl:learn:{item["id"]}')])
        await message.reply_text(text,reply_markup=InlineKeyboardMarkup(keys))
    if len(rows) == 5:
        await message.reply_text('Следующие позиции:',reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton('➡️ Далее',callback_data=f'onl:list:{offset+5}:{group}')]]))


@return_to_panel
async def callback(update,context):
    query = update.callback_query
    if not can_launch(update):
        await query.answer('Нет доступа',show_alert=True)
        return
    action = (query.data or '').split(':')
    if len(action)<2:
        await query.answer('Некорректная команда')
        return
    if action[1]=='auto':
        if not can_approve(update):
            await query.answer('Только согласующий администратор',show_alert=True)
            return
        from . import autopilot
        actor=update.effective_user.id
        operation=action[2] if len(action)>2 else 'menu'
        try:
            if operation in ('enable','disable'):
                if len(action)!=4 or not action[3].isdigit():
                    raise ValueError('Некорректное подтверждение.')
                config,cancelled=await asyncio.to_thread(autopilot.set_enabled,actor,
                    operation=='enable',int(action[3]))
                await query.answer('Настройки сохранены')
                if operation=='enable':
                    await query.message.reply_text('✅ Автопилот включён. Запусти новую сверку. Старый результат автоматически не отправляется.')
                else:
                    await query.message.reply_text(f'⏸ Автопилот выключен. Отменено ожидающих автоотправок: {cancelled}. Уже отправленный запрос отозвать нельзя.')
            elif operation=='menu':
                config=await asyncio.to_thread(autopilot.get_settings)
                await query.answer()
            else:
                await query.answer('Некорректная команда')
                return
            enabled=config['enabled']
            text=('🤖 Автопилот iPhone: '+('ВКЛЮЧЁН' if enabled else 'ВЫКЛЮЧЕН')+'\n\n'
                  'После каждой новой успешной сверки: новые iPhone и обновление цен существующих. '
                  'Только точные карточки, актуальная закупка с подтверждённым НДС, доставка до 2 дней и цена без убытка.\n'
                  'Изменение действующей обычной или эффективной цены больше 10% — вручную. '
                  'Спорные позиции, старые модели и другие категории не отправляются.\n'
                  'Сверку запускаешь вручную. Запросы отправляются по одному, результат — в журнале.\n'
                  'Включение разрешает реальную автоматическую публикацию без отдельного подтверждения каждого товара.')
            label='⏸ Выключить автопилот' if enabled else '✅ Разрешаю автоматическое добавление и обновление цен'
            op='disable' if enabled else 'enable'
            await query.message.reply_text(text,reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton(label,callback_data=f'onl:auto:{op}:{config["revision"]}')]]))
        except (ValueError,PermissionError) as exc:
            await query.answer(str(exc)[:180],show_alert=True)
    elif action[1]=='run':
        try:
            job_id,created = await asyncio.to_thread(store.enqueue,update.effective_user.id)
        except ValueError as exc:
            await query.answer(str(exc),show_alert=True)
            return
        await query.answer('Задание создано' if created else 'Задание уже выполняется')
        await query.message.reply_text((f'🔄 Сверка #{job_id} поставлена в очередь. Бот продолжает работать.' if created else
                                        f'⏳ Сверка #{job_id} уже запущена или ожидает выполнения.'))
    elif action[1]=='status':
        job=await asyncio.to_thread(store.current_job)
        await query.answer()
        if job:
            text = f'Сверка #{job["id"]}\nСостояние: {job["state"]}\nЭтап: {job["stage"]}'
            if job['state']=='completed':
                summary=job["summary"]
                reference=summary.get('reference_catalog') or {}
                if 'observed' in reference:
                    observed=reference['observed']
                    text += (f"\nСправочник: Onliner — {observed.get('onliner',0)}, "
                             f"MobiStore — {observed.get('mobistore',0)}; "
                             f"разделов/брендов — {reference.get('directories',0)}.")
                elif reference.get('error'):
                    text += f"\nСправочник: ошибка {reference['error']}; основной поиск не затронут."
                scan=summary.get('supplier_scan') or {}
                if scan:
                    text += (f"\nЕдиный проход: {scan['rows']} строк, {scan['seconds']} сек., "
                             f"{scan['offers_per_second']} строк/сек.")
                text += f'\nРезультат: {summary}'
            elif job['state']=='failed':
                text += f'\nОшибка: {str(job["error"])[:400]}'
        else:text='Сверок пока не было.'
        await query.message.reply_text(text[:3900])
    elif action[1]=='list':
        await query.answer()
        offset=int(action[2]) if len(action)>2 and action[2].isdigit() else 0
        group=action[3] if len(action)>3 and action[3] in store.QUEUE_FILTERS else 'all'
        await show_candidates(query.message,min(offset,10000),group)
    elif action[1]=='procstats':
        await query.answer()
        job=await asyncio.to_thread(store.current_job)
        stats=(job.get('summary') or {}).get('procurement_diagnostics') if job and job['state']=='completed' else None
        if not stats:
            await query.message.reply_text('Статистика появится после новой завершённой сверки.')
        else:
            labels={'no_model':'Нет строк модели в поисковом индексе','variant':'Не подтверждена модификация','delivery':'Нет доставки до 2 дней','tax_or_price':'Не прошли НДС/цена'}
            lines=['📈 Причины отсутствия закупочной цены (товары):']
            for key,n in stats.get('stages',{}).items(): lines.append(f'{labels.get(key,key)}: {n}')
            for category,counts in stats.get('by_category',{}).items():
                lines.append(category+': '+', '.join(f'{labels.get(k,k)} — {v}' for k,v in counts.items()))
            lines.append('Причины несовпадения характеристик (строки прайсов, могут повторяться):')
            for key,n in stats.get('reasons',{}).items(): lines.append(f'{key}: {n}')
            await query.message.reply_text('\n'.join(lines)[:3900])
            if 'fast_blocked' in stats:
                fast_lines=[f"Товаров с быстрыми поставщиками, но без точной модификации: {stats['fast_blocked']}"]
                fast_lines.extend(f'{k}: {n}' for k,n in stats.get('fast_reasons',{}).items())
                await query.message.reply_text('\n'.join(fast_lines)[:3900])
            shadow=(job.get('summary') or {}).get('procurement_shadow') or {}
            if shadow.get('error'):
                await query.message.reply_text('Теневая закупка: ошибка '+str(shadow['error'])+'. Основная сверка не затронута.')
            elif shadow:
                names={'strict_verified':'Прошли обычную проверку вне прежнего отбора',
                       'color_rule_verified':'Прошли проверку после подтверждённой цветовой связи',
                       'manufacturer_verified':'Прошли строгую проверку после технического факта',
                       'manufacturer_review':'Технический факт найден, но модификация ещё не подтверждена',
                       'reviewed_quote':'Цена по ранее проверенной паре; нужна повторная проверка',
                       'rule_review':'Найдены по правилу; модификация не подтверждена'}
                cards=shadow.get('cards',{})
                lines=['🔬 Теневая закупка · отдельная диагностика',
                       f"Товаров без закупки: {shadow.get('targets',0)}; время: {shadow.get('seconds',0)} сек."]
                lines.extend(f'{label}: {cards.get(k,0)}' for k,label in names.items())
                live=shadow.get('live') or {}
                lines.append(f"В рабочий расчёт: {live.get('priced',0)}; в группу кандидатов: {live.get('candidate_group',0)}; остаются в группе проверки: {live.get('review_group',0)}. Публикации нет.")
                if shadow.get('independent_conflicts'):lines.append('Независимые противоречия (пары, могут повторяться): '+str(shadow['independent_conflicts']))
                if shadow.get('counts'):
                    lines.append('Диагностика: '+str(shadow['counts']))
                await query.message.reply_text('\n'.join(lines)[:3900])
                examples=shadow.get('examples') or []
                for i in range(0,len(examples),4):
                    lines=[]
                    for e in examples[i:i+4]:
                        lines.append(f"{e['model']} · {e['color']} · ID {e['product_id']}\n"
                                     f"{e['supplier']}: {e['name']}\n"
                                     + (f"Закупка: {e['cost_byn']} BYN; расчёт продажи: {e['recommended_byn']} BYN\n" if e['kind'] in ('strict_verified','manufacturer_verified','color_rule_verified') else 'Закупка не подтверждена.\n')
                                     + f"{names.get(e['kind'],e['kind'])}; старый отказ: {e.get('legacy_reason') or 'не найден в отборе'}"
                                     + ''.join(f"\nФакт #{f['id']}: {f['field']} = {f['value']}" for f in e.get('facts',[])[:3]))
                    await query.message.reply_text('\n\n'.join(lines)[:3900])
                if shadow.get('examples_total',0)>len(examples):
                    await query.message.reply_text(f"Показано {len(examples)} из {shadow['examples_total']} товаров.")
    elif action[1]=='diag' and len(action)==3 and action[2].isdigit():
        item=await asyncio.to_thread(store.get_candidate,int(action[2]))
        await query.answer()
        if not item:
            await query.message.reply_text('Позиция не найдена.')
            return
        result=item.get('catalog_lookup') or {}
        options=result.get('options') or []
        if result.get('status') not in ('ambiguous','not_found'):
            await query.message.reply_text('Диагностика недоступна: в сохранённом результате нет списка карточек-кандидатов. Запусти новую сверку.')
            return
        if not options:
            await query.message.reply_text(f"В текущей выгрузке производителя не найдено совпадение.\nПроизводитель: {result.get('manufacturer_name','—')} (ID {result.get('manufacturer_id','—')})\nКарточек в ответе API: {result.get('directory_count','—')}\nНормализованная модель: {result.get('normalized_model','—')}\nЭто не подтверждает отсутствие товара во всём каталоге Onlíner.")
            return
        lines=[f'🔍 Диагностика productId · #{item["id"]}',item['model'],f'Цвет: {item["color"] or "—"}',f'Найдено карточек: {result.get("match_count",len(options))}','']
        for option in options[:20]:
            lines.append(f'• {option["product_id"]} — {option["title"]}')
            if option.get('reasons'):
                lines.append('  Не совпало: '+', '.join(option['reasons']))
        if len(options)>20:
            lines.append(f'Показаны первые 20 из {len(options)} сохранённых вариантов.')
        lines.append('Это диагностические варианты, не подтверждённые productId. Публикация отключена.')
        await query.message.reply_text('\n'.join(lines)[:3900])
    elif action[1]=='learn' and len(action)==3 and action[2].isdigit():
        await query.answer()
        if not can_approve(update):
            await query.message.reply_text('Обучение доступно согласующим администраторам.')
            return
        item=await asyncio.to_thread(store.get_candidate,int(action[2]))
        if not item:
            await query.message.reply_text('Позиция уже недоступна.')
            return
        options=(item.get('pricing') or {}).get('color_suggestions') or []
        if not options:
            await query.message.reply_text('Нет предложений для обучения.')
        for i,ex in enumerate(options):
            await query.message.reply_text(
                (f"🧠 Словарь цветов поставщика для этой модели (если модель однозначна)\n"
                 if ex.get('supplier_id') else f"🧠 Только для данной карточки productId {(item.get('catalog_lookup') or {}).get('product_id')}\n") +
                f"{item['model']}\nMobiStore: {item['color']}\nПоставщик: {ex['color']}\n"
                f"{ex['supplier']}: {ex['name']}\n{ex['price']} {ex['currency']}; {ex['days']} раб. дн.\n"
                "Это одна заводская расцветка? Подтверждение не публикует товар.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('✅ Одна расцветка',callback_data=f'onl:color:{item["id"]}:{i}:yes'),
                    InlineKeyboardButton('❌ Разные',callback_data=f'onl:color:{item["id"]}:{i}:no')]]))
    elif action[1]=='color' and len(action)==5 and action[2].isdigit() and action[3].isdigit() and action[4] in ('yes','no'):
        if not can_approve(update):
            await query.answer('Нет доступа',show_alert=True)
            return
        result=await asyncio.to_thread(store.decide_color,int(action[2]),int(action[3]),update.effective_user.id,action[4]=='yes')
        await query.answer('Правило сохранено' if result=='ok' else 'Конфликт цветов: правило не сохранено' if result=='conflict' else 'Позиция недоступна',show_alert=result!='ok')
        if result=='ok':
            try:await query.edit_message_reply_markup(reply_markup=None)
            except Exception:pass
            await query.message.reply_text('Решение сохранено в PostgreSQL. Будет учтено при следующей сверке. Публикации нет.')
    elif action[1]=='promo':
        if not can_approve(update):
            await query.answer('Нет доступа',show_alert=True)
            return
        await query.answer()
        settings=await asyncio.to_thread(promo.get_settings)
        await query.message.reply_text(promo.settings_text(settings),reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('Изменить проценты',callback_data='onl:promoedit')]]))
    elif action[1]=='promoedit':
        if not can_approve(update):
            await query.answer('Нет доступа',show_alert=True)
            return
        await query.answer()
        await query.message.reply_text('Отправь четыре процента одной командой, например /onlpromo 5 4 3 2. Порядок: до 200; >200–400; >400–<800; от 800 USD. Ноль — без скидки. Пример не является рекомендацией.')
    elif action[1]=='publishweb':
        if not can_approve(update):
            await query.answer('Нет доступа',show_alert=True)
            return
        from price_history_webapp import public_url
        url=public_url()
        if not update.effective_chat or update.effective_chat.type!='private' or not url:
            await query.answer('Открой личный чат с ботом. Нужен настроенный HTTPS Web App.',show_alert=True)
            return
        await query.answer()
        await query.message.reply_text('Массовая публикация согласованных iPhone. Сначала проверка, затем явное подтверждение партии.',
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('Открыть массовую публикацию',web_app=WebAppInfo(url=url+'/publication'))]]))
    elif action[1] in ('publishlist','publishlog','publishpreview','publishconfirm','publishbatch','publishbatchconfirm','publishcancel'):
        if not can_approve(update):
            await query.answer('Нет доступа',show_alert=True)
            return
        from . import publication as pub
        await query.answer()
        if action[1]=='publishlist':
            snapshot=await asyncio.to_thread(pub.publication_snapshot)
            items=snapshot['eligible']
            discounts=await asyncio.to_thread(promo.get_settings)
            await query.message.reply_text(pub.snapshot_text(snapshot))
            if snapshot['excluded']:
                lines=[f"#{x['id']} · {x['model']} ({x['color']}) · productId {(x.get('catalog_lookup') or {}).get('product_id','—')}: {reason}" for x,reason in snapshot['excluded']]
                for i in range(0,len(lines),10):
                    await query.message.reply_text('\n'.join(lines[i:i+10])[:3900])
            if not items:
                await query.message.reply_text('Нет iPhone, доступных для отправки. Проверь счётчики выше и журнал отправок.',
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('📋 Журнал отправок',callback_data='onl:publishlog')],[InlineKeyboardButton('🍏 Готовые предложения',callback_data='onl:list:0:ready')]]))
            if items:
                await query.message.reply_text(f'Готово к отправке: {len(items)} iPhone. Ниже первые 25; общий список доступен через пакетную проверку.',
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('Проверить все согласованные iPhone',callback_data='onl:publishbatch')]]))
            for item in items[:25]:
                await query.message.reply_text(f"{item['model']} ({item['color']})\nproductId: {item['catalog_lookup']['product_id']}\nЦена: {final_price(item)} BYN{promo.label(item,discounts)}",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('Проверить отправку',callback_data=f'onl:publishpreview:{item["id"]}')]]))
        elif action[1]=='publishbatch':
            items=await asyncio.to_thread(pub.eligible_items)
            discounts=await asyncio.to_thread(promo.get_settings)
            if not items:
                await query.message.reply_text('Нет согласованных iPhone для отправки.')
                return
            try:
                plans=await asyncio.to_thread(pub.preview_plans,items,discounts)
                lines=[f"{x['catalog_lookup']['product_id']} · {x['catalog_lookup']['title']}\n{pub.plan_line(pub.build_payload(x,discounts),plans[str(x['id'])])}" for x in items]
                items=[x for x in items if plans[str(x['id'])]['mode']!='same']
                digest=pub.batch_digest(items,discounts,plans)
                if len({pub.build_payload(x,discounts)['productId'] for x in items})!=len(items):
                    raise ValueError('Повтор productId; требуется ручная проверка.')
            except (ValueError,KeyError,TypeError) as exc:
                await query.message.reply_text(str(exc))
                return
            for i in range(0,len(lines),10):
                await query.message.reply_text('\n'.join(lines[i:i+10]))
            if not items:
                await query.message.reply_text('Все действующие цены совпадают. Отправка не нужна.')
                return
            await query.message.reply_text(
                f"Всего к отправке: {len(items)}. Подтверди добавление новых и замену показанных действующих цен.\n"
                f"Для новых: изготовитель {pub.PROFILE['producer']}\nИмпортёр {pub.PROFILE['importer']}\nСЦ {pub.PROFILE['serviceCenters']}\n"
                "Гарантия 12 мес.; Минск 1 день, РБ 3 дня; Халва 3 мес. Для существующих остальные поля сохраняются.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('Подтверждаю добавление и замену цен',callback_data=f'onl:publishbatchconfirm:{digest}')]]))
        elif action[1]=='publishbatchconfirm' and len(action)==3:
            try:
                items=await asyncio.to_thread(pub.eligible_items)
                discounts=await asyncio.to_thread(promo.get_settings)
                plans=await asyncio.to_thread(pub.preview_plans,items,discounts)
                items=[x for x in items if plans[str(x['id'])]['mode']!='same']
                if not items or pub.batch_digest(items,discounts,plans)!=action[2]:
                    raise ValueError('Список или действующие цены изменились. Открой проверку снова.')
                ids=await asyncio.to_thread(pub.enqueue_many,[x['id'] for x in items],update.effective_user.id,action[2],plans)
                await query.message.reply_text(f'В очередь записано {len(ids)} iPhone. Результат в журнале.')
            except (ValueError,KeyError,TypeError) as exc:
                await query.message.reply_text(str(exc))
        elif action[1]=='publishcancel':
            n=await asyncio.to_thread(pub.cancel_queued,update.effective_user.id)
            await query.message.reply_text(f'Отменено ожидающих отправок: {n}. Уже отправленные позиции не затронуты.')
        elif action[1]=='publishlog':
            rows=await asyncio.to_thread(pub.recent)
            totals=await asyncio.to_thread(pub.state_counts)
            if totals.get('queued'):
                await query.message.reply_text('Ожидающие заявки можно отменить до отправки.',reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('Отменить все ожидающие отправки',callback_data='onl:publishcancel')]]))
            await query.message.reply_text('Журнал: '+', '.join(f'{k}: {v}' for k,v in totals.items()) if totals else 'Отправок нет.')
            for i in range(0,len(rows),5):
                await query.message.reply_text('\n'.join(f"#{r['id']} · {r['created_at'].strftime('%d.%m %H:%M')} · сверка {r['job_id']} · productId {r['product_id']}: {r['state']}; {r.get('detail') or ''}; импорт {r.get('import_id') or '—'}" for r in rows[i:i+5]))
        elif len(action) in (3,4) and action[2].isdigit():
            cid=int(action[2])
            if action[1]=='publishpreview' and len(action)==3:
                item=await asyncio.to_thread(store.get_candidate,cid)
                try:
                    discounts=await asyncio.to_thread(promo.get_settings)
                    payload=pub.build_payload(item,discounts)
                    plans=await asyncio.to_thread(pub.preview_plans,[item],discounts)
                    plan=plans[str(item['id'])]
                    digest=pub.batch_digest([item],discounts,plans)
                    if plan['mode']=='same':
                        await query.message.reply_text('Товар уже есть, цены совпадают. Обновление не требуется.')
                        return
                except (ValueError,KeyError,TypeError) as exc:
                    await query.message.reply_text(f'Отправка недоступна: {exc}')
                    return
                await query.message.reply_text(
                    f"Проверка предложения\n{pub.plan_line(payload,plan)}\n{payload['model']}\nproductId {payload['productId']}\nЦена {payload['price']} BYN\nЦена по промокоду: {payload['pricePromo']} BYN (0 = без скидки)\nГарантия 12 мес.; доставка Минск 1 день, РБ 3 дня; Халва 3 мес.\n"
                    f"Изготовитель: {payload['producer']}\nИмпортёр: {payload['importer']}\nСЦ: {payload['serviceCenters']}\n"
                    "Для нового товара подтверди реквизиты. Для существующего изменяются только цены. Worker повторно проверит закупку и состояние прайса перед PATCH.",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('Обновить цену и промоцену' if plan['mode']=='update' else 'Подтверждаю добавление',callback_data=f'onl:publishconfirm:{cid}:{digest}')]]))
            elif action[1]=='publishconfirm' and len(action)==4:
                try:
                    item=await asyncio.to_thread(store.get_candidate,cid)
                    discounts=await asyncio.to_thread(promo.get_settings)
                    plans=await asyncio.to_thread(pub.preview_plans,[item],discounts)
                    request_id=await asyncio.to_thread(pub.enqueue,cid,update.effective_user.id,action[3],plans)
                    await query.message.reply_text(f'Заявка #{request_id} записана. Это ещё не публикация. Результат в журнале отправок.')
                except ValueError as exc:
                    await query.message.reply_text(str(exc))
    elif action[1]=='procexport':
        await query.answer()
        from .procurement_report import workbook
        try:
            job_id,items=await asyncio.to_thread(store.procurement_export)
            if not items:
                await query.message.reply_text('В текущей сверке нет товаров с подтверждённым ID без цены.')
                return
            data=await asyncio.to_thread(workbook,job_id,items)
        except ValueError as exc:
            await query.message.reply_text(str(exc))
            return
        await query.message.reply_document(document=io.BytesIO(data),filename=f"onliner_no_price_{job_id}.xlsx",
            caption=f'Сверка #{job_id}: {len(items)} товаров без цены. Диагностика, не прайс для публикации. Примеры поставщиков ограничены сохранёнными данными.')
    elif action[1]=='export':
        if not can_approve(update):
            await query.answer('Нет доступа',show_alert=True)
            return
        await query.answer()
        items=await asyncio.to_thread(store.approved_apple)
        if not items:
            await query.message.reply_text('Нет согласованных позиций Apple в завершённой сверке.')
            return
        try:
            data=await asyncio.to_thread(draft_workbook,items)
        except ValueError as exc:
            await query.message.reply_text(str(exc))
            return
        await query.message.reply_document(document=io.BytesIO(data),filename=f"apple_review_{items[0]['last_job_id']}.xlsx",
            caption='Согласованный черновик для проверки. Не шаблон импорта Onlíner. Ничего не опубликовано.')
    elif action[1]=='price' and len(action)==4 and action[2].isdigit() and action[3] in ('edit','reset'):
        if not can_approve(update):
            await query.answer('Нет доступа',show_alert=True)
            return
        await query.answer()
        cid=int(action[2])
        if action[3]=='reset':
            result=await asyncio.to_thread(store.set_manager_price,cid,update.effective_user.id,None)
            await query.message.reply_text('Возвращена рекомендуемая цена.' if result=='ok' else 'Позиция недоступна.')
        else:
            await query.message.reply_text(f'Чтобы сохранить цену в BYN, отправь команду:\n/onlprice {cid} 2499.00\nПосле сохранения открой карточку заново и согласуй.')
    elif action[1]=='item' and len(action)>=3 and action[2].isdigit():
        item=await asyncio.to_thread(store.get_candidate,int(action[2]))
        await query.answer()
        if not item:
            await query.message.reply_text('Позиция не найдена.')
            return
        decision_info=(f'Решение: {item["status"]}, администратор {item["decision_by"]}'
                       if item['decision_by'] else 'Решение ещё не принято.')
        keys=[]
        if item['status'] in ('pending','needs_review') and can_approve(update) and (item.get('catalog_lookup') or {}).get('status')=='exact' and (item.get('pricing') or {}).get('status')=='ok' and str((item.get('catalog_lookup') or {}).get('manufacturer_name','')).lower()=='apple':
            keys=[[InlineKeyboardButton('✅ Одобрить',callback_data=f'onl:decide:{item["id"]}:approved'),
                   InlineKeyboardButton('❌ Отклонить',callback_data=f'onl:decide:{item["id"]}:rejected')]]
            keys.insert(0,[InlineKeyboardButton('✏️ Своя цена',callback_data=f'onl:price:{item["id"]}:edit'),
                           InlineKeyboardButton('↩️ Цена бота',callback_data=f'onl:price:{item["id"]}:reset')])
        discounts=await asyncio.to_thread(promo.get_settings)
        await query.message.reply_text(
            f'#{item["id"]} {item["model"]} ({item["color"]})\n'
            f'Причина: {item["reason"]}\n{catalog_label(item)}\n{pricing_label(item,True)}{promo.label(item,discounts)}\n{supplier_label(item)}\n{decision_info}\nПубликации не будет.',
            reply_markup=InlineKeyboardMarkup(keys) if keys else None)
    elif action[1]=='decide' and len(action)==4 and action[2].isdigit():
        if not can_approve(update):
            await query.answer('Только два согласующих администратора могут принять решение',show_alert=True)
            return
        candidate_id=int(action[2]); target=action[3]
        if target not in ('approved','rejected'):
            await query.answer('Некорректное решение',show_alert=True)
            return
        result=await asyncio.to_thread(store.decide,candidate_id,update.effective_user.id,target)
        await query.answer('Решение сохранено' if result=='ok' else 'Закупка изменилась или факт отозван. Нужна новая сверка.' if result=='purchase_changed' else 'Решение уже принято или позиция не найдена',show_alert=result!='ok')
        if result!='ok':return
        item=await asyncio.to_thread(store.get_candidate,candidate_id)
        if item:
            try:await query.edit_message_reply_markup(reply_markup=None)
            except Exception:pass
            await query.message.reply_text(f'#{candidate_id}: {item["status"]}. Решение администратора {item["decision_by"]}. Никакой публикации не выполнялось.')


@return_to_panel
async def price_command(update,context):
    if not can_launch(update) or not can_approve(update):
        await update.effective_message.reply_text('Нет доступа.')
        return
    if len(context.args)!=2 or not context.args[0].isdigit():
        await update.effective_message.reply_text('Формат: /onlprice ID цена_в_BYN')
        return
    try:
        price=parse_price(context.args[1])
        result=await asyncio.to_thread(store.set_manager_price,int(context.args[0]),update.effective_user.id,price)
    except ValueError as exc:
        await update.effective_message.reply_text(str(exc))
        return
    if result=='ok':
        await update.effective_message.reply_text(f'Цена менеджера сохранена: {price} BYN. Проверь карточку перед согласованием.',
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🔎 Проверить карточку',callback_data=f'onl:item:{context.args[0]}')]]))
    else:
        await update.effective_message.reply_text('Позиция недоступна или не готова к согласованию Apple.')


@return_to_panel
async def promo_command(update,context):
    if not can_launch(update) or not can_approve(update):
        await update.effective_message.reply_text('Нет доступа.')
        return
    try:
        if not context.args:
            settings=await asyncio.to_thread(promo.get_settings)
        else:
            settings=await asyncio.to_thread(promo.save_settings,context.args,update.effective_user.id)
        await update.effective_message.reply_text(promo.settings_text(settings))
    except ValueError as exc:
        await update.effective_message.reply_text(str(exc))


def register(app):
    app.add_handler(CommandHandler('onliner',command))
    app.add_handler(CommandHandler('onlprice',price_command))
    app.add_handler(CommandHandler('onlpromo',promo_command))
    app.add_handler(CallbackQueryHandler(callback,pattern=r'^onl:'))
