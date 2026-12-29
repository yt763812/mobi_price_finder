import unittest
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace
try:
    from onliner import telegram_ui as ui
except ModuleNotFoundError as exc:
    if exc.name not in ('telegram','psycopg'):raise
    raise unittest.SkipTest('Telegram and PostgreSQL dependencies required')


def update_for(action):
    message=SimpleNamespace(reply_text=AsyncMock())
    query=SimpleNamespace(data=action, message=message, answer=AsyncMock())
    return SimpleNamespace(callback_query=query,effective_message=message,effective_user=SimpleNamespace(id=1))


class MenuTests(unittest.IsolatedAsyncioTestCase):
    async def test_status_does_not_reopen_menu(self):
        update=update_for('onl:status')
        with patch.object(ui,'can_launch',return_value=True), patch.object(ui.store,'current_job',return_value=None), patch.object(ui,'show_panel',new_callable=AsyncMock) as panel:
            await ui.callback(update,None)
            update.effective_message.reply_text.assert_awaited_once()
            panel.assert_not_awaited()

    async def test_run_failure_does_not_reopen_menu(self):
        update=update_for('onl:run')
        with patch.object(ui,'can_launch',return_value=True), patch.object(ui.store,'enqueue',side_effect=ValueError('test')), patch.object(ui,'show_panel',new_callable=AsyncMock) as panel:
            await ui.callback(update,None)
            update.callback_query.answer.assert_awaited_once()
            panel.assert_not_awaited()

    async def test_unauthorized_no_menu(self):
        update=update_for('onl:menu')
        with patch.object(ui,'can_launch',return_value=False), patch.object(ui,'show_panel',new_callable=AsyncMock) as panel:
            await ui.callback(update,None)
            panel.assert_not_awaited()

    async def test_explicit_menu_button_and_command(self):
        update=update_for('onl:menu')
        with patch.object(ui,'can_launch',return_value=True), patch.object(ui,'show_panel',new_callable=AsyncMock) as panel:
            await ui.callback(update,None)
            panel.assert_awaited_once_with(update.effective_message)
            panel.reset_mock()
            await ui.command(update,None)
            panel.assert_awaited_once_with(update.effective_message)

    async def test_price_command_no_auto_menu(self):
        update=update_for('unused')
        with patch.object(ui,'can_launch',return_value=True), patch.object(ui,'can_approve',return_value=True), patch.object(ui,'show_panel',new_callable=AsyncMock) as panel:
            await ui.price_command(update,SimpleNamespace(args=[]))
            update.effective_message.reply_text.assert_awaited_once()
            panel.assert_not_awaited()
