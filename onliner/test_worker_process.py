"""Exercise the actual orchestration function, without networking or a live DB."""
import ast
import asyncio
from collections import Counter
from datetime import date
from decimal import Decimal
import logging
import os
from pathlib import Path
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from onliner import matching_shadow, product_identity, review_pipeline
from onliner.scan_performance import SyncStages


class WorkerProcessTests(unittest.IsolatedAsyncioTestCase):
    async def run_job(self, status, *, available_rate=True):
        source = Path(__file__).with_name('worker.py')
        # Isolate process() from worker startup imports: every I/O dependency
        # below is a controlled fixture, but the executed body is real code.
        module = ast.parse(source.read_text(encoding='utf-8'), filename=str(source))
        function = next(node for node in module.body
                        if isinstance(node, ast.AsyncFunctionDef) and node.name == 'process')
        stage = Mock()
        notify = Mock()
        completed = Mock(side_effect=lambda job, sheets, stats, parser: dict(
            stats, parser=parser,
            candidate_rows=len(sheets[0][1])-1, uncertain_rows=len(sheets[1][1])-1))
        header = ['Категория магазина', 'Модель магазина', 'Цвет магазина',
                  'Цена, BYN', 'Причина', 'Результат поиска в каталоге']
        lookup = {'status': 'exact', 'product_id': '123', 'manufacturer_name': 'Apple',
                  'section_id': '181'}
        row = ['Мобильные телефоны', 'Apple iPhone 17 256GB', 'черный', 2500, 'test', lookup]
        sheets = [('Можно добавить', [header[:], row]), ('Проверить', [header[:]]),
                  ('Уже на Onliner', [header[:]])]
        catalog = dict(products_discovered=1, products_priced=1, products_processed=1,
                       problems=0, rows=[row[:5]], api_variants_priced=1)

        def annotate(report, *, combined, job_id, exchange_rate):
            self.assertTrue(combined)
            self.assertEqual(job_id, 105)
            self.assertEqual(exchange_rate, Decimal('3.009'))
            for title, lines in report:
                lines[0].append('Рекомендация цены')
                for item in lines[1:]:
                    result = {'status': status}
                    if status == 'no_offer':
                        result.update(failure_stage='variant', rejection_reasons={'цвет': 2},
                                      fast_rejection_reasons={'цвет': 1},
                                      supplier_counts={'fast_model': 1, 'fast': 0})
                    item.append(result)
            return {'availability': {'normal': 1}, 'pricing': {status: 1},
                    'supplier_scan': {'rows': 1}}

        fetch_positions = Mock(return_value=[{'productId': '123', 'price': '2500'}])
        collect_catalog = Mock(return_value=catalog)
        namespace = dict(
            __name__='onliner.worker', __package__='onliner',
            asyncio=asyncio, os=os, time=time, log=logging.getLogger(__name__),
            SyncStages=SyncStages, store=SimpleNamespace(stage=stage, complete=completed),
            fetch_positions=fetch_positions,
            mobistore_api=SimpleNamespace(collect_catalog=collect_catalog),
            product_identity=product_identity, shop_table=lambda rows: rows,
            onliner_table=lambda rows: rows,
            comparison=SimpleNamespace(get_aliases=lambda _: {}, build=lambda *a: ([], [], []),
                                       make_report=lambda *a: (sheets, Counter(), None)),
            catalog_lookup=SimpleNamespace(annotate=lambda *a, **kw: {'exact': 1}),
            public_catalog=SimpleNamespace(annotate=lambda *a, **kw: {}),
            review_pipeline=review_pipeline, pricing=SimpleNamespace(annotate=annotate),
            notify=notify,
        )
        exec(compile(ast.Module(body=[function], type_ignores=[]), str(source), 'exec'), namespace)
        quote = SimpleNamespace(day=date(2026, 12, 26), rate=Decimal('3.009'), source='TheMoney')
        with patch.dict(os.environ, {'PRODUCT_REFERENCE_ENABLED': '0'}), \
             patch.object(matching_shadow, 'summarize', return_value=({}, {}, [])), \
             patch('bsb_rate.get_quote', return_value=quote if available_rate else None):
            if not available_rate:
                with self.assertRaisesRegex(RuntimeError, 'Нет актуального курса'):
                    await namespace['process'](105)
                fetch_positions.assert_not_called()
                collect_catalog.assert_not_called()
                completed.assert_not_called()
                self.assertIn((105, 'check_exchange_rate'), [c.args for c in stage.call_args_list])
                return
            await namespace['process'](105)
        completed.assert_called_once()
        self.assertIn((105, 'save_results'), [c.args for c in stage.call_args_list])
        notify.assert_called_once()
        saved = completed.call_args.args[2]
        self.assertEqual(saved['pricing'], {status: 1})
        self.assertEqual(saved['exchange_rate'], {'date':'2026-12-26','rate':'3.009','source':'TheMoney'})
        return saved

    async def test_unmatched_product_reaches_atomic_storage_with_diagnostics(self):
        saved = await self.run_job('no_offer')
        self.assertEqual(saved['procurement_diagnostics']['stages'], {'variant': 1})
        self.assertEqual(saved['procurement_diagnostics']['fast_blocked'], 1)
        self.assertEqual(saved['Проверить'], 1)

    async def test_no_rate_and_priced_results_also_reach_storage(self):
        for status in ('no_rate', 'ok'):
            with self.subTest(status=status):
                saved = await self.run_job(status)
                self.assertEqual(saved['procurement_diagnostics']['stages'], {})
                self.assertEqual(saved['Можно добавить'], int(status == 'ok'))

    async def test_missing_current_rate_stops_before_catalog_or_summary(self):
        await self.run_job('no_rate', available_rate=False)
