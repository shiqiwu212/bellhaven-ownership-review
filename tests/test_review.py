"""Offline exercises. No real CRM calls or personal data."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from crm import WriteError
from inventory import save_snapshot
from proposals import build, needs_chow
from workflow import Review, verify_workspace
import app


def site():
    return dict(name='Bellhaven Point',address='8 Oak Lane',city='Pine',state='OH',
                zip='45000',phone='123-456-7800',administrator='Test Person',
                care_offerings=['Memory Support'],source_url='https://example.org/communities/point',
                listed_on=['Directory p. 1'])


def row(**kw):
    item=dict(account_id='old', name='Bellhaven Point', parent_id='other', parent_name='Other',
              billing_street='8 Oak Ln',billing_city='Pine',billing_state='OH',billing_zip='45000',
              phone='1234567800',care_type='Memory Care',status='Active',note='Existing note',
              lifetime_revenue=51250,outstanding_ar=3800,duplicate_of_account='',chow_current_account='')
    item.update(kw)
    return item


PARENT=row(account_id='P',name='Bellhaven Senior Living (Parent Account)',parent_id='',parent_name='')


class FakeCRM:
    def __init__(self, accounts):
        self.accounts=deepcopy(accounts)
        self.calls=[]
        self.fail=False

    def read(self):
        return {'accounts':deepcopy(self.accounts)}

    def create(self, fields):
        self.calls.append(('create',fields))
        self.accounts.append(row(account_id='new',lifetime_revenue=0,outstanding_ar=0,
                                 parent_name='Bellhaven', **fields))
        if self.fail:
            raise WriteError('Response lost.')

    def patch(self, aid, fields):
        self.calls.append((aid,fields))
        record=next(a for a in self.accounts if a['account_id']==aid)
        record.update(fields)
        if 'parent_id' in fields:
            record['parent_name']='Bellhaven'


class ReviewTests(TestCase):
    def setUp(self):
        d=TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root=Path(d.name)
        self.review=Review(self.root)

    def load(self,*accounts):
        self.client=FakeCRM([PARENT,*accounts])
        save_snapshot(self.review.inventory,{'locations':[site()]})
        save_snapshot(self.review.crm,self.client.read())
        return self.review.queue()['pending'][0]

    def act(self,p,decision='approve'):
        return self.review.decide(p['id'],p['version'],decision,self.client)

    def test_chow_writes_only_link_on_original(self):
        before=row()
        p=self.load(before)
        self.assertEqual(p['kind'],'chow')
        self.assertEqual(self.client.calls,[])
        self.act(p)
        self.assertEqual(self.client.accounts[1],dict(before,chow_current_account='new'))
        self.assertEqual(self.client.accounts[2]['parent_id'],'P')
        self.assertEqual(self.client.accounts[2]['lifetime_revenue'],0)
        self.assertEqual(self.review.queue()['pending'],[])
        with self.assertRaises(WriteError):
            self.act(p)
        self.assertEqual(len(self.client.calls),2)

    def test_no_revenue_or_no_ar(self):
        for rev,ar in [(0,1),(4,0),(0,0)]:
            self.assertFalse(needs_chow(row(lifetime_revenue=rev,outstanding_ar=ar)))
        p=self.load(row(outstanding_ar=0))
        self.assertEqual(p['kind'],'move')
        self.assertEqual(self.act(p)['status'],'Verified')
        self.assertEqual(self.client.calls,[('old',{'parent_id':'P'})])
        self.assertEqual(self.review.queue()['pending'],[])

    def test_bad_billing_data(self):
        p=self.load(row(outstanding_ar=None))
        self.assertEqual(p['kind'],'hold')
        with self.assertRaises(WriteError): self.act(p)
        self.assertEqual(self.client.calls,[])

    def test_rejection_persists_across_restarts(self):
        p=self.load(row())
        self.act(p,'reject')
        self.assertEqual(Review(self.root).queue()['pending'],[])
        self.assertEqual(self.client.calls,[])

    def test_live_change_blocks_write(self):
        p=self.load(row(outstanding_ar=0))
        self.client.accounts[1]['outstanding_ar']=500
        with self.assertRaises(WriteError):
            self.act(p)
        self.assertEqual(self.client.calls,[])

    def test_lost_create_response_is_reconciled_only_once(self):
        p=self.load(row())
        self.client.fail=True
        with self.assertRaises(WriteError):
            self.act(p)
        self.assertEqual(self.review.queue()['pending'],[])
        self.client.fail=False
        result=Review(self.root).reconcile(p['id'],self.client)
        self.assertEqual(result['status'],'Verified')
        self.assertEqual(len(self.client.calls),2)
        self.assertEqual(self.client.calls[-1],('old',{'chow_current_account':'new'}))

    def test_create_and_rerun(self):
        p=self.load()
        self.assertEqual(p['kind'],'create')
        self.act(p)
        self.assertEqual(self.review.queue()['pending'],[])
        self.assertEqual(len(self.client.calls),1)

    def test_duplicate_exact_phone_wins(self):
        p=self.load(row(parent_id='P',lifetime_revenue=0,outstanding_ar=0),
                    row(account_id='other',phone='999',parent_id='P',lifetime_revenue=0,outstanding_ar=0))
        self.assertEqual(p['kind'],'duplicate')
        self.act(p)
        self.assertEqual(self.client.calls,[('other',dict(duplicate_of_account='old',status='Inactive'))])
        self.assertEqual(self.review.queue()['pending'],[])

    def test_missing_is_not_detached(self):
        r=row(parent_id='P',name='Unlisted',billing_city='Distant',billing_zip='11111',billing_street='5 Hill Rd')
        result=build([site()],[PARENT,r])
        p=next(x for x in result['actions'] if x['kind']=='missing')
        self.assertEqual(set(p['fields']),{'status','note'})
        self.assertIn('Existing note',p['fields']['note'])
        self.assertEqual(p['fields']['status'],'Needs Review')

    def test_unrelated_same_address_needs_evidence(self):
        accounts=[PARENT,row(name='West'),row(account_id='B',name='East')]
        self.assertEqual(build([site()],accounts)['actions'][0]['kind'],'hold')
        for r in accounts[1:]: r['phone']=''
        chosen=build([site()],accounts,{'B':['test person']})['actions'][0]
        self.assertEqual(chosen['account']['account_id'],'B')

    def test_same_name_other_state(self):
        p=self.load(row(billing_state='CO'))
        self.assertEqual(p['kind'],'create')

    def test_workspace_ids_must_be_preserved(self):
        with self.assertRaises(WriteError):
            verify_workspace({'accounts':[row()]},{'accounts':[PARENT]})

    def test_browser_reject_does_not_write(self):
        p=self.load(row())
        with patch.object(app,'review',self.review), patch.object(app,'accounts_file',self.review.crm), patch.object(app,'active_token',None):
            web=app.app.test_client()
            self.assertIn(b'Preserve billing history',web.get('/review').data)
            response=web.post('/decision/'+p['id'],data=dict(version=p['version'],form_key=app.form_key,decision='reject'),follow_redirects=True)
            self.assertIn(b'No CRM write',response.data)
            self.assertEqual(self.client.calls,[])

    def test_browser_approval_requires_connection(self):
        p=self.load(row())
        with patch.object(app,'review',self.review), patch.object(app,'accounts_file',self.review.crm), patch.object(app,'active_token',None):
            web=app.app.test_client()
            response=web.post('/decision/'+p['id'],data=dict(version=p['version'],form_key=app.form_key,decision='approve'))
            self.assertEqual(response.status_code,409)
            self.assertEqual(self.review.journal(),{})

    def test_browser_approve_and_verify(self):
        p=self.load(row())
        with patch.object(app,'review',self.review), patch.object(app,'accounts_file',self.review.crm), patch.object(app,'active_token','test'), patch.object(app,'Sandbox',return_value=self.client):
            web=app.app.test_client()
            response=web.post('/decision/'+p['id'],data=dict(version=p['version'],form_key=app.form_key,decision='approve'),follow_redirects=True)
            self.assertIn(b'Verified in CRM',response.data)
            self.assertEqual(len(self.client.calls),2)

    def test_unmapped_service_requires_review(self):
        unknown=dict(site(),care_offerings=['New service'])
        for records in [[PARENT],[PARENT,row()]]:
            p=build([unknown],records)['actions'][0]
            self.assertEqual(p['kind'],'hold')
            self.assertEqual(p['fields'],{})

    def test_explain_disagreement_without_updating_phone(self):
        p=self.load(row(outstanding_ar=0,phone='2125550100'))
        with patch.object(app,'review',self.review), patch.object(app,'accounts_file',self.review.crm):
            result=app.app.test_client().get('/review')
            self.assertIn(b'Phone numbers differ',result.data)
            self.assertIn('✓ Street'.encode(),result.data)
            self.assertEqual(p['fields'],{'parent_id':'P'})

    def test_po_box_never_overwritten(self):
        p=self.load(row(parent_id='P',billing_street='PO Box 123'))
        self.assertEqual(p['kind'],'mail')
        self.assertEqual(set(p['fields']),{'status','note'})
        self.act(p,'reject')
        self.assertEqual(self.client.calls,[])

    def test_single_office_duplicate_cannot_retire_account_with_revenue(self):
        p=self.load(row(parent_id='P'),row(account_id='B',parent_id='P',phone='2125550100'))
        self.assertEqual(p['kind'],'hold')
        self.assertFalse(p['fields'])

    def test_post_timeout_without_remote_record_does_not_repeat(self):
        p=self.load()
        with patch.object(self.client,'create',side_effect=WriteError('Lost connection')) as create:
            with self.assertRaises(WriteError):
                self.act(p)
            with self.assertRaises(WriteError):
                self.review.reconcile(p['id'],self.client)
            self.assertEqual(create.call_count,1)
