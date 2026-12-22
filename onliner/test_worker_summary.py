import unittest
from collections import Counter
from unittest.mock import patch, Mock
import requests

from onliner import worker


class WorkerSummaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_process_saves_nested_summary_from_counter(self):
        combined={'availability':{'normal':1},'pricing':{'ok':1},
                  'supplier_scan':{'rows':20,'seconds':2.5}}
        counts=Counter({'Можно добавить':1})
        catalog={'rows':[['Мобильные телефоны','test','black',100,'ok']],
                 'products_discovered':1,'products_priced':1,
                 'products_processed':1,'problems':0}
        online=[{'productId':'1','model':'test'}]
        with patch.object(worker,'fetch_positions',return_value=online), \
             patch.object(worker.autopilot,'sync_settings',return_value={'enabled':False}), \
             patch.object(worker.mobistore_api,'collect_catalog',return_value=catalog), \
             patch.object(worker.comparison,'build',return_value=([],[],[])), \
             patch.object(worker.comparison,'make_report',return_value=([],counts,[])), \
             patch.object(worker.catalog_lookup,'annotate',return_value={}), \
             patch('reference_catalog.persist',return_value={'version':1,'observed':{'mobistore':1,'onliner':2},'directories':1}), \
             patch('canonical_catalog.build',return_value={'models':1,'variants':2,'observations':3}), \
             patch('catalog_fact_candidates.refresh',return_value={'observed':3,'stored':2}), \
             patch.object(worker.public_catalog,'annotate',return_value={}), \
             patch.object(worker.review_pipeline,'reconcile',return_value={}), \
             patch.object(worker.review_pipeline,'finalize'), \
             patch.object(worker.pricing,'annotate',return_value=combined), \
             patch.object(worker.store,'stage'), \
             patch.object(worker.store,'complete',side_effect=lambda j,s,st,p:dict(st)), \
             patch.object(worker,'notify') as notify:
            await worker.process(66)
            summary=worker.store.complete.call_args.args[2]
            self.assertIs(type(summary),dict)
            self.assertEqual(summary['supplier_scan'],combined['supplier_scan'])
            self.assertEqual(summary['availability'],combined['availability'])
            self.assertEqual(summary['pricing'],combined['pricing'])
            self.assertEqual(summary['reference_catalog']['observed'],{'mobistore':1,'onliner':2})
            self.assertEqual(summary['draft_catalog']['models'],1)
            notify.assert_called_once()

    async def test_notification_does_not_log_token(self):
        token='fake-test-token'
        response=Mock(status_code=400)
        exc=requests.HTTPError('request failed https://api.telegram.org/bot'+token+'/sendMessage',response=response)
        with patch.dict('os.environ',{'TELEGRAM_BOT_TOKEN':token}), \
             patch.object(worker.store,'approval_ids',return_value={1}), \
             patch.object(worker.requests,'post',side_effect=exc), \
             self.assertLogs(worker.log,level='WARNING') as logs:
            worker.notify('test')
        self.assertNotIn(token,' '.join(logs.output))
        self.assertIn('400',' '.join(logs.output))
