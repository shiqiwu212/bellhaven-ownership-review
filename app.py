"""A private, local-only review workspace."""
import json
import secrets
from flask import Flask, abort, redirect, render_template, request, url_for
from inventory import DATA, INVENTORY, BASE, save_snapshot
from crm import read_accounts, ImportProblem, WriteError, Sandbox
from matching import compare, parent_id, candidate
from proposals import LABELS, phone
from workflow import Review, locked, read_json, augment, verify_workspace

app = Flask(__name__)
app.config.update(TRUSTED_HOSTS=['127.0.0.1', 'localhost'], MAX_CONTENT_LENGTH=4096)
form_key = secrets.token_urlsafe(24)
accounts_file = DATA / 'accounts.json'
active_token = None
review = Review()


@app.before_request
def local_form_only():
    if request.method == 'POST':
        if request.headers.get('Origin', request.host_url.rstrip('/')) != request.host_url.rstrip('/'):
            abort(403, 'The page origin could not be verified. Reopen the local directory and retry.')
        if request.form.get('form_key') != form_key:
            abort(403, 'Refresh the page before continuing.')


@app.after_request
def protect(response):
    response.headers['Cache-Control'] = 'no-store'
    # Browser form POSTs need their own Origin. Never send referrers off-site.
    response.headers['Referrer-Policy'] = 'same-origin'
    response.headers['Content-Security-Policy'] = "default-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    return response


@app.get('/')
def index(error=None):
    inventory = json.loads(INVENTORY.read_text(encoding='utf-8'))
    rows = sorted(inventory['locations'], key=lambda r: (r['listed_on'] != ['Homepage'],r['name']))
    count = len(json.loads(accounts_file.read_text())['accounts']) if accounts_file.exists() else None
    return render_template('inventory.html', rows=rows, coverage=inventory['coverage'],
                           crm_count=count, key=form_key, error=error, base=BASE,
                           states=len(set(row['state'] for row in rows)), connected=bool(active_token))


@app.post('/connect')
def connect():
    global active_token
    token = request.form.get('token', '').strip()
    try:
        with locked():
            snapshot = read_accounts(token)
            if accounts_file.exists():
                verify_workspace(read_json(accounts_file),snapshot)
            augment(snapshot,token,read_json(INVENTORY)['locations'])
            save_snapshot(accounts_file, snapshot)
    except (ImportProblem, WriteError, ValueError) as error:
        return index(str(error)), 400
    active_token = token  # Only in this process. Never put it in HTML, URLs, output files or logs.
    return redirect('/review' if request.form.get('review') else '/', code=303)


@app.get('/compare')
def comparison():
    if not accounts_file.exists():
        return redirect('/')
    locations = json.loads(INVENTORY.read_text(encoding='utf-8'))['locations']
    accounts = json.loads(accounts_file.read_text(encoding='utf-8'))['accounts']
    current = request.args.get('facility', locations[0]['source_url'].rsplit('/', 1)[-1])
    slugs = [row['source_url'].rsplit('/', 1)[-1] for row in locations]
    if current not in slugs:
        abort(404)
    i = slugs.index(current)
    case = compare(locations[i], accounts, parent_id(accounts))
    return render_template('compare.html', case=case, current=current, source_count=len(accounts),
                           options=list(zip(slugs, locations)), number=i+1, total=len(slugs),
                           previous=slugs[i-1], following=slugs[(i+1) % len(slugs)],
                           related=next((p['id'] for p in review.queue()['pending']
                                         if p['site'] and p['site']['source_url']==locations[i]['source_url']),None))


@app.get('/review')
def queue_view(error=None):
    if not accounts_file.exists():
        return redirect('/')
    data = review.queue()
    order = list(LABELS)
    pending = sorted(data['pending'], key=lambda x:(order.index(x['kind']),x['city']))
    history = data['history']
    selected = request.args.get('item')
    chosen = next((p for p in pending if p['id']==selected),None)
    displayed = next((e for e in history if e['proposal']['id']==selected),None)
    if displayed:
        chosen = displayed['proposal']
    if not chosen and pending:
        chosen = pending[0]
    # Optional local review notes are scoped to the exact evidence on screen.
    draft = ''
    drafts_path = review.root / 'drafts.json'
    if chosen and not displayed and drafts_path.exists():
        record = read_json(drafts_path).get(chosen['id'], {})
        if record.get('version') == chosen['version']:
            draft = record.get('text', '')[:300]
    comparisons = []
    if chosen and chosen['site'] and chosen['account']:
        site, row = chosen['site'], chosen['account']
        evidence = candidate(site, row, chosen['parent'])
        if evidence:
            comparisons = [(k.title(),evidence[k]) for k in ('name','street','city','postal','parent')]
            comparisons[3] = ('ZIP', evidence['postal'])
            if phone(site.get('phone')) and phone(row.get('phone')):
                comparisons.insert(4, ('Phone',phone(site['phone']) == phone(row['phone'])))
    return render_template('queue.html',pending=pending,history=history,item=chosen,comparisons=comparisons,
        entry=displayed,connected=bool(active_token),key=form_key,error=error,draft=draft,
        checking=any(e['status']=='Checking' for e in history),
        snapshot=data['snapshot'], total=len(data['classification']),
        matched=sum(v=='Matched' for v in data['classification'].values()),
        base=BASE, waiting=sum(p['kind']=='hold' for p in pending))


@app.post('/decision/<uid>')
def decision(uid):
    try:
        client = Sandbox(active_token) if active_token else None
        if request.form.get('decision')=='reconcile':
            review.reconcile(uid,client)
        else:
            review.decide(uid,request.form.get('version'),request.form.get('decision'),
                          client,request.form.get('reason',''))
    except (ImportProblem, WriteError, ValueError) as e:
        return queue_view(str(e)),409
    return redirect(url_for('queue_view',item=uid),code=303)


@app.post('/refresh')
def refresh_accounts():
    if not active_token:
        return redirect('/review',code=303)
    try:
        with locked():
            fresh = read_accounts(active_token)
            verify_workspace(read_json(accounts_file),fresh)
            augment(fresh,active_token,read_json(INVENTORY)['locations'])
            save_snapshot(accounts_file,fresh)
    except (ImportProblem,WriteError,ValueError) as e:
        return queue_view(str(e)),409
    return redirect('/review',code=303)


@app.post('/disconnect')
def disconnect():
    global active_token
    active_token = None
    return redirect('/review',code=303)


if __name__ == '__main__':
    app.run(host='127.0.0.1', port=5167, debug=False, threaded=False)
