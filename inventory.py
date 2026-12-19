"""Build a verified, traceable snapshot of the operator's public locations."""
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BASE = 'https://analyst-assessment-production.up.railway.app'
DATA = Path(__file__).resolve().parent / 'data'
INVENTORY = DATA / 'locations.json'


def save_snapshot(path, data):
    """Only replace a prior snapshot after the entire run has succeeded."""
    path.parent.mkdir(exist_ok=True, parents=True)
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write('\n')
    os.replace(f.name, path)


def read_session():
    session = requests.Session()
    retry = Retry(total=3, backoff_factor=.5, allowed_methods={'GET'},
                  status_forcelist=(429, 500, 502, 503, 504))
    session.mount('https://', HTTPAdapter(max_retries=retry))
    return session


def text(node):
    return ' '.join(node.stripped_strings).strip()


def parse_detail(soup, url):
    fields = {}
    for label in soup.find_all('dt'):
        fields[text(label).lower().strip(': ')] = label.find_next_sibling('dd')
    name = soup.find('h1')
    address = fields.get('address')
    care = fields.get('care offerings')
    if not (name and address and care):
        raise ValueError(f'Missing detail fields at {url}')
    # The street can include suite information. Parse the city/state/ZIP from the end.
    rows = [line.strip() for line in address.get_text('\n', strip=True).splitlines() if line.strip()]
    locality = re.fullmatch(r'(.+?),\s*([a-zA-Z]{2})\s+(\d{5}(?:-\d{4})?)', rows[-1]) if rows else None
    if len(rows) < 2 or not locality:
        raise ValueError(f'Unrecognized address at {url}: {rows}')
    city, state, zipcode = locality.groups()
    services = [text(b) for b in care.select('.badge')] or list(care.stripped_strings)
    if not (services and all(services) and text(name)):
        raise ValueError(f'Empty name or care offerings at {url}')
    return dict(name=text(name), address=', '.join(rows[:-1]), city=city.strip(),
                state=state.upper(), zip=zipcode, care_offerings=list(dict.fromkeys(services)),
                phone=text(fields['phone']) if fields.get('phone') else '',
                administrator=text(fields['administrator']) if fields.get('administrator') else '',
                source_url=url)


def discover(fetch):
    """Follow pagination and include detail links announced outside the directory."""
    home = fetch(BASE + '/')
    count = re.search(r'\b(\d+)\s+communities\b', text(home), re.I)
    advertised = int(count[1]) if count else None
    sources = {}
    pages = set()
    directory = set()

    def collect(soup, page, description):
        for link in soup.select('a[href]'):
            target = urlsplit(urljoin(page, link['href']))
            if (target.scheme, target.netloc) != ('https', urlsplit(BASE).netloc):
                continue
            path = target.path.rstrip('/')
            if re.fullmatch(r'/communities/[^/]+', path):
                key = BASE + path
                sources.setdefault(key, set()).add(description)
                if description != 'Homepage':
                    directory.add(key)

    collect(home, BASE + '/', 'Homepage')
    page = BASE + '/communities'
    expected_pages = expected_size = None
    while page:
        if page in pages or len(pages) >= 100 or urlsplit(page)._replace(query='', fragment='').geturl().rstrip('/') != BASE + '/communities':
            raise ValueError('Unexpected pagination link or loop')
        pages.add(page)
        soup = fetch(page)
        meta = re.search(r'Page\s+(\d+)\s+of\s+(\d+)\s+.\s+(\d+)\s+communities listed', text(soup), re.I)
        if meta:
            current, n_pages, n_rows = map(int, meta.groups())
            if current != len(pages) or expected_pages not in (None, n_pages) or expected_size not in (None, n_rows):
                raise ValueError('Directory changed during collection. Retry before matching.')
            expected_pages, expected_size = n_pages, n_rows
        collect(soup, page, f'Directory p. {len(pages)}')
        nxt = next((a for a in soup.select('a[href]') if text(a).lower().startswith('next') or 'next' in a.get('rel', [])), None)
        page = urljoin(page, nxt['href']) if nxt else None

    if not directory or expected_pages not in (None, len(pages)) or expected_size not in (None, len(directory)):
        raise ValueError(f'Incomplete directory: found {len(directory)} locations on {len(pages)} pages.')
    if advertised is not None and advertised != len(sources):
        raise ValueError(f'Coverage mismatch: homepage says {advertised}, found {len(sources)}. Check before matching.')
    return sources, dict(advertised=advertised, pages=len(pages), directory=len(directory),
                         home_only=len(sources.keys() - directory), total=len(sources))


def collect_inventory(fetch):
    sources, coverage = discover(fetch)
    locations = []
    for url, listed_on in sorted(sources.items()):
        row = parse_detail(fetch(url), url)
        row['listed_on'] = sorted(listed_on)
        locations.append(row)
    return dict(collected_at=datetime.now(timezone.utc).isoformat(), coverage=coverage, locations=locations)


def refresh(save=True):
    with read_session() as session:
        def fetch(url):
            response = session.get(url, timeout=(5, 15), allow_redirects=False)
            if response.status_code != 200:
                raise ValueError(f'HTTP {response.status_code} on {url}')
            return BeautifulSoup(response.content, 'html.parser', from_encoding='utf-8')
        result = collect_inventory(fetch)
        if save:
            save_snapshot(INVENTORY, result)
        return result


if __name__ == '__main__':
    result = refresh()
    print('Coverage:', result['coverage'])
    for row in result['locations']:
        if row['listed_on'] == ['Homepage'] or 'bellhaven' not in row['name'].lower():
            print(row)
