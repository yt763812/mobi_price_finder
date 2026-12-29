"""Read-only publication journal search tests."""
import unittest
from unittest.mock import MagicMock, patch
from onliner import publication_webapp as web

BATCH='11111111-1111-4111-8111-111111111111'

class JournalSearchTests(unittest.TestCase):
    def setUp(self):
        self.conn=MagicMock()
        self.connect=MagicMock()
        self.connect.return_value.__enter__.return_value=self.conn
        for target, value in (
            ('onliner.store.approval_ids',{1}),
            ('onliner.store.launch_ids',{1}),
            ('onliner.store.connect',self.connect.return_value),
            ('onliner.publication_webapp.current_progress',None),
            ('onliner.publication.queue_health','healthy'),
        ):
            if target=='onliner.store.connect':
                p=patch(target,self.connect)
            else:
                p=patch(target,return_value=value)
            p.start();self.addCleanup(p.stop)
        self.calls=[]
        def execute(sql,params=()):
            self.calls.append((sql,params))
            result=MagicMock()
            if 'GROUP BY batch_id' in sql:
                result.fetchall.return_value=[]
            elif 'GROUP BY state' in sql:
                result.fetchall.return_value=[{'state':'verified','n':75},{'state':'queued','n':3}]
            elif 'SELECT count(*) AS n' in sql:
                result.fetchone.return_value={'n':2}
            elif 'SELECT id,batch_id' in sql:
                result.fetchall.return_value=[{'id':1,'product_id':'123','title':'iPhone 17'}]
            else:
                result.fetchone.return_value={'ok':1}
            return result
        self.conn.execute.side_effect=execute

    def test_search_across_entire_batch_before_paging(self):
        result=web.dispatch('/api/publication/journal',{'batch_id':BATCH,'offset':50,'search':'  iPHONE  '},'1')
        self.assertEqual(result['states'],{'verified':75,'queued':3})
        self.assertEqual(result['match_count'],2)
        self.assertEqual(result['search'],'iPHONE')
        self.assertTrue(result['can_cancel'])
        search_calls=[(sql,params) for sql,params in self.calls if 'strpos(' in sql]
        self.assertEqual(len(search_calls),2)
        self.assertEqual(search_calls[0][1],(BATCH,'iPHONE'))
        self.assertEqual(search_calls[1][1],(BATCH,'iPHONE',web.PAGE,50))
        self.assertIn("payload->>'vendor'",search_calls[1][0])
        self.assertIn("payload->>'model'",search_calls[1][0])
        self.assertIn('lower(%s)',search_calls[1][0])
        self.assertNotIn('strpos',next(sql for sql,_ in self.calls if 'GROUP BY state' in sql))

    def test_global_literal_search_and_no_search(self):
        query="%_' OR 1=1 --"
        result=web.journal(1,search=query)
        self.assertEqual(result['match_count'],2)
        for sql,params in self.calls:
            if 'strpos(' in sql:
                self.assertNotIn(query,sql)
                self.assertEqual(params[0],query)
                self.assertIn(' WHERE strpos',sql)
        self.calls.clear()
        result=web.journal(1,search='  ')
        self.assertEqual(result['match_count'],78)
        self.assertFalse(any('strpos(' in sql for sql,_ in self.calls))

    def test_invalid_queries_and_permissions(self):
        for value in (None,42,[], 'x'*201, 'x\x00y'):
            with self.assertRaises(ValueError):web.journal(1,search=value)
        with self.assertRaises(PermissionError):web.journal(2,search='iPhone')
        self.connect.assert_not_called()
