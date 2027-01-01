"""Locally reviewed pre-ledger history, never an input to live accounting.

The app only verifies receipts. They do not contain a copied Token total,
a credential, or a list of conversations. Any changed event, owner, or
boundary invalidates that one receipt.
"""
import hashlib
import hmac
import json
import math

from quota_identity import valid_key


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS quota_reviewed_periods(
        owner INTEGER NOT NULL, start REAL NOT NULL, through REAL NOT NULL,
        deadline REAL NOT NULL, plan TEXT NOT NULL, seal TEXT NOT NULL,
        low_at REAL, full_at REAL,
        PRIMARY KEY(owner,start))""")


def inspect_period(db, secret, key, owner, start, through, deadline, plan, before,low_at=None,full_at=None):
    """Rebuild the exact observation range. Only the local review tool issues seals."""
    from quota_history import valid_sample
    from quota_ledger import MATCHED_USAGE, RESET_DRIFT
    if not (valid_key(key) and len(secret)==32 and start<through<before
            and valid_sample(through,deadline,0) and deadline-start<=604800+300):
        return None
    if not db.execute('SELECT 1 FROM quota_accounts WHERE id=? AND digest=?',(owner,key)).fetchone():
        return None
    lo,hi=deadline-RESET_DRIFT,deadline+RESET_DRIFT
    if db.execute('SELECT 1 FROM quota_account_samples WHERE deadline BETWEEN ? AND ? LIMIT 1',
                  (lo,hi)).fetchone():
        return None
    args=(lo,hi,start,through,plan)
    readings=db.execute("""SELECT stamp,deadline,remaining,source FROM quota_observations
        WHERE deadline BETWEEN ? AND ? AND stamp BETWEEN ? AND ? AND plan=?
        AND source IN ('log','live') ORDER BY stamp,deadline,remaining,source""",args).fetchall()
    if (len(readings)<2 or readings[0][0]!=start or readings[-1][:2]!=(through,deadline)
            or not all(valid_sample(*r[:3]) for r in readings)
            or any(b[2]>a[2]+3 for a,b in zip(readings,readings[1:]))):
        return None
    events=db.execute("""SELECT u.fingerprint,u.stamp,u.tokens,t.deadline,t.remaining
        FROM quota_observations t """+MATCHED_USAGE+"""
        AND t.deadline BETWEEN ? AND ? AND t.stamp BETWEEN ? AND ? AND t.plan=?
        AND t.source='log' ORDER BY u.stamp,u.fingerprint""",args).fetchall()
    if (not events or len(set(e[0] for e in events))!=len(events)
            or any(not isinstance(e[2],int) or e[2]<0 for e in events)):
        return None
    data=['review-v1',key,owner,float(start),float(through),float(deadline),plan,readings,events]
    if low_at is not None or full_at is not None:
        if not (through<=low_at<full_at<min(before,deadline) and readings[-1][2]<=90):
            return None
        data.extend((float(low_at),float(full_at)))
    seal=hmac.new(secret,json.dumps(data,separators=(',',':'),allow_nan=False).encode(),hashlib.sha256).hexdigest()
    item=dict(id=f'{owner}/archive/review/{start:.6f}',start=start,through=through,
              end=math.nextafter(through,math.inf),reset_at=deadline,remaining=readings[-1][2],
              plan=plan,used=sum(e[2] for e in events),records=len(events),closed=True,
              kind='recovered',recovered=True,reviewed=True,early_rise=False,opening=readings[0][2],
              estimated_total=None,complete=False,eligible=False,change=None)
    if full_at is not None:item['next_rise']=(low_at,full_at)
    return item,seal


def periods(db,secret,key,owner,before,stop):
    """Never infer ownership from a numeric ID, a path or a saved aggregate."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='quota_reviewed_periods'").fetchone():
        return []
    found=[]
    for start,last,end,plan,seal,low_at,full_at in db.execute("""SELECT start,through,deadline,plan,seal,low_at,full_at
            FROM quota_reviewed_periods WHERE owner=? ORDER BY start""",(owner,)):
        if stop():return []
        try:
            if not valid_key(seal) or (found and start<found[-1]['end']):continue
            result=inspect_period(db,secret,key,owner,start,last,end,plan,before,low_at,full_at)
            if result and hmac.compare_digest(seal,result[1]):
                found.append(result[0])
        except (ValueError,TypeError,OverflowError):
            continue
    return found


def merge(automatic,reviewed):
    if not reviewed:return automatic
    combined=list(reviewed)
    for c in automatic:
        if not any(r['start']<c['end'] and c['start']<r['end'] for r in reviewed):
            combined.append(c)
    combined.sort(key=lambda c:c['start'])
    for previous,c in zip(combined,combined[1:]):
        rise=previous.get('next_rise')
        if (rise and c['plan']==previous['plan'] and rise[1]<=c['start']<previous['reset_at']
                and c['reset_at']>previous['reset_at']+1800):
            c.update(early_rise=True,rise_span=rise)
            continue
        if c.get('reviewed') and c['plan']==previous['plan']:
            c['early_rise']=bool(c['start']<previous['reset_at']-120
                and c['reset_at']>previous['reset_at']+1800
                and c['opening']>=98 and c['opening']-previous['remaining']>=10)
    for c in combined:c.pop('next_rise',None)
    return list(reversed(combined))
