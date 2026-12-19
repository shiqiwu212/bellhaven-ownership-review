from unittest import TestCase
from unittest.mock import patch
from bs4 import BeautifulSoup

from inventory import BASE, collect_inventory
from crm import ImportProblem, read_pages, read_accounts

def fixture(home_total=2, has_next=True):
    web = {
        '/': f'{home_total} communities <a href="/communities/new">New</a>',
        '/communities': 'Page 1 of 2 · 2 communities listed <a href="/communities/new">New</a>'
                        + ('<a href="?page=2">Next →</a>' if has_next else ''),
        '/communities?page=2': 'Page 2 of 2 · 2 communities listed <a href="/communities/old">Manor</a>',
    }
    for slug in ['new','old']:
        web['/communities/' + slug] = (
            f'<h1>{slug} Manor</h1><dl><dt>Address</dt><dd>35 Oak Rd<br>West Lake, PA 01234</dd>'
            '<dt>Care Offerings</dt><dd><span class="badge">A</span> <span class="badge">B</span></dd></dl>')
    return web


def run_example(web):
    return collect_inventory(lambda url: BeautifulSoup(web[url[len(BASE):]], 'html.parser'))


class SourceTests(TestCase):
    def test_repeated_link_deduplicated_and_fields_preserved(self):
        data = run_example(fixture())
        self.assertEqual(data['coverage']['total'], 2)
        self.assertEqual(data['coverage']['pages'], 2)
        self.assertEqual(data['locations'][0]['zip'], '01234')
        self.assertEqual(data['locations'][0]['care_offerings'], ['A', 'B'])
        self.assertEqual(data['locations'][0]['listed_on'], ['Directory p. 1', 'Homepage'])

    def test_home_only_link_counts_even_without_brand(self):
        web = fixture(3)
        web['/'] += '<a href="/communities/extra">Third</a>'
        web['/communities/extra'] = web['/communities/old'].replace('old Manor','Third').replace('35 Oak','22 Pine')
        data = run_example(web)
        self.assertEqual(data['coverage']['home_only'], 1)
        self.assertEqual(data['coverage']['total'], 3)

    def test_missing_next_stops_the_run(self):
        with self.assertRaises(ValueError):
            run_example(fixture(has_next=False))

    def test_discrepancy_stops_the_run(self):
        with self.assertRaises(ValueError):
            run_example(fixture(3))

    def test_missing_address_stops_the_run(self):
        web = fixture()
        web['/communities/old'] = '<h1>Old Manor</h1>'
        with self.assertRaises(ValueError):
            run_example(web)

    def test_all_crm_pages(self):
        pages = [{'items':[{'id':'A'}], 'total':2},{'items':[{'id':'B'}], 'total':2}]
        self.assertEqual([r['id'] for r in read_pages(lambda n:pages[n-1])], ['A','B'])

    def test_repeated_page_stops_the_run(self):
        with self.assertRaises(ImportProblem):
            read_pages(lambda n: [{'id':'abc'}])

    @patch('crm.read_session')
    def test_only_get_fixed_endpoint_no_redirects(self, session):
        client = session.return_value.__enter__.return_value
        client.get.return_value.status_code = 200
        client.get.return_value.json.return_value = {'accounts':[{'id':'A'}], 'total':1}
        data = read_accounts('EXAMPLE')
        client.get.assert_called_once_with(BASE + '/api/v1/accounts',params={'page':1, 'page_size':50},
            headers={'Authorization':'Bearer EXAMPLE'}, timeout=(5,15),allow_redirects=False)
        self.assertNotIn('EXAMPLE', str(data))
        client.patch.assert_not_called()
        client.post.assert_not_called()
