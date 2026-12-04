import unittest
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace
try:
    from onliner import telegram_ui as ui
except ModuleNotFoundError as exc:
    if exc.name not in ('telegram','psycopg'):raise
    raise unittest.SkipTest('Telegram and PostgreSQL dependencies required')


class MenuTests(unittest.IsolatedAsyncioTestCase):
    async def test_menu_after_action(self):
        handler=AsyncMock()
        update=SimpleNamespace(effective_message=object())
        with patch.object(ui,'can_launch',return_value=True), patch.object(ui,'show_panel',new_callable=AsyncMock) as panel:
            await ui.return_to_panel(handler)(update,None)
            handler.assert_awaited_once_with(update,None)
            panel.assert_awaited_once_with(update.effective_message)

    async def test_unauthorized_no_menu(self):
        update=SimpleNamespace(effective_message=object())
        with patch.object(ui,'can_launch',return_value=False), patch.object(ui,'show_panel',new_callable=AsyncMock) as panel:
            await ui.return_to_panel(AsyncMock())(update,None)
            panel.assert_not_awaited()

    async def test_menu_after_failure(self):
        update=SimpleNamespace(effective_message=object())
        with patch.object(ui,'can_launch',return_value=True), patch.object(ui,'show_panel',new_callable=AsyncMock) as panel:
            with self.assertRaises(ValueError):
                await ui.return_to_panel(AsyncMock(side_effect=ValueError('test')))(update,None)
            panel.assert_awaited_once()
