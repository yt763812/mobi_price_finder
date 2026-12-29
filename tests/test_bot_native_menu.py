import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from telegram.error import BadRequest
import bot_menu
import bot


class NativeMenuTests(unittest.IsolatedAsyncioTestCase):
    def app(self):
        return SimpleNamespace(bot=SimpleNamespace(set_my_commands=AsyncMock(),set_chat_menu_button=AsyncMock()),bot_data={})

    async def test_same_commands_for_permitted_users_and_minimal_default(self):
        app=self.app()
        await bot_menu.register_menus(app,[11,22,22])
        calls=app.bot.set_my_commands.await_args_list
        self.assertEqual(len(calls),3)
        self.assertEqual([x.command for x in calls[0].args[0]],['myid'])
        self.assertEqual([x.kwargs['scope'].chat_id for x in calls[1:]],[11,22])
        self.assertEqual(calls[1].args[0],calls[2].args[0])
        self.assertIn('rate',[x.command for x in calls[1].args[0]])
        await bot_menu.ensure_menu(app,11,11,private=True)
        self.assertEqual(app.bot.set_my_commands.await_count,3)

    async def test_unavailable_private_chat_is_nonfatal(self):
        app=self.app()
        app.bot.set_my_commands.side_effect=BadRequest('chat not found')
        await bot_menu.register_menus(app,[11])
        self.assertEqual(app.bot_data['native_menu_ready'],set())

    async def test_group_scope_is_per_member(self):
        app=self.app()
        await bot_menu.ensure_menu(app,-123,11,private=False)
        scope=app.bot.set_my_commands.await_args.kwargs['scope']
        self.assertEqual((scope.chat_id,scope.user_id),(-123,11))
        app.bot.set_chat_menu_button.assert_not_awaited()

    async def test_main_menu_opens_one_message_and_explicit_subsections(self):
        msg=SimpleNamespace(reply_text=AsyncMock())
        update=SimpleNamespace(effective_message=msg)
        with patch.object(bot,'authorize',new_callable=AsyncMock,return_value=True):
            await bot.menu(update,SimpleNamespace(user_data={}))
        msg.reply_text.assert_awaited_once()
        keys=msg.reply_text.await_args.kwargs['reply_markup'].inline_keyboard
        actions=[button.callback_data for row in keys for button in row]
        self.assertIn('onl:menu',actions)
        self.assertIn('cat:home',actions)

    async def test_price_cleanup_does_not_reopen_onliner(self):
        sent=SimpleNamespace(chat_id=11,message_id=2)
        update=SimpleNamespace(update_id=3,callback_query=SimpleNamespace(message=SimpleNamespace(message_id=4)))
        ctx=SimpleNamespace(user_data={'cleanup_activity':{11:3}},bot=SimpleNamespace(send_message=AsyncMock(),delete_message=AsyncMock()),application=SimpleNamespace(create_task=Mock()))
        bot.schedule_draft_completion(update,ctx,{},sent)
        coro=ctx.application.create_task.call_args.args[0]
        with patch.object(bot.asyncio,'sleep',new_callable=AsyncMock):
            await coro
        ctx.bot.send_message.assert_awaited_once()
        self.assertIn('Режим:',ctx.bot.send_message.await_args.args[1])


if __name__=='__main__':
    unittest.main()
