"""Native Telegram command menu; authorization remains with actual handlers."""
import logging
import time

from telegram import BotCommand, BotCommandScopeChat, BotCommandScopeChatMember, MenuButtonCommands
from telegram.error import TelegramError

log = logging.getLogger(__name__)

COMMANDS = (
    ('menu', '🏠 Главное меню'),
    ('find', '🔍 Поиск товара'),
    ('suppliers', '📦 Поставщики'),
    ('prices', '📋 Просмотр прайса'),
    ('mode', '📥 Режим поиска и загрузки прайса'),
    ('onliner', '🛍 Управление Onlíner'),
    ('rate', '💱 Курс USD/BYN'),
    ('catalog', '📚 База знаний'),
    ('a1update', '🔄 Обновить прайс A1'),
    ('mtsupdate', '🔄 Обновить прайс МТС'),
    ('settings', '⚙️ Настройки поставщика'),
)


def commands():
    return [BotCommand(name, title) for name, title in COMMANDS]


async def ensure_menu(application, chat_id, user_id, *, private):
    """Set identical commands for a permitted user; cache only verified successes."""
    key = (chat_id, user_id)
    ready = application.bot_data.setdefault('native_menu_ready', set())
    attempts = application.bot_data.setdefault('native_menu_retry_at', {})
    if key in ready or attempts.get(key, 0) > time.monotonic():
        return
    attempts[key] = time.monotonic() + 300
    try:
        scope = BotCommandScopeChat(chat_id) if private else BotCommandScopeChatMember(chat_id, user_id)
        await application.bot.set_my_commands(commands(), scope=scope)
        if private:
            await application.bot.set_chat_menu_button(chat_id=chat_id, menu_button=MenuButtonCommands())
        ready.add(key)
        attempts.pop(key, None)
    except TelegramError:
        # A manager may not have opened the bot yet. Retry on future updates;
        # a menu registration failure must not stop the bot or its scheduler.
        log.warning('Could not register scoped command menu for chat %s', chat_id)


async def register_menus(application, permitted_ids):
    """Keep the default entry point minimal, with a full chat-scoped menu for staff."""
    try:
        await application.bot.set_my_commands([BotCommand('myid', '🆔 Узнать свой Telegram ID')])
        await application.bot.set_chat_menu_button(menu_button=MenuButtonCommands())
    except TelegramError:
        log.warning('Could not register default command menu')
    for user_id in sorted(set(permitted_ids)):
        await ensure_menu(application, user_id, user_id, private=True)
    log.info('Native Telegram command menu: %d permitted private chats configured',
             len(application.bot_data.get('native_menu_ready', ())))
