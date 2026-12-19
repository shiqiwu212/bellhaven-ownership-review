"""A review flag and an address cross-reference are separate decisions."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import app
from crm import WriteError
from inventory import save_snapshot
from proposals import build, OWNERSHIP_NOTE
from workflow import Review
from test_review import site, row, PARENT, FakeCRM


class AddressLeadTests(TestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.review = Review(Path(d.name))
        self.local = row(parent_id='P',name='Bellhaven Hills',billing_street='50 Lake St',
                         billing_city='Hills',billing_zip='45555',status='Needs Review',
                         note='Original sales note.  \n'+OWNERSHIP_NOTE)
        self.peer = row(account_id='external1',name='Lake Home',parent_id='Q',parent_name='Lakes Care',
                        billing_street='50 Lake Street',billing_city='Hills',billing_zip='45555')
        self.accounts = [PARENT, row(account_id='ok',parent_id='P'),self.local,self.peer]
        self.mock = FakeCRM(self.accounts)
        save_snapshot(self.review.inventory,{'locations':[site()]})
        save_snapshot(self.review.crm,self.mock.read())

    def test_append_once_unchanged_billing_and_peer(self):
        p, = self.review.queue()['pending']
        self.assertEqual(p['kind'],'evidence')
        self.assertEqual(set(p['fields']),{'note'})
        note = p['fields']['note']
        self.assertTrue(note.startswith(self.local['note']+'\n'))
        self.assertIn('Lake Home (external1)',note)
        self.review.decide(p['id'],p['version'],'approve',self.mock,'Check the other record')
        self.assertEqual(self.mock.calls,[('old',{'note':note})])
        expected = deepcopy(self.accounts)
        expected[2]['note'] = note
        self.assertEqual(self.mock.accounts,expected)
        self.assertEqual(Review(self.review.root).queue()['pending'],[])
        self.assertFalse(build([site()],self.mock.accounts)['actions'])

    def test_rejection_persists_even_if_addresses_are_reordered(self):
        p, = self.review.queue()['pending']
        self.review.decide(p['id'],p['version'],'reject',self.mock)
        save_snapshot(self.review.crm,{'accounts':list(reversed(self.mock.accounts))})
        self.assertEqual(Review(self.review.root).queue()['pending'],[])
        self.assertFalse(self.mock.calls)

    def test_skip_weak_ambiguous_and_resolved_evidence(self):
        cases = [(dict(self.local,note='Reviewed by Finance'),self.peer),
                 (dict(self.local,note=OWNERSHIP_NOTE+' Ask Lake Home.'),self.peer),
                 (dict(self.local,note=OWNERSHIP_NOTE+' Review external1.'),self.peer),
                 (self.local,dict(self.peer,parent_id='P',status='Inactive')),
                 (self.local,dict(self.peer,billing_zip='45551')),
                 (self.local,dict(self.peer,billing_street='50 Lake St Suite 4')),
                 (self.local,dict(self.peer,duplicate_of_account='ok')),
                 (self.local,dict(self.peer,chow_current_account='ok')),
                 (self.local,dict(self.peer,parent_id='')),
                 (dict(self.local,billing_street='PO Box 10'),dict(self.peer,billing_street='PO Box 10')),
                 (self.local,self.peer,dict(self.peer,account_id='external2'))]
        for records in cases:
            with self.subTest(records=records):
                actions=build([site()],self.accounts[:2]+list(records))['actions']
                self.assertNotIn('evidence',[a['kind'] for a in actions])

    def test_stale_note_or_evidence_blocks_patch(self):
        p, = self.review.queue()['pending']
        for index,update in [(2,{'note':'New note'}),(3,{'billing_street':'9 West Lane'}),(3,{'parent_id':'R'})]:
            client=FakeCRM(self.accounts)
            client.accounts[index].update(update)
            with self.assertRaises(WriteError):
                self.review.decide(p['id'],p['version'],'approve',client)
            self.assertFalse(client.calls)

    def test_no_longer_missing(self):
        returned=dict(site(),name=self.local['name'],address='50 Lake St',zip='45555',city='Hills',
                      source_url='https://example.org/communities/hills')
        actions=build([site(),returned],self.accounts)['actions']
        self.assertNotIn('evidence',[a['kind'] for a in actions])

    def test_draft_tied_to_single_review_version(self):
        p, = self.review.queue()['pending']
        with patch.multiple(app,review=self.review,accounts_file=self.review.crm,active_token=None):
            client=app.app.test_client()
            for version in (p['version'],'outdated'):
                save_snapshot(self.review.root/'drafts.json',{p['id']:{'text':'Check account details','version':version}})
                resp=client.get('/review?item='+p['id'])
                self.assertEqual(resp.status_code,200)
                self.assertIn(b'Append only',resp.data)
                self.assertIn(b'Same billing address',resp.data)
                self.assertEqual(b'Check account details' in resp.data,version==p['version'])
            self.assertFalse(self.mock.calls)
            self.assertFalse(self.review.journal())
