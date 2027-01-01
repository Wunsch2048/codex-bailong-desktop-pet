"""Private, source-local evidence for quota events. No credential or display data."""
from bisect import bisect_left
from collections import defaultdict, namedtuple
import math

from quota_identity import CLOCK_SLOP

SHORT=5*3600
# A normal live read is due every 120 seconds. Allow one minute for a
# delayed reply; never bridge an offline gap using the current login.
NEAR=180
BALANCE_SLOP=3


def migrate(db):
    # The weekly reading, source-scoped account and Token fingerprint remain
    # in the original tables, including on an older executable after rollback.
    db.execute("""CREATE TABLE IF NOT EXISTS quota_live_evidence(
        owner INTEGER NOT NULL, stamp REAL NOT NULL, login TEXT NOT NULL, plan TEXT NOT NULL,
        short_deadline REAL, short_remaining REAL, PRIMARY KEY(owner,stamp))""")
    db.execute("""CREATE TABLE IF NOT EXISTS quota_event_evidence(
        fingerprint TEXT PRIMARY KEY, stamp REAL NOT NULL, deadline REAL NOT NULL, remaining REAL NOT NULL,
        short_deadline REAL, short_remaining REAL, problem INTEGER NOT NULL DEFAULT 0,
        owner INTEGER, prior REAL, following REAL, basis TEXT NOT NULL DEFAULT 'pending')""")
    db.execute('CREATE INDEX IF NOT EXISTS quota_evidence_time ON quota_event_evidence(stamp,deadline,remaining)')


def short_window(windows, stamp):
    items=[w for w in windows if w.get('name')=='5小时']
    if len(items)!=1:return None,None
    end,value=items[0].get('resetsAt'),items[0].get('remaining')
    if (all(type(v) in (float,int) and math.isfinite(v) for v in (end,value,stamp))
            and 0<stamp<end<=stamp+SHORT+300 and 0<=value<=100):
        return end,value
    return None,None


def reading(windows, stamp, cycle, login):
    """The worker queues this immutable-by-convention copy, never the UI list."""
    deadline,remaining=short_window(windows,stamp)
    if not cycle and deadline is None:return None
    if not cycle:
        plan=next((w.get('plan','') for w in windows if w.get('name')=='5小时'),'')
        cycle=dict(through=stamp,plan=plan,short_only=True)
    return dict(cycle,login=login,short_deadline=deadline,short_remaining=remaining)


def save_live(db,owner,cycle,plan):
    if 'login' not in cycle:return
    db.execute("""INSERT OR IGNORE INTO quota_live_evidence VALUES(?,?,?,?,?,?)""",
               (owner,cycle['through'],cycle['login'],plan,
                cycle.get('short_deadline'),cycle.get('short_remaining')))


def save_event(db,key,stamp,week,windows):
    # A duplicate may fill missing fields. Conflicting copies of one event
    # are permanently ambiguous regardless of file order.
    db.execute("""INSERT INTO quota_event_evidence
        (fingerprint,stamp,deadline,remaining,short_deadline,short_remaining) VALUES(?,?,?,?,?,?)
        ON CONFLICT(fingerprint) DO UPDATE SET
          problem=(problem OR stamp<>excluded.stamp OR deadline<>excluded.deadline
            OR remaining<>excluded.remaining OR (short_deadline IS NOT NULL AND excluded.short_deadline IS NOT NULL
              AND (short_deadline<>excluded.short_deadline OR short_remaining<>excluded.short_remaining))),
          short_deadline=COALESCE(short_deadline,excluded.short_deadline),
          short_remaining=COALESCE(short_remaining,excluded.short_remaining)""",
        (key,stamp,week['resetsAt'],week['remaining'],*short_window(windows,stamp)))


Live=namedtuple('Live','stamp owner login plan end balance short left')


def _close(a,b):
    return a is not None and b is not None and abs(a-b)<=CLOCK_SLOP


def _fixed(stamp,end,left,duration):
    return end is not None and not (left==100 and abs(end-stamp-duration)<=300)


def _floating_span(rows,stamp,end,balance,short,left):
    """A full clock can still advance before the first billable event.

    Only interpolate inside one authenticated login. A single nearby full
    clock or a different login on the other side is not evidence.
    """
    if len(rows)!=2:return False
    a,b=rows
    return bool(a.owner and a.owner==b.owner and a.login and a.login==b.login
        and a.plan==b.plan and a.balance==balance==b.balance==100
        and a.end<=end<=b.end and a.stamp<stamp<b.stamp
        and all(not _fixed(r.stamp,r.end,r.balance,604800) for r in rows)
        and not _fixed(stamp,end,balance,604800)
        and (short is None or all(_close(short,r.short) and abs(left-r.left)<=BALANCE_SLOP for r in rows)))


class Evidence:
    """Resolve at the time of generation, not scan time. Reconsider late evidence."""
    def __init__(self,db,now):
        self.live=[Live(*row) for row in db.execute("""SELECT l.stamp,l.owner,l.login,l.plan,
                s.deadline,s.remaining,l.short_deadline,l.short_remaining
            FROM quota_live_evidence l LEFT JOIN quota_account_samples s
              ON s.owner=l.owner AND s.stamp=l.stamp
            WHERE l.stamp<=? ORDER BY l.stamp,l.owner""",(now,))]
        self.times=[r.stamp for r in self.live]
        self.clocks=defaultdict(set)
        self.latest={}
        self.changes=[]
        for r in self.live:
            if r.owner and r.end and r.login:
                self.latest[r.owner]=r
                self.clocks[r.owner,r.plan].add((r.end,r.short))

    def _distinct(self,owner,candidates,plan,stamp,end,balance,short,left):
        # Even two identical clocks on different logins are not identity.
        # An alternative with an indistinguishable week needs a *known*
        # different five-hour window covering the actual event.
        if len(candidates)==1:return True
        if not (plan and _fixed(stamp,end,balance,604800) and _fixed(stamp,short,left,SHORT)):
            return False
        for other in candidates-{owner}:
            clocks=self.clocks.get((other,plan))
            if not clocks:return False
            same=[s for w,s in clocks if _close(w,end)]
            if not same:continue
            if (any(_close(short,s) for s in same)
                    or not any(s and s-SHORT<=stamp<s for s in same)):
                return False
        return True

    def conflict(self,owner,candidates):
        if len(candidates)==1:return False
        r=self.latest.get(owner)
        return not r or not self._distinct(owner,candidates,r.plan,r.stamp,r.end,r.balance,r.short,r.left)

    def decide(self,stamp,end,balance,plan,short,left,candidates,strict):
        if not candidates:return None,None,None,'pending'
        # Old, single-clock observations have no login evidence. Do not
        # upgrade them to stronger proof, or resolve collisions by proximity.
        if not self.live or (not strict and stamp<self.times[0]):
            if len(candidates)!=1:return None,None,None,'overlap'
            return next(iter(candidates)),None,None,'legacy'
        i=bisect_left(self.times,stamp)
        nearby=[r for r in self.live[max(0,i-1):i+1] if abs(stamp-r.stamp)<=NEAR]
        if (len(candidates)==1 and nearby and nearby[0].owner in candidates and plan==nearby[0].plan
                and _floating_span(nearby,stamp,end,balance,short,left)):
            return nearby[0].owner,nearby[0].stamp,nearby[1].stamp,'full_span'
        valid=[]
        for r in nearby:
            if (r.owner not in candidates or not r.login or r.end is None
                    or (plan and r.plan and r.plan!=plan)):continue
            if not _close(r.end,end):continue
            if short is not None and r.short is not None and not _close(short,r.short):continue
            if len(candidates)>1 and (not _close(short,r.short) or r.plan!=plan):continue
            valid.append(r)
        if not valid:return None,None,None,'unconfirmed'
        a,b=valid[0],valid[-1]
        if a.owner!=b.owner or not self._distinct(a.owner,candidates,plan,stamp,end,balance,short,left):
            return None,None,None,'overlap'
        bracket=len(valid)==2 and a.login==b.login
        if bracket:
            both=all(_close(short,r.short) for r in valid)
            aligned=(b.balance-BALANCE_SLOP<=balance<=a.balance+BALANCE_SLOP and
                (not both or b.left-BALANCE_SLOP<=left<=a.left+BALANCE_SLOP))
            if not aligned:return None,None,None,'balance'
        else:
            # One close observation may corroborate a unique clock pair,
            # but a login change is never interpolation across two sessions.
            close=[r for r in valid if abs(r.balance-balance)<=BALANCE_SLOP and
                   (not _close(short,r.short) or abs(r.left-left)<=BALANCE_SLOP)]
            if not close:return None,None,None,'balance'
            a=b=min(close,key=lambda r:(not _close(short,r.short),abs(r.stamp-stamp)))
            both=_close(short,a.short)
        return (a.owner,a.stamp if a.stamp<=stamp else None,b.stamp if b.stamp>=stamp else None,
                ('dual' if both else 'week')+('_span' if bracket else '_near'))

    def commit(self,db):
        if self.changes:
            db.executemany("""UPDATE quota_event_evidence SET owner=?,prior=?,following=?,basis=?
                WHERE fingerprint=?""",self.changes)
