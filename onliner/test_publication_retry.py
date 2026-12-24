import unittest
from unittest.mock import Mock, patch
import requests
from . import publication as pub

class PublicationRetryTests(unittest.TestCase):
    @patch.object(pub.time,'sleep')
    def test_oauth_recovers(self,sleep):
        session=Mock()
        response=Mock(ok=True)
        response.json.return_value={'access_token':'test'}
        session.request.side_effect=[requests.ConnectTimeout(),response]
        self.assertEqual(pub.checked_json(session,'POST',pub.exporter.TOKEN_URL),{'access_token':'test'})
        sleep.assert_called_once_with(5)

    @patch.object(pub.time,'sleep')
    def test_get_exhausted(self,sleep):
        session=Mock()
        session.request.side_effect=requests.ConnectTimeout()
        with self.assertRaisesRegex(ValueError,'ConnectTimeout'):
            pub.checked_json(session,'GET','https://example.invalid')
        self.assertEqual(session.request.call_count,4)
        self.assertEqual([c.args[0] for c in sleep.call_args_list],[5,15,30])

    @patch.object(pub.time,'sleep')
    def test_patch_never_retried(self,sleep):
        session=Mock()
        session.request.side_effect=requests.ConnectTimeout()
        with self.assertRaises(ValueError):
            pub.checked_json(session,'PATCH','https://example.invalid')
        self.assertEqual(session.request.call_count,1)
        sleep.assert_not_called()

    @patch.object(pub.time,'sleep')
    def test_auth_rejection_not_retried(self,sleep):
        session=Mock()
        session.request.return_value=Mock(ok=False,status_code=401)
        with self.assertRaisesRegex(ValueError,'401'):
            pub.checked_json(session,'POST',pub.exporter.TOKEN_URL)
        self.assertEqual(session.request.call_count,1)
        sleep.assert_not_called()
