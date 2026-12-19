"""Read the full sandbox account list. Never filter on the brand name."""
from inventory import BASE, read_session
from datetime import datetime, timezone
import requests


class ImportProblem(Exception):
    pass


def unpack(payload):
    if isinstance(payload, list):
        return payload, None
    if isinstance(payload, dict):
        total = payload.get('total', payload.get('total_count'))
        for field in ('accounts', 'results', 'items', 'data', 'records'):
            rows = payload.get(field)
            if isinstance(rows, list):
                return rows, int(total) if str(total).isdigit() else None
    raise ImportProblem('Unknown response format. Check the API contract before matching.')


def read_pages(get_page):
    accounts = {}
    expected = None
    for page in range(1, 101):
        rows, total = unpack(get_page(page))
        if total is not None:
            if expected is not None and total != expected:
                raise ImportProblem('The account count changed. Refresh before matching.')
            expected = total
        for row in rows:
            if not isinstance(row, dict) or not (row.get('id') or row.get('account_id')):
                raise ImportProblem('Account ID missing. Nothing imported.')
            key = str(row.get('id') or row['account_id'])
            if key in accounts:
                raise ImportProblem('Repeated account ID across pages. Retry the import.')
            accounts[key] = row
        if not rows or len(accounts) == expected:
            break
    else:
        raise ImportProblem('Too many pages. Check the API pagination.')
    if not accounts or (expected is not None and len(accounts) != expected):
        raise ImportProblem('Incomplete account list. Previous import preserved.')
    return list(accounts.values())


def read_accounts(token):
    if not token or len(token) > 512 or not token.isascii() or not token.isprintable() or ' ' in token:
        raise ImportProblem('Enter only the API token, without the Bearer prefix.')
    with read_session() as session:
        def get_page(page):
            r = session.get(BASE + '/api/v1/accounts', params={'page': page, 'page_size': 50},
                            headers={'Authorization': 'Bearer ' + token},
                            timeout=(5, 15), allow_redirects=False)
            if r.status_code in (401, 403):
                raise ImportProblem('Token not accepted. Copy the personal API token from your workspace.')
            if r.status_code != 200:
                raise ImportProblem(f'CRM returned HTTP {r.status_code}. Nothing imported.')
            return r.json()
        try:
            rows = read_pages(get_page)
        except (ValueError, requests.RequestException):
            raise ImportProblem('Could not read the CRM. Check connectivity and retry.') from None
    for row in rows:
        if not row.get('account_id'):
            row['account_id'] = row['id']
    return dict(collected_at=datetime.now(timezone.utc).isoformat(), accounts=rows)


def contact_matches(token, sites, accounts):
    """Use only administrator matches as secondary evidence. Never store raw contacts."""
    from matching import compare, parent_id, normalized
    parent = parent_id(accounts)
    wanted = {}
    for site in sites:
        people = normalized(site.get('administrator'))
        if not people:
            continue
        candidates = compare(site, accounts, parent)['options']
        for c in candidates:
            if c['active'] and c['location'] and (not c['name'] or len(candidates)>1):
                wanted.setdefault(c['row']['account_id'], set()).add(people)
    if not wanted:
        return {}, True
    matches = {}
    try:
        with read_session() as session:
            for page in range(1,51):
                response = session.get(BASE+'/api/v1/contacts',params={'page':page,'page_size':50},
                                       headers={'Authorization':'Bearer '+token},timeout=(5,12),
                                       allow_redirects=False)
                if response.status_code != 200:
                    return {}, False
                data = response.json()
                if isinstance(data,dict) and 'contacts' in data:
                    data['items'] = data['contacts']
                rows, total = unpack(data)
                for row in rows:
                    account = row.get('account_id')
                    if account in wanted:
                        full = row.get('name') or row.get('full_name') or (
                            (row.get('first_name') or '')+' '+(row.get('last_name') or ''))
                        person = normalized(full)
                        if person in wanted[account]:
                            matches.setdefault(account, set()).add(person)
                if not rows or (total is not None and page*50 >= total):
                    return {k:sorted(v) for k,v in matches.items()}, True
    except (ImportProblem, ValueError, requests.RequestException, AttributeError):
        pass
    return {}, False


class WriteError(Exception):
    """The remote outcome may need a read-back. Never resend a blind POST."""


class Sandbox:
    def __init__(self, token):
        self.token = token

    def read(self):
        return read_accounts(self.token)

    def send(self, method, path, fields):
        # No retry adapter for writes, no off-site redirects, no secrets in errors.
        try:
            r = requests.request(method, BASE+'/api/v1/accounts'+path, json=fields,
                                 headers={'Authorization':'Bearer '+self.token},
                                 allow_redirects=False, timeout=(5,15))
        except requests.RequestException:
            raise WriteError('Network interrupted. Check the saved action against the CRM.') from None
        if r.status_code not in (200,201,204):
            raise WriteError(f'CRM returned HTTP {r.status_code}. Check the account before retrying.')
        # Do not rely on a particular POST response shape. Verify by reading the list.

    def create(self, fields):
        self.send('POST', '', fields)

    def patch(self, account_id, fields):
        from urllib.parse import quote
        if not account_id or not account_id.replace('-','').replace('_','').isalnum():
            raise WriteError('Invalid account identifier.')
        self.send('PATCH', '/'+quote(account_id, safe=''), fields)
