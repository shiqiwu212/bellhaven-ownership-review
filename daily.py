"""Daily, read-only reconciliation. No path here accepts or sends approvals."""
import os
from collections import Counter
from inventory import DATA, INVENTORY, refresh, save_snapshot
from workflow import Review, locked, read_json, augment, verify_workspace, proposals_for
from crm import read_accounts


def run():
    token = os.environ.get('BELLHAVEN_TOKEN','').strip()
    if not token:
        raise SystemExit('Set BELLHAVEN_TOKEN locally. No data changed.')
    with locked():
        review = Review()
        if any(e['status']=='Checking' for e in review.journal().values()):
            raise SystemExit('Review an interrupted change first.')
        inventory = refresh(save=False)
        fresh = read_accounts(token)
        if review.crm.exists():
            verify_workspace(read_json(review.crm),fresh)
        augment(fresh, token, inventory['locations'])
        proposals_for(inventory['locations'],fresh)
        save_snapshot(INVENTORY,inventory)
        save_snapshot(review.crm,fresh)
        result=review.queue()
        print('Sites',len(inventory['locations']),'Accounts',len(fresh['accounts']))
        print('Pending',dict(Counter(p['kind'] for p in result['pending'])))


if __name__=='__main__':
    run()
