import hashlib
import hmac
import json
import os
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
from price_history_webapp import authenticate, register_search, get_session

class WebAppTests(unittest.TestCase):
    def signed(self, uid=123, stamp=1000):
        fields={'auth_date':str(stamp),'user':json.dumps({'id':uid})}
        check='\n'.join(k+'='+v for k,v in sorted(fields.items()))
        secret=hmac.new(b'WebAppData',b'token',hashlib.sha256).digest()
        fields['hash']=hmac.new(secret,check.encode(),hashlib.sha256).hexdigest()
        return urlencode(fields)

    @patch.dict(os.environ, {'OWNER_TELEGRAM_ID':'123','MANAGER_TELEGRAM_IDS':''})
    def test_auth(self):
        self.assertEqual(authenticate(self.signed(),'token',now=1001),'123')
        for raw,now in [(self.signed(456),1001),(self.signed(),5000),(self.signed()+'x',1001)]:
            with self.assertRaises(ValueError):
                authenticate(raw,'token',now=now)

    @patch.dict(os.environ, {'PRICE_HISTORY_WEBAPP_URL':'https://example.com'})
    def test_session_owner(self):
        url=register_search([{'id':1,'original_name':'iPhone 17 Pro 256GB Black'}],123)
        key=url.split('session=')[1]
        self.assertEqual(len(get_session(key,'123')),1)
        with self.assertRaises(ValueError):
            get_session(key,'456')


    @patch.dict(os.environ, {'OWNER_TELEGRAM_ID':'123','MANAGER_TELEGRAM_IDS':''})
    def test_publication_explicit_allowlist(self):
        self.assertEqual(authenticate(self.signed(456),'token',now=1001,allowed_ids={456}),'456')
        with self.assertRaises(ValueError):
            authenticate(self.signed(123),'token',now=1001,allowed_ids={456})
