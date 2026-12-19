# Bellhaven ownership review

A local Python and Flask app that compares Bellhaven's published facilities with CRM accounts across parent companies. Sales Operations can check evidence side by side, inspect the exact fields that would change and approve or reject each proposal. Only an approval can write to the CRM.

### Where to start

| Question | Implementation |
| --- | --- |
| Which facilities did the website list? | [Directory and homepage discovery](inventory.py) |
| Do these records describe the same facility? | [Candidate matching](matching.py) and [decision rules](proposals.py) |
| What would an approval change? | [Review screen](templates/queue.html), [approval workflow](workflow.py) and [CRM client](crm.py) |
| How does the next run avoid repeating work? | [Daily refresh](daily.py), [schedule](crontab.example) and [offline tests](tests) |

For example, a shared address may identify a useful lead for Sales. If the website no longer lists a facility, the reviewer can flag it for follow-up while keeping its current parent and billing history intact.

## Run locally

Use Python 3.9+ on macOS or Linux. Python 3.11+ with OpenSSL is recommended. The application uses a Unix file lock and listens only on 127.0.0.1. Run from the repository root.

**Set up and test.** The 40 tests use offline fixtures. They require no CRM credentials.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests
```

**Launch the review app.** The initial inventory needs access to the exercise website. Reviewing CRM accounts requires a personal assessment token.

```sh
.venv/bin/python inventory.py
.venv/bin/python app.py
```

1. Open [the directory](http://127.0.0.1:5167/). Check coverage and follow a facility link to inspect its source.
2. Paste your own assessment token into **Import accounts**. The import only reads. After a restart the last snapshot is available, and **Connect CRM** in the queue restores access.
3. Open **Review queue** and pick a city. Compare the website, CRM record, billing amounts and proposed fields. **Compare candidates** shows alternatives. Research cases have no approval button.
4. Add an optional decision note. **Reject** records a local decision. **Approve** writes the displayed change to the assessment CRM after checking account data again. An approval can make a real change in your sandbox.
5. Check **History** and independently verify the account in the assessment's CRM viewer. Refresh the CRM to see the remaining queue. Disconnect after use.

Keep the local `data/` directory private. Use a separate application directory for each workspace. This is a single-user review tool.

## How a review is built

- **Coverage.** `inventory.py` follows directory pagination and homepage announcements, deduplicates by facility URL, and checks published counts when present. Each record carries the source URL, name, street, city, state, ZIP and all care offerings. A failed page or inconsistent count stops the scan. The initial scan found 34 facilities across three directory pages and one additional facility on the homepage.
- **Identity.** `crm.py` reads all pages across parents. `matching.py` standardizes whole street tokens, directions and selected name variants while keeping house and suite numbers. A shared city or ZIP generates a candidate. A matching street plus locality and name carries more weight. Phone and administrator agreement help distinguish shared addresses. The optional contacts lookup keeps matching administrator evidence only. Missing or conflicting evidence can require research.
- **Action.** `proposals.py` separately evaluates identity, ownership and billing. It can suggest a parent correction, new child, name or ZIP correction, duplicate link, protected transfer or review flag. A new child uses the first mapped care offering as the CRM category and preserves the full list in its note. A reverse scan flags unlisted Bellhaven children for follow-up without inferring a sale. A mailing box may be valid for billing.
- **Billing.** When the parent must change and both lifetime revenue and outstanding AR are positive, create a new Bellhaven account, verify its ID and change only `chow_current_account` on the old account. Otherwise a verified match can change parent in place. Unusable billing amounts block the transfer. A duplicate is linked to the survivor and marked inactive only under a strict evidence and zero-balance rule. There is no merge or delete operation.
- **Repeat runs.** `workflow.py` saves each decision in `data/decisions.json` using an ID derived from the parent, site, action, source account and proposed fields. Decided suggestions stay out of the queue across restarts. A separate evidence fingerprint blocks stale approvals. The journal and account snapshot are private local state. Preserve both between runs.
- **Interrupted writes.** An in-progress entry blocks additional decisions. In History, inspect the CRM before selecting **Verify & resume approved action**. Creation uses a unique note marker, so reconciliation can find a successful create after a lost response. If creation cannot be confirmed, it stops without resending the POST. Resolve any uncertain state manually before continuing.

## Daily refresh

`daily.py` reads both sources, checks coverage and recalculates the queue. It never calls the write methods. Supply `BELLHAVEN_TOKEN` privately to the process. The example in `crontab.example` runs at 06:15 local time after the operator configures the paths and a private environment file outside the repository. No scheduled task is installed by this package.

Run the following twice with the same inputs and persistent data directory to check repeatability.

```sh
.venv/bin/python daily.py
.venv/bin/python daily.py
```

## Limits and next steps

A matching address can host multiple businesses. Confirm conflicting names, phones and operators before approving, especially if contact evidence is unavailable. A missing website entry alone cannot establish who bought a facility. The current preflight refreshes accounts and uses contact evidence from the latest import. Refresh the CRM before reviewing changes that depend on contact identity. For a shared deployment, add authenticated reviewer identities, a transactional decision store and a separate escalation queue for unresolved billing or ownership conflicts.

AI assistance was used for implementation, rule design, debugging and drafting tests. The matching rules are deterministic and inspectable. A human makes each CRM decision.

## Sales follow-up for flagged accounts

When an unlisted Bellhaven facility is already marked Needs Review with an ownership warning, the reviewer may still need the specific lead behind that warning. This follow-up requires one active, unlinked facility with a different known parent and the same full billing address, including unit and ZIP. It proposes appending the other account's name and ID to the CRM note while retaining the full prior text. The relationship, status and financial fields stay untouched. A shared address does not establish a sale or duplicate. The original flag and this cross-reference are separate decisions. The address evidence is rechecked before a write. An existing reference, an ambiguous address or a previous rejection suppresses the suggestion.

The Proposed change panel shows the actual CRM fields. The editable Decision note is separate and only goes into the local journal. For preparatory notes, an optional private data/drafts.json maps each proposal ID to its version and text. A changed evidence version invalidates the draft. No drafts or review history are distributed.
