"""Single-workspace approval ledger and read-back checks for the sandbox."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import json
import fcntl

from inventory import DATA, INVENTORY, save_snapshot
from proposals import build, needs_chow
from crm import ImportProblem, WriteError, read_accounts, contact_matches


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def now():
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def locked(root=DATA):
    """Serialize cron, refreshes and double-clicks. Lock releases on process exit."""
    root.mkdir(exist_ok=True, parents=True)
    with (root/'review.lock').open('a') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise WriteError('Another review or refresh is running. Reload in a moment.') from None
        yield


def augment(snapshot, token, sites):
    evidence, complete = contact_matches(token, sites, snapshot['accounts'])
    snapshot.update(contacts=evidence, contacts_checked=complete)
    return snapshot


def verify_workspace(previous, current):
    # Never apply a review history to a different set of accounts.
    before = {r['account_id'] for r in previous['accounts']}
    after = {r['account_id'] for r in current['accounts']}
    if before and not before.issubset(after):
        raise WriteError('CRM IDs changed or the import is incomplete. Check the workspace.')


def proposals_for(sites, snapshot):
    return build(sites, snapshot['accounts'], snapshot.get('contacts'))


def record_ok(row, fields):
    return all(row.get(k)==v for k,v in fields.items())


def by_id(snapshot, account_id):
    rows = [r for r in snapshot['accounts'] if r['account_id']==account_id]
    if len(rows)!=1:
        raise WriteError('Record identity changed. Stop and check the CRM.')
    return rows[0]


def verify_old(old, fresh, changed):
    if not record_ok(fresh, changed):
        raise WriteError('Could not verify the requested fields in the CRM.')
    ignore = set(changed) | {'updated_at','parent_name'}
    if not record_ok(fresh, {k:v for k,v in old.items() if k not in ignore}):
        raise WriteError('Other fields changed. Check the CRM before continuing.')


class Review:
    """Read-only planning and explicit human decisions share a small local journal."""
    def __init__(self, root=DATA):
        self.root = root
        self.file = root/'decisions.json'
        self.crm = root/'accounts.json'
        self.inventory = root/'locations.json'

    def journal(self):
        return read_json(self.file) if self.file.exists() else {}

    def queue(self):
        sites = read_json(self.inventory)['locations']
        snapshot = read_json(self.crm)
        result = proposals_for(sites,snapshot)
        history = self.journal()
        result['pending'] = [p for p in result['actions'] if p['id'] not in history]
        result['history'] = sorted(history.values(), key=lambda e:e['time'],reverse=True)
        result['snapshot'] = snapshot
        return result

    def lookup(self, uid, version):
        found = next((p for p in self.queue()['pending'] if p['id']==uid),None)
        if not found or found['version']!=version:
            raise WriteError('This suggestion changed or was already decided. Reload the queue.')
        return found

    def decide(self, uid, version, decision, client=None, reason=''):
        with locked(self.root):
            proposal = self.lookup(uid, version)
            if decision not in ('approve','reject'):
                raise WriteError('Choose a review action.')
            if decision=='approve' and (not client or not proposal['fields']):
                raise WriteError('Connect to the sandbox and resolve uncertain identities first.')
            journal = self.journal()
            if any(e['status']=='Checking' for e in journal.values()):
                raise WriteError('Reconcile the open write in History first.')
            if decision=='approve':
                # A new candidate, changed billing field or edit invalidates the displayed plan.
                saved = read_json(self.crm)
                live = client.read()
                verify_workspace(saved,live)
                live.update(contacts=saved.get('contacts',{}),contacts_checked=saved.get('contacts_checked',False))
                fresh = proposals_for(read_json(self.inventory)['locations'],live)['actions']
                if not any(p['id']==uid and p['version']==version for p in fresh):
                    raise WriteError('CRM evidence changed. Refresh before deciding.')
            entry = dict(proposal=proposal,time=now(),status='Rejected' if decision=='reject' else 'Checking',
                         reason=reason.strip()[:300],stage='approved' if decision=='approve' else 'no write')
            journal[uid] = entry
            save_snapshot(self.file,journal)
            if decision=='approve':
                self._execute(journal, uid, client, live)
            return journal[uid]

    def reconcile(self, uid, client):
        """Resume a previously approved operation. Never replay an uncertain create."""
        with locked(self.root):
            journal = self.journal()
            if not client or uid not in journal or journal[uid]['status']!='Checking':
                raise WriteError('No approved operation to verify.')
            live = client.read()
            saved = read_json(self.crm)
            verify_workspace(saved,live)
            live.update(contacts=saved.get('contacts',{}),contacts_checked=saved.get('contacts_checked',False))
            self._execute(journal, uid, client, live)
            return journal[uid]

    def _execute(self, journal, uid, client, live):
        entry = journal[uid]
        item = entry['proposal']
        fields, old = item['fields'],item['account']

        def stage(label):
            entry['stage'] = label
            save_snapshot(self.file, journal)

        def refresh():
            nonlocal live
            fresh = client.read()
            verify_workspace(live,fresh)
            fresh.update(contacts=live.get('contacts',{}),contacts_checked=live.get('contacts_checked',False))
            live = fresh

        if item['kind'] in ('create','chow'):
            if old and not needs_chow(old):
                raise WriteError('Billing history no longer justifies a successor.')
            # A transaction marker links a newly created row to this one approval.
            def created():
                return [r for r in live['accounts'] if r.get('note')==fields['note']]
            if not created() and entry['stage']=='approved':
                if old and old!=by_id(live,old['account_id']):
                    raise WriteError('Source account changed. Stop.')
                recheck=proposals_for(read_json(self.inventory)['locations'],live)['actions']
                if not any(p['id']==uid and p['version']==item['version'] for p in recheck):
                    raise WriteError('Source evidence changed. Stop.')
                stage('creation requested')
                client.create(fields)
                refresh()
            added = created()
            if len(added)!=1 or not record_ok(added[0],fields):
                raise WriteError('New account not uniquely verified. Check the CRM. No automatic second create.')
            new_id = added[0]['account_id']
            entry['created_id'] = new_id
            if old:
                if new_id == old['account_id']:
                    raise WriteError('Successor and source must be different accounts.')
                fields = {'chow_current_account':new_id}
                stage('successor verified')
        if old:
            aid = old['account_id']
            row = by_id(live,aid)
            if 'parent_id' in fields and needs_chow(row):
                raise WriteError('Outstanding receivables require a protected transfer.')
            if item['kind']=='duplicate' and by_id(live,fields['duplicate_of_account'])!=item['survivor']:
                raise WriteError('The surviving record changed.')
            if not record_ok(row,fields):
                if old!=row:
                    raise WriteError('Source changed. Check the CRM before proceeding.')
                stage('patch requested')
                client.patch(aid,fields)
                refresh()
            verify_old(old,by_id(live,aid),fields)
        save_snapshot(self.crm,live)
        entry.update(status='Verified',stage='read-back complete',verified_at=now())
        save_snapshot(self.file,journal)
