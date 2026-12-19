import unittest
from matching import compare, street_key

class CompareTests(unittest.TestCase):
    def setUp(self):
        self.site=dict(name='Example Grove', address='210 Orchard Lane', city='Maplewood',
                       state='OH', zip='44280')
        self.crm=dict(account_id='A',name='Example Grove',billing_street='210 Orchard Ln.',
                      billing_city='Maplewood',billing_state='OH',billing_zip='44280',
                      status='Active',parent_id='P',chow_current_account='',duplicate_of_account='')

    def test_different_address_in_the_same_zip(self):
        other = dict(self.crm,account_id='B',name='Other home',billing_street='431 Main St')
        result = compare(self.site,[other,self.crm],'P')
        self.assertEqual(result['label'],'Matched')
        self.assertEqual(result['options'][0]['row']['account_id'],'A')
        self.assertFalse(result['options'][1]['street'])
        self.assertEqual(compare(self.site,[other],'P')['label'],'No clear match')

    def test_directions_and_units(self):
        self.assertEqual(street_key('123 Northwest Lake Avenue'), street_key('123 NW Lake Ave'))
        self.assertNotEqual(street_key('123 West Lake Ave'), street_key('123 East Lake Ave'))
        self.assertNotEqual(street_key('123 Lake Ave Unit 2'), street_key('123 Lake Ave'))

    def test_duplicate_and_missing_parent(self):
        self.assertEqual(compare(self.site,[self.crm,dict(self.crm,account_id='C')],'P')['label'],'Possible duplicate')
        self.assertEqual(compare(self.site,[dict(self.crm,parent_id='')],'P')['label'],'Check ownership')

    def test_zip_conflict_and_old_accounts(self):
        self.assertEqual(compare(self.site,[dict(self.crm,billing_zip='44555')],'P')['label'],'Check location')
        self.assertNotEqual(compare(self.site,[dict(self.crm,chow_current_account='D')],'P')['label'],'Matched')
