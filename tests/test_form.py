import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
import json
import app as module


class LocalImportTests(unittest.TestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        root = Path(d.name)
        (root/'locations.json').write_text(json.dumps({'locations':[]}))
        local = patch.multiple(module, accounts_file=root/'accounts.json', INVENTORY=root/'locations.json')
        local.start()
        self.addCleanup(local.stop)
        self.client = module.app.test_client()
        self.base = 'http://127.0.0.1:5167'
        self.form = {'token': 'dummy-token', 'form_key': module.form_key}

    @patch('app.save_snapshot')
    @patch('app.read_accounts')
    def test_browser_can_send_its_own_origin(self, read, save):
        with patch.object(module, 'active_token', None):
            read.return_value = {'accounts':[dict(account_id='abc',name='Bellhaven Senior Living (Parent Account)',status='Active')]}
            style = self.client.get('/static/review.css', base_url=self.base)
            self.assertEqual(style.headers['Referrer-Policy'], 'same-origin')
            style.close()
            resp = self.client.post('/connect', base_url=self.base,
                     headers={'Origin': self.base}, data=self.form)
            self.assertEqual(resp.status_code, 303)
            self.assertEqual(resp.headers['Location'], '/')
            read.assert_called_once_with('dummy-token')
            save.assert_called_once()
            self.assertNotIn('dummy-token', str(save.call_args))

    @patch('app.read_accounts')
    def test_reject_foreign_forms_and_stale_key(self, read):
        for origin in ('null','http://127.0.0.1:9000','https://example.org'):
            self.assertEqual(self.client.post('/connect', base_url=self.base,
                         headers={'Origin':origin}, data=self.form).status_code, 403)
        self.assertEqual(self.client.post('/connect', base_url=self.base,
                    headers={'Origin':self.base}, data=dict(self.form,form_key='wrong')).status_code,403)
        read.assert_not_called()
