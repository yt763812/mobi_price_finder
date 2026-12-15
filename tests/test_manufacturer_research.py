import unittest
from unittest.mock import patch,MagicMock
from manufacturer_research import allowed_url,domains_for,excerpt,run,public_host
from onliner.technical_hypotheses import drafts


class ResearchTests(unittest.TestCase):
    def test_domain_allowlist_no_lookalikes_or_credentials(self):
        for url in ('http://apple.com/x','https://apple.com.evil.example/x','https://apple.com@evil.example/x',
                    'https://support.apple.com:444/x','https://127.0.0.1/x'):
            self.assertFalse(allowed_url(url,['apple.com']),url)
        self.assertTrue(allowed_url('https://support.apple.com/en-us/123',['apple.com']))
        with patch('manufacturer_research.socket.getaddrinfo',return_value=[(0,0,0,'',('127.0.0.1',443))]):
            self.assertFalse(public_host('support.apple.com'))

    def test_literal_source_excerpt_not_snippet(self):
        d=dict(model='QCY H3',source_model='qcy h3',field='model_code',value='BH23H3A',selectors=['BH23H3A'])
        self.assertIsNone(excerpt(d,'Other product','BH23H3A model number'))
        self.assertIsNotNone(excerpt(d,'QCY H3 technical specifications','Model number BH23H3A'))
        self.assertIsNone(excerpt(d,'QCY H3','Model number BH23H3AB'))

    def test_sim_needs_both_model_code_and_feature(self):
        d=dict(model='Apple iPhone 16',source_model='iPhone 16',field='sim',value='physical',selectors=['A3286'])
        self.assertIsNone(excerpt(d,'iPhone 16','A3286 model number'))
        self.assertIsNotNone(excerpt(d,'iPhone 16','A3286 with nano SIM tray'))

    def test_no_key_no_network(self):
        with patch.dict('os.environ',{'BRAVE_SEARCH_API_KEY':'','EXA_API_KEY':'','TAVILY_API_KEY':''}),patch('manufacturer_research.requests.Session') as s:
            self.assertEqual(run([{'id':'x','draft':{}}])['state'],'no_api_key')
            s.assert_not_called()

    def test_generation_and_sim_hypotheses_do_not_change_capacity_or_color(self):
        t=dict(category='Планшеты',model='Apple iPad Pro 11" 2025 256GB',color='серебристый',
               lookup={'title':'iPad Pro 11" 2025 256GB (серебристый)'})
        ds=list(drafts(t,{'original_name':'Apple iPad Pro 11 M5 256GB Silver Wi-Fi'}))
        self.assertTrue(any(x['field']=='generation' and x['selectors']==['M5'] for x in ds))
        self.assertFalse(any(x['field'] in ('storage','color') for x in ds))
        t=dict(category='Мобильные телефоны',model='Apple iPhone 16 nano-SIM 128GB',color='розовый',
               lookup={'title':'iPhone 16 128GB (розовый)'})
        ds=list(drafts(t,{'original_name':'Apple iPhone 16 128GB Pink A3286'}))
        self.assertTrue(any(x['field']=='sim' and x['selectors']==['A3286'] for x in ds))
        self.assertFalse(any(x['field']=='sim' for x in drafts(t,{'original_name':'Apple iPhone 16 128GB Pink A3286 eSIM'})))


    def test_pdf_text_extraction_isolated(self):
        import io
        from pypdf import PdfWriter
        from manufacturer_research import extract_pdf
        writer=PdfWriter()
        writer.add_blank_page(width=200,height=200)
        buf=io.BytesIO()
        writer.write(buf)
        self.assertEqual(extract_pdf(buf.getvalue()).strip(),'')


    def test_search_provider_payloads_and_no_redirects(self):
        import json
        from manufacturer_search import search
        for name in ('exa','tavily','brave'):
            session=MagicMock()
            method=session.get if name=='brave' else session.post
            response=method.return_value.__enter__.return_value
            response.status_code=200
            rows={'results':[{'url':'https://apple.com/model'}]}
            response.iter_content.return_value=[json.dumps({'web':rows} if name=='brave' else rows).encode()]
            self.assertEqual(search(session,name,'secret','iPhone A3286',['apple.com']),['https://apple.com/model'])
            kwargs=method.call_args.kwargs
            self.assertFalse(kwargs['allow_redirects'])
            if name=='exa':
                self.assertEqual(kwargs['json'],{'query':'iPhone A3286','type':'lite','numResults':5,'includeDomains':['apple.com']})
            elif name=='tavily':
                self.assertEqual(kwargs['json']['search_depth'],'basic')
                self.assertFalse(kwargs['json']['include_answer'])
            self.assertNotIn('secret',str(kwargs.get('json') or kwargs.get('params')))

    def test_provider_order_and_hard_limits(self):
        from manufacturer_search import configured
        with patch.dict('os.environ',{'EXA_API_KEY':'a','TAVILY_API_KEY':'b','BRAVE_SEARCH_API_KEY':'c',
                                      'MANUFACTURER_EXA_MONTHLY_LIMIT':'999999','MANUFACTURER_TAVILY_MONTHLY_LIMIT':'bad',
                                      'MANUFACTURER_SEARCH_PROVIDERS':'exa,tavily,brave,exa'}):
            self.assertEqual(configured(),[('exa','a',2000),('brave','c',800)])


    def test_branded_source_can_omit_brand_and_counterevidence(self):
        from manufacturer_research import contradiction
        d=dict(model='JBL Tune 110',source_model='jbl tune 110',field='model_code',value='JBLT110BLK',selectors=['JBLT110BLK'])
        self.assertIsNotNone(excerpt(d,'Tune 110 wired headphones','Product SKU JBLT110BLK'))
        self.assertIsNone(excerpt(d,'Tune 110 BT','Unrelated code JBLT110BLKX'))
        d=dict(model='Xiaomi Redmi Note 15',source_model='Xiaomi Redmi Note 15',field='radio',value='5g',selectors=['AB12345'])
        self.assertIsNotNone(contradiction(d,'Redmi Note 15 4G','Model AB12345'))
        self.assertIsNone(contradiction(d,'Redmi Note 15 5G','Model AB12345 supports 4G bands'))
        self.assertIsNone(contradiction(d,'Redmi Note 15 4G','Model AB99999'))

    def test_no_radio_hypothesis_from_family_name(self):
        for name in ('Xiaomi Redmi Note 15','Xiaomi Redmi Note 15 Pro'):
            t=dict(category='Мобильные телефоны',model=name+' 5G 8/256GB',color='черный',lookup={'title':name+' 5G 8/256GB'})
            self.assertFalse(any(d['field']=='radio' for d in drafts(t,{'original_name':name+' 8/256 Black EU'})))
