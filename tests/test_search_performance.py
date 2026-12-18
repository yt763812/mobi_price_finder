import os
import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import bot
import database


class SearchPerformanceTests(unittest.TestCase):
    def test_iphone_discovery_uses_indexable_names_and_supplier_context(self):
        conn=MagicMock()
        cur=conn.__enter__.return_value.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value=[]
        with patch.object(database,'_connect',return_value=conn):
            database.search_offers(iphone_model='iPhone 16 Pro',apple_supplier_ids=[7])
        sql,params=cur.execute.call_args.args
        self.assertIn('o.model ILIKE',sql)
        self.assertIn('o.supplier_id = ANY(%s)',sql)
        self.assertEqual(params,['iPhone 16 Pro','%iphone%','%айфон%','%16%',[7]])
        self.assertIn('validity_hours',sql)

    def test_iphone_query_keeps_strict_variant_checks_and_context(self):
        rows=[dict(original_name='iPhone 16 Pro 256GB Black',supplier_id=1),
              dict(original_name='Айфон 16 Pro 256GB Black',supplier_id=2),
              dict(original_name='16 Pro 256GB Black',supplier_id=7),
              dict(original_name='16 Pro 256GB Black',supplier_id=8),
              dict(original_name='iPhone 16 Pro 512GB Black',supplier_id=1),
              dict(original_name='iPhone 16 Pro Max 256GB Black',supplier_id=1),
              dict(original_name='Чехол iPhone 16 Pro 256GB Black',supplier_id=1)]
        with patch.dict(os.environ,{'APPLE_ONLY_SUPPLIER_IDS':'7'}), \
             patch.object(bot,'search_offers',return_value=rows) as search:
            category,diagonal,matches=bot._find_search_matches('16 Pro 256GB Black')
        search.assert_called_once_with(iphone_model='iPhone 16 Pro',apple_supplier_ids=[7])
        self.assertEqual([o['supplier_id'] for o in matches],[1,2,7])

    def test_unknown_query_rejects_unrelated_rows_before_parser(self):
        requested={'model':None,'family':None,'product_role':'device'}
        with patch.object(bot,'parse_product') as parse:
            self.assertFalse(bot._offer_matches('Bosch холодильник',requested,
                             {'original_name':'Samsung телевизор'}))
            parse.assert_not_called()

    def test_bare_catalog_family_search_includes_numbered_members(self):
        names=['Apple iPad Air 11 M5 256GB Blue',
               'Apple iPad Air 13 M4 512GB Silver',
               'iPad Air 11 2025 128GB',
               'Apple iPad Pro 11 M5 256GB',
               'Apple iPad mini 7 128GB',
               'Чехол для iPad Air 11',
               'Apple MacBook Air 13 M4 256GB']
        rows=[dict(original_name=n,supplier_id=1) for n in names]
        with patch.object(bot,'search_offers',return_value=rows) as search:
            _,_,matches=bot._find_search_matches('iPad Air')
        search.assert_called_once_with('ipad')
        self.assertEqual([o['original_name'] for o in matches],names[:3])
        with patch.object(bot,'search_offers',return_value=rows):
            _,_,matches=bot._find_search_matches('Apple iPad Air')
        self.assertEqual([o['original_name'] for o in matches],names[:3])

    def test_numbered_catalog_model_stays_specific(self):
        rows=[dict(original_name=n,supplier_id=1) for n in
              ['Apple iPad Air 11 256GB','Apple iPad Air 13 256GB']]
        with patch.object(bot,'search_offers',return_value=rows):
            _,_,matches=bot._find_search_matches('iPad Air 11')
        self.assertEqual(matches,rows[:1])

    def test_family_discovery_never_ignores_explicit_query_qualifiers(self):
        from product_parser import parse_product
        for query in ('iPad Air 2025','iPad Air 256GB','iPad Air Blue'):
            requested=parse_product(query)
            original='iPad Air 13 2026 512GB Silver'
            self.assertFalse(bot._catalog_family_search_matches(query,requested,
                             parse_product(original),original))

    def test_analyze_is_best_effort(self):
        import psycopg
        with patch.object(database,'_connect',side_effect=psycopg.OperationalError('unavailable')):
            database.analyze_offers()


class SearchVATTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.message = SimpleNamespace(chat_id=42, chat=SimpleNamespace(type='private'),
                                       reply_text=AsyncMock())
        self.query = SimpleNamespace(message=self.message, answer=AsyncMock())
        self.context = SimpleNamespace(user_data={}, _user_id=7)
        self.rows = [
            dict(id=1, supplier_id=1, supplier_name='Net only', tax_status='without_vat', price=Decimal('90')),
            dict(id=2, supplier_id=2, supplier_name='Both', tax_status='without_vat', price=Decimal('80'),
                 price_with_vat=Decimal('96'), wholesale_price=Decimal('75')),
            dict(id=3, supplier_id=3, supplier_name='Gross only', tax_status='with_vat', price=Decimal('92')),
            dict(id=4, supplier_id=4, supplier_name='Unknown', tax_status='unknown', price=Decimal('79')),
            dict(id=5, supplier_id=5, supplier_name='shop.a1.by', tax_status='unknown', price=Decimal('100')),
            dict(id=6, supplier_id=6, supplier_name='shop.mts.by', tax_status='without_vat', price=Decimal('105')),
        ]
        for row in self.rows:
            row.update(original_name='iPhone 17 Pro 256GB', currency='USD')

    def test_explicit_vat_basis_and_dual_prices(self):
        gross = bot._vat_search_offers(self.rows, 'with_vat')
        net = bot._vat_search_offers(self.rows, 'without_vat')
        self.assertEqual([r['id'] for r in gross], [2, 3, 5, 6])
        self.assertEqual([r['id'] for r in net], [1, 2])
        self.assertEqual(gross[0]['price'], Decimal('96'))
        self.assertEqual(bot._effective_tax_status(gross[0]), 'with_vat')
        self.assertNotIn('price_with_vat', gross[0])
        self.assertNotIn('wholesale_price', gross[0])
        self.assertEqual(net[1]['price'], Decimal('80'))
        self.assertNotIn('price_with_vat', net[1])
        self.assertEqual(net[1]['wholesale_price'], Decimal('75'))
        self.assertEqual(self.rows[1]['price'], Decimal('80'))
        self.assertEqual(self.rows[1]['price_with_vat'], Decimal('96'))
        self.assertEqual(self.rows[1]['tax_status'], 'without_vat')
        self.assertEqual(bot._vat_search_offers(self.rows, 'all'), self.rows)
        # The actual selected gross price, not the primary net price, drives sorting.
        self.assertEqual([r['id'] for r in sorted(gross, key=lambda r: bot._offer_sort_key(r, Decimal('3'), 'price'))],
                         [3, 2, 5, 6])
        rendered = bot.format_offer(gross[0], 1, Decimal('3'))
        self.assertIn('96.00 USD (288.00 BYN) (с НДС)', rendered)
        self.assertNotIn('80.00 USD', rendered)

    async def test_prompt_then_callback_filters_every_page_and_keeps_source(self):
        with patch.object(bot, '_find_search_matches', return_value=(None, None, self.rows)) as find, \
             patch.object(bot, 'get_usd_byn_rate', return_value=Decimal('3')), \
             patch.object(bot, '_send_search_blocks', new_callable=AsyncMock) as send, \
             patch.object(bot, 'register_search', return_value=None):
            await bot.run_search(self.message, 'iPhone 17 Pro', self.context)
            find.assert_not_called()
            keyboard = self.message.reply_text.call_args.kwargs['reply_markup']
            buttons = [b for row in keyboard.inline_keyboard for b in row]
            self.assertEqual([b.text for b in buttons], ['С НДС', 'Без НДС', 'Все предложения'])
            self.query.data = buttons[0].callback_data
            update = SimpleNamespace(callback_query=self.query)
            with patch.object(bot, 'allowed', return_value=True):
                await bot.callbacks(update, self.context)
            find.assert_called_once_with('iPhone 17 Pro')
            snapshot = self.context.user_data['search_result_snapshot']
            self.assertEqual(snapshot['vat_mode'], 'with_vat')
            self.assertEqual([r['id'] for r in send.call_args.args[2]], [3, 2, 5, 6])
            self.assertIn('НДС: С НДС', send.call_args.args[1])
            self.assertEqual(snapshot['all'][1]['price'], Decimal('80'))
            await bot.search_results_callback(self.query, self.context, f"sr:delivery:{snapshot['token']}:0")
            self.assertEqual(set(r['id'] for r in send.call_args.args[2]), {2, 3, 5, 6})
            await bot.search_results_callback(self.query, self.context, f"sr:vat:{snapshot['token']}:0")
            self.assertNotIn('search_result_snapshot', self.context.user_data)
            self.assertEqual(self.context.user_data['pending_search_vat']['query'], 'iPhone 17 Pro')

    async def test_no_matching_tax_can_select_again(self):
        await bot.run_search(self.message, 'iPhone', self.context)
        token = self.context.user_data['pending_search_vat']['token']
        with patch.object(bot, '_find_search_matches', return_value=(None, None, [self.rows[3]])), \
             patch.object(bot, 'get_usd_byn_rate') as rate:
            await bot.search_vat_callback(self.query, self.context, f'sv:{token}:with_vat')
            rate.assert_not_called()
        self.assertIn('Подходящих предложений нет', self.message.reply_text.call_args.args[0])
        self.assertNotEqual(self.context.user_data['pending_search_vat']['token'], token)

    async def test_stale_and_other_chat_buttons_do_not_search(self):
        await bot.run_search(self.message, 'old query', self.context)
        old = self.context.user_data['pending_search_vat']['token']
        await bot.run_search(self.message, 'new query', self.context)
        new = self.context.user_data['pending_search_vat']['token']
        with patch.object(bot, '_execute_search', new_callable=AsyncMock) as execute:
            await bot.search_vat_callback(self.query, self.context, f'sv:{old}:all')
            self.message.chat_id = 99
            await bot.search_vat_callback(self.query, self.context, f'sv:{new}:all')
            self.message.chat_id = 42
            await bot.search_vat_callback(self.query, self.context, f'sv:{new}:all')
            await bot.search_vat_callback(self.query, self.context, f'sv:{new}:all')
            execute.assert_awaited_once_with(self.message, 'new query', self.context, 'all')

    async def test_diagonal_choices_only_include_selected_tax(self):
        rows = [dict(self.rows[0], original_name='Телевизор Samsung 65"'),
                dict(self.rows[2], original_name='Телевизор Samsung 55"')]
        with patch.object(bot, '_find_search_matches', return_value=('tv', None, rows)), \
             patch.object(bot, 'get_usd_byn_rate', return_value=Decimal('3')):
            await bot._execute_search(self.message, 'телевизор Samsung', self.context, 'with_vat')
        snapshot = self.context.user_data['search_result_snapshot']
        keyboard = self.message.reply_text.call_args.kwargs['reply_markup']
        labels = [b.text for row in keyboard.inline_keyboard for b in row]
        self.assertTrue(any('55″' in label for label in labels))
        self.assertFalse(any('65″' in label for label in labels))
        snapshot['diagonal'] = 55
        self.assertEqual([r['id'] for r in bot._filtered_search_offers(snapshot)], [3])
