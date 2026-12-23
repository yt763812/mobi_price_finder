"""Telegram transport for supplier CSVs; large local files are never copied into RAM."""
import asyncio
import logging
import os
import tempfile
from pathlib import Path

from large_csv_importer import MAX_CSV_BYTES, import_large_csv

log = logging.getLogger(__name__)
CLOUD_MAX_BYTES = 20 * 1024 * 1024
GET_FILE_TIMEOUT = 900


def configure_bot_api(builder):
    """Use the existing same-container Bot API when configured; preserve cloud mode otherwise."""
    url = os.getenv('TELEGRAM_LOCAL_API_URL', '').strip().rstrip('/')
    if not url:
        log.info('Telegram Bot API: cloud (CSV download limit 20 MB)')
        return builder
    log.info('Telegram Bot API: local (large CSV enabled)')
    return builder.base_url(url + '/bot').base_file_url(url + '/file/bot').local_mode(True)


def local_csv_path(file_path, expected_size=None):
    if not file_path:
        raise ValueError('Локальный Telegram API не вернул путь к файлу.')
    path = Path(file_path)
    root = Path(os.getenv('TELEGRAM_API_FILES_ROOT', '/data/bot-api')).resolve()
    if not path.is_absolute():
        raise ValueError('Telegram API не вернул абсолютный путь. Проверь режим --local.')
    path = path.resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError('Файл недоступен на общем диске Bot API. Проверь TELEGRAM_API_FILES_ROOT.')
    size = path.stat().st_size
    if not size or size > MAX_CSV_BYTES:
        raise ValueError('CSV пустой или превышен MAX_CSV_BYTES.')
    if expected_size is not None and size != expected_size:
        raise ValueError('CSV скачан не полностью. Отправь файл повторно.')
    return path


async def download_and_import(document, supplier_id, tax_status, local_mode, progress=None):
    """Import a local API file directly; only small cloud files use a temp copy."""
    size = document.file_size
    if size is not None and size > MAX_CSV_BYTES:
        raise ValueError('Превышен MAX_CSV_BYTES.')
    if not local_mode and size is not None and size > CLOUD_MAX_BYTES:
        raise ValueError('Для CSV больше 20 МБ нужен локальный Telegram Bot API.')
    if progress:
        progress({'stage': 'download'})
    async def run_import(path):
        kwargs = {'progress': progress} if progress else {}
        return await asyncio.to_thread(import_large_csv, path, supplier_id, tax_status, **kwargs)
    tg_file = await document.get_file(read_timeout=GET_FILE_TIMEOUT, connect_timeout=15)
    if local_mode:
        path = local_csv_path(tg_file.file_path, size)
        # The local Bot API owns its cache; do not unlink its files.
        return await run_import(path)
    with tempfile.TemporaryDirectory(prefix='mobi-csv-') as tmp:
        path = Path(tmp) / 'price.csv'
        await tg_file.download_to_drive(custom_path=path, read_timeout=GET_FILE_TIMEOUT)
        if not path.is_file() or (size is not None and path.stat().st_size != size):
            raise ValueError('CSV скачан не полностью. Отправь файл повторно.')
        return await run_import(path)


async def start_csv_import(update, context, supplier):
    """Called only after the bot's authorization and supplier selection checks."""
    message = update.effective_message
    document = message.document
    if message.media_group_id:
        await message.reply_text('CSV нужно отправлять отдельным файлом, не в альбоме.')
        return
    if context.user_data.get('excel_album') or context.user_data.get('excel_pending'):
        await message.reply_text('Сначала сохрани или отмени текущий Excel-прайс.')
        return
    if supplier['currency'] != 'BYN' or supplier['tax_status'] not in ('with_vat', 'without_vat'):
        await message.reply_text('Для CSV выбери поставщика с валютой BYN и указанным НДС в /settings.')
        return
    size = document.file_size
    local_mode = context.bot.local_mode
    if size is not None and size > MAX_CSV_BYTES:
        await message.reply_text(f'CSV превышает установленный лимит {MAX_CSV_BYTES // (1024*1024)} МБ.')
        return
    if not local_mode and size is not None and size > CLOUD_MAX_BYTES:
        await message.reply_text('CSV больше 20 МБ: бот запущен через облачный API. На Railway нужен Dockerfile.local-api и TELEGRAM_LOCAL_API_URL.')
        return
    state = context.application.bot_data.setdefault('csv_import_state', {'running': False})
    if state['running']:
        await message.reply_text('Другой CSV уже загружается. Дождись его завершения.')
        return
    state['running'] = True
    sid, tax = supplier['id'], supplier['tax_status']

    progress_state = {'stage': 'download'}
    progress_message = None
    stages = {'download': 'Получение файла из Telegram', 'prepare': 'Проверка поставщика и запаса диска',
              'reading': 'Чтение и разбор строк CSV', 'write': 'Запись уникальных позиций в PostgreSQL',
              'remove_stale': 'Удаление отсутствующих позиций', 'commit': 'Сохранение прайса',
              'analyze': 'Обновление статистики базы', 'done': 'Импорт завершён'}
    async def perform():
        loop = asyncio.get_running_loop()
        def report(data):
            loop.call_soon_threadsafe(progress_state.update, data)
        async def watch_progress():
            previous = None
            while True:
                await asyncio.sleep(5)
                data = progress_state.copy()
                if data == previous:
                    continue
                previous = data
                text = f"⏳ CSV · {supplier['name']}\n{stages.get(data['stage'], data['stage'])}"
                if 'total' in data:
                    text += f"\nПрочитано: {data['total']} · корректных: {data['valid']} · пропущено: {data['skipped']}"
                if 'saved' in data:
                    text += f"\nУникальных позиций: {data['saved']}"
                try:
                    if progress_message is not None:
                        await progress_message.edit_text(text)
                except Exception:
                    log.debug('Could not update CSV progress message', exc_info=True)
        watcher = asyncio.create_task(watch_progress())
        try:
            result = await download_and_import(document, sid, tax, local_mode, progress=report)
        except ValueError as exc:
            log.warning('CSV import rejected for supplier %s: %s', sid, exc)
            await message.reply_text(f'❌ CSV не импортирован. Старый прайс сохранён. {exc}')
        except Exception as exc:
            log.exception('CSV import failed for supplier %s (%s)', sid, type(exc).__name__)
            if getattr(exc, 'sqlstate', None) == '53100':
                await message.reply_text('❌ PostgreSQL: закончилось место на диске. Старый прайс сохранён. '
                                         'Проверь объём диска PostgreSQL в Railway, затем повтори импорт.')
            else:
                await message.reply_text('❌ Ошибка загрузки или импорта CSV. Старый прайс сохранён. Подробности в Railway Deploy Logs.')
        else:
            log.info('CSV import complete: supplier=%s total=%s saved=%s skipped=%s duplicates=%s',
                     sid, result['total'], result['saved'], result['skipped'], result['duplicates'])
            await message.reply_text(
                f"✅ CSV сохранён. Поставщик: {supplier['name']}\n"
                f"Строк: {result['total']}\nСохранено: {result['saved']}\n"
                f"Пропущено: {result['skipped']}\nДубликатов: {result['duplicates']}")
        finally:
            watcher.cancel()
            try:
                await watcher
            except asyncio.CancelledError:
                pass
            state['running'] = False

    try:
        progress_message = await message.reply_text(
            f"⏳ Загружаю CSV для поставщика {supplier['name']}. "
            "Прайс будет заменён только после успешного импорта.")
        context.application.create_task(perform(), update=update, name='large_csv_import')
    except BaseException:
        state['running'] = False
        raise
