"""Pure evidence functions. These never contact the CRM or write a change."""
import re

# Normalize whole tokens so an abbreviation never changes a house number or
# a substring of a different word. Leave apartment and suite numbers in place.
STREET_WORDS = {
    'lane': 'ln', 'street': 'st', 'avenue': 'ave', 'road': 'rd',
    'drive': 'dr', 'boulevard': 'blvd', 'court': 'ct', 'place': 'pl',
    'pike': 'pk', 'highway': 'hwy', 'parkway': 'pkwy',
    'north': 'n', 'south': 's', 'east': 'e', 'west': 'w',
    'northwest': 'nw', 'southwest': 'sw', 'northeast': 'ne', 'southeast': 'se',
}


def normalized(value):
    return ' '.join(re.findall(r'[a-z0-9]+', (value or '').casefold()))


def street_key(value):
    return ' '.join(STREET_WORDS.get(word, word) for word in normalized(value).split())


def name_key(name):
    words = normalized(name).replace('health care', 'healthcare').split()
    aliases = {'centre': 'center', 'rehabilitation': 'rehab'}
    return ' '.join(aliases.get(w, w) for w in words if w not in {'and', 'the', 'at', 'of'})


def parent_id(accounts):
    parents = [r['account_id'] for r in accounts
               if normalized(r['name']) == 'bellhaven senior living parent account'
               and r['status'] == 'Active']
    if len(parents) != 1:
        raise ValueError('Identify one active Bellhaven parent before comparing accounts.')
    return parents[0]


def candidate(location, account, parent):
    """Use city and ZIP to find candidates, never to establish identity alone."""
    def same(a, b):
        return bool(a) and a == b
    if account['name'].endswith('(Parent Account)'):
        return None
    state = same(normalized(location['state']), normalized(account['billing_state']))
    city = same(normalized(location['city']), normalized(account['billing_city']))
    postal = same(location['zip'][:5], str(account['billing_zip'] or '')[:5])
    street = same(street_key(location['address']), street_key(account['billing_street']))
    name = same(name_key(location['name']), name_key(account['name']))
    if not (state and (city or postal or street or name)):
        return None
    return dict(row=account, name=name, street=street, city=city, postal=postal,
                location=street and (city or postal), parent=account['parent_id'] == parent,
                active=account['status']=='Active' and not account['chow_current_account']
                       and not account['duplicate_of_account'])


def compare(location, accounts, parent):
    options = [c for a in accounts if (c := candidate(location, a, parent))]
    options.sort(key=lambda c: (not c['active'], not c['location'], not c['name'],
                                not c['postal'], c['row']['account_id']))
    exact = [c for c in options if c['active'] and c['location'] and c['name']]
    same_site = [c for c in options if c['active'] and c['location']]
    if len(exact) == 1:
        best = exact[0]
        if not (best['city'] and best['postal']):
            label = 'Check location'
        elif not best['parent']:
            label = 'Check ownership'
        else:
            label = 'Matched'
    elif len(exact) > 1:
        label = 'Possible duplicate'
    elif len(same_site) > 1:
        label = 'Multiple candidates'
    elif same_site:
        label = 'Check name and ownership'
    elif any(c['name'] for c in options):
        label = 'Check address'
    else:
        label = 'No clear match'
    return dict(site=location, options=options, label=label)
