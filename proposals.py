"""Build explicit changes. Nothing in this module can send a CRM write."""
import hashlib
import json
import re
from decimal import Decimal, InvalidOperation

from matching import compare, parent_id, street_key, normalized

LABELS = {
    'chow':'Preserve billing history', 'move':'Change parent', 'create':'Add facility',
    'rename':'Update name', 'zip':'Correct ZIP', 'duplicate':'Link duplicate',
    'missing':'Check ownership', 'evidence':'Document shared address',
    'mail':'Check billing address', 'hold':'Investigate identity'
}
OWNERSHIP_NOTE = 'Absent from Bellhaven website. Verify ownership before changing parent or contacting the facility.'
CARE = {'Short-Term Rehabilitation & Nursing':'Skilled Nursing',
        'Memory Support':'Memory Care', 'Assisted Living':'Assisted Living'}


def phone(value):
    digits = re.sub(r'\D', '', value or '')
    return digits[-10:] if len(digits) in (10, 11) else ''


def same_phone(s, r):
    number = phone(s.get('phone'))
    return bool(number and number == phone(r.get('phone')))


def amounts(row):
    try:
        numbers = [Decimal(str(row[k])) for k in ('lifetime_revenue','outstanding_ar')]
    except (InvalidOperation, KeyError, TypeError):
        return None
    return numbers if all(x.is_finite() and x >= 0 for x in numbers) else None


def needs_chow(row):
    """No negative, missing or unknown amounts are interpreted as zero."""
    numbers = amounts(row)
    if numbers is None:
        raise ValueError('Verify both billing fields first.')
    revenue, ar = numbers
    return revenue > 0 and ar > 0


def new_account(s, parent):
    offerings = s['care_offerings']
    result = dict(name=s['name'], parent_id=parent, billing_street=s['address'],
                  billing_city=s['city'], billing_state=s['state'], billing_zip=s['zip'],
                  care_type=CARE[offerings[0]], status='Active')
    if s.get('phone'):
        result['phone'] = s['phone']
    return result


def digest(data):
    raw = json.dumps(data, sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(raw).hexdigest()[:24]


def billing_key(row):
    """Require a full street address, including locality, unit and postal code."""
    street = street_key(row.get('billing_street'))
    city = normalized(row.get('billing_city'))
    state = normalized(row.get('billing_state'))
    zipcode = str(row.get('billing_zip') or '').strip()
    if (not city or not state or not re.fullmatch(r'\d{5}(?:-\d{4})?', zipcode)
            or not re.match(r'^\d+\w* ', street)):
        return None
    return street, city, state, zipcode


def address_lead(target, accounts):
    """A cross-reference for Sales, never a claim of common ownership."""
    note = target.get('note') or ''
    key = billing_key(target)
    if not key or OWNERSHIP_NOTE not in note:
        return None
    peers = [r for r in accounts if r['account_id'] != target['account_id']
             and r['status'] == 'Active' and not r.get('duplicate_of_account')
             and not r.get('chow_current_account') and not r['name'].endswith('(Parent Account)')
             and billing_key(r) == key]
    if len(peers) != 1:
        return None
    peer = peers[0]
    if (not peer.get('parent_id') or peer['parent_id'] == target['parent_id']
            or not peer.get('parent_name') or not normalized(peer['name'])
            or normalized(peer['name']) in normalized(note)
            or peer['account_id'].casefold() in note.casefold()):
        return None
    return peer


def build(sites, accounts, contacts=None):
    """Returns proposed changes, unresolved cases, and a per-location classification."""
    parent = parent_id(accounts)
    contacts = contacts or {}
    actions, classified, used = [], {}, set()

    def add(kind, s, row, reason, change, evidence=(), survivor=None):
        name = s['name'] if s else row['name']
        city = s['city'] if s else row['billing_city']
        account = row['account_id'] if row else None
        # Stable across daily fetch times, pagination, and reordering.
        site_key = s['source_url'] if s else ''
        uid = digest([parent, site_key, kind, account, change])
        change = dict(change)
        if kind in ('create','chow'):
            change['note'] = '[BH-' + uid + '] Website care: ' + ', '.join(s['care_offerings'])
        if 'note' in change and row and kind != 'chow':
            old = row.get('note') or ''
            change['note'] = old + ('\n' if old and not old.endswith('\n') else '') + change['note']
        alt = sorted([r for r in evidence if r != row], key=lambda r:r['account_id'])
        item = dict(id=uid, kind=kind, label=LABELS[kind], name=name, city=city,
                    site=s, account=row, reason=reason, fields=change, others=alt,
                    survivor=survivor, parent=parent)
        item['version'] = digest([row, change, alt, survivor, s, reason])
        actions.append(item)
        if s:
            classified[site_key] = LABELS[kind]
        if row:
            used.add(account)

    for s in sites:
        key = s['source_url']
        opts = compare(s, accounts, parent)['options']
        live = [c for c in opts if c['active']]
        close = [c for c in live if c['location']]
        rows = [c['row'] for c in opts]
        # Protect every plausible current child from an erroneous "no longer listed" action.
        for c in opts:
            if c['parent'] and (c['location'] or c['name']):
                used.add(c['row']['account_id'])
        same = [c for c in close if c['name']]
        admin = normalized(s.get('administrator'))
        def admin_match(c):
            return bool(admin and admin in contacts.get(c['row']['account_id'], []))
        def corroborated(c):
            return same_phone(s, c['row']) or admin_match(c)
        if len(same) > 1:
            supported = [c for c in same if corroborated(c)]
            if (len(same)==2 and len(supported)==1 and
                    all(c['parent'] and c['postal'] and c['city'] for c in same)):
                survivor = supported[0]['row']
                old = next(c['row'] for c in same if c['row'] != survivor)
                if amounts(old) == [0,0] and not any(r['chow_current_account']==old['account_id'] for r in accounts):
                    why = 'The keeper matches the published phone.' if same_phone(s, survivor) else 'Only the keeper has the listed administrator.'
                    add('duplicate',s,old,'Both accounts match the name and full address. '+why+
                        ' The other copy has no revenue or unpaid balance. Keep its history and link it to the survivor.',
                        {'duplicate_of_account':survivor['account_id'], 'status':'Inactive'}, rows, survivor)
                    continue
            add('hold',s,None,'More than one account matches. Verify billing and identity before choosing a survivor.',{},rows)
            continue

        best = same[0] if same else None
        corroboration = ''
        if not best and close:
            contenders = [c for c in close if corroborated(c)]
            if len(contenders)==1:
                best = contenders[0]
                corroboration = 'The website phone matches.' if same_phone(s,best['row']) else 'The listed administrator matches a CRM contact.'
            elif len(close)==1 and close[0]['city'] and close[0]['postal'] and close[0]['parent']:
                best = close[0]
                corroboration = 'Only one record shares the full address and the Bellhaven parent. Check the former name.'
            elif (len(close)==1 and close[0]['city'] and close[0]['postal']
                  and close[0]['row']['care_type'] in [CARE.get(x) for x in s['care_offerings']]):
                best = close[0]
                corroboration = ('One record shares the full address and care type, but the name and parent differ. '
                                 'Confirm the operator change independently before approving.')
            else:
                add('hold',s,None,'Multiple or conflicting identities at this site. Check the administrator and phone before moving any account.',{},rows)
                continue

        if best:
            row = best['row']
            used.add(row['account_id'])
            patch = {}
            if not best['name']:
                patch['name'] = s['name']
            if not best['postal'] and best['city'] and (best['name'] or corroborated(best)):
                patch['billing_zip'] = s['zip']
            if not best['city'] or (not best['postal'] and 'billing_zip' not in patch):
                add('hold',s,row,'Locality conflicts with the street. Confirm the facility before editing.',{},rows)
            elif not best['parent']:
                if amounts(row) is None:
                    add('hold',s,row,'Billing amounts need verification. Do not move this account.',{},rows)
                    continue
                proof = corroboration or 'The facility name, street and city match the website.'
                if needs_chow(row):
                    if not s['care_offerings'] or s['care_offerings'][0] not in CARE:
                        add('hold',s,row,'Confirm the CRM care category before creating a successor.',{},rows)
                        continue
                    add('chow',s,row,proof+' Both billing amounts are positive. Create the successor under Bellhaven. '
                        'On the old account, change only the link to the new account.',new_account(s,parent),rows)
                else:
                    patch['parent_id'] = parent
                    why = 'Outstanding AR is zero.' if amounts(row)[1]==0 else 'Lifetime revenue is zero.'
                    add('move',s,row,proof+' '+why+' Reuse the existing account.',patch,rows)
            elif patch:
                add('rename' if 'name' in patch else 'zip',s,row,
                    corroboration or 'The name, street and city match. The CRM ZIP differs from the website.',patch,rows)
            else:
                classified[key] = 'Matched'
            continue

        named = [c for c in live if c['name'] and c['city'] and c['postal']]
        if len(named)==1 and named[0]['parent'] and re.match(r'p\.?\s*o\.?\s+box\b',named[0]['row']['billing_street'],re.I):
            r = named[0]['row']
            match = ' The phone matches.' if same_phone(s,r) else ''
            add('mail',s,r,'The CRM contains a mailing box and the website lists a physical address.'+match+
                ' A separate billing address can be valid. Flag only if follow-up is warranted.',
                dict(status='Needs Review',note='Verify mailing address with billing. Public facility street differs.'),rows)
        elif any(c['name'] or c['location'] or same_phone(s,c['row']) for c in opts):
            linked = [c for c in opts if (c['name'] or c['location']) and c['parent'] and c['row']['status']=='Needs Review']
            if linked:
                classified[key]='Already flagged'
            else:
                add('hold',s,None,'Potential mailing address, inactive record or conflicting identity. Research before creating.',{},rows)
        else:
            why = 'No account matches the facility at this location.'
            if rows:
                why += ' The nearby candidate has a different street and name.'
            elsewhere = [r for r in accounts if normalized(r['name'])==normalized(s['name']) and r['billing_state']!=s['state']]
            if elsewhere:
                why += ' The identically named account is in another state.'
            if not s['care_offerings'] or s['care_offerings'][0] not in CARE:
                add('hold',s,None,'Confirm the CRM care category before creating this account.',{},rows)
                continue
            add('create',s,None,why+' Create a new Bellhaven child.',new_account(s,parent),rows+elsewhere)

    # Reverse pass: absence alone cannot prove a sale. Never move an account here.
    for r in accounts:
        if (r['parent_id'] != parent or r['account_id'] in used
                or r['chow_current_account'] or r['duplicate_of_account']):
            continue
        if r['status'] == 'Needs Review':
            # Follow-up on an existing ownership flag. No repeat status change.
            peer = address_lead(r, accounts) if sites else None
            if peer:
                line = (f"Cross-check {peer['name']} ({peer['account_id']}). "
                        "A shared billing address alone does not confirm a transfer.")
                add('evidence', None, r,
                    'This facility is missing from the website. Sales needs a specific account to check. '
                    'The shared address is a lead, not proof of a sale.',
                    {'note':line}, [peer])
            continue
        if r['status'] != 'Active':
            continue
        peers = [a for a in accounts if a!=r and a['billing_state']==r['billing_state']
                 and a['billing_city']==r['billing_city'] and street_key(a['billing_street'])==street_key(r['billing_street'])]
        reason = 'Missing from a complete website scan. Keep the parent and billing history. Ask sales to verify ownership.'
        if peers:
            reason += ' Another operator appears at this address. This alone cannot establish a transfer.'
        add('missing',None,r,reason,dict(status='Needs Review',note=OWNERSHIP_NOTE),peers)
    return dict(actions=actions, classification=classified)
