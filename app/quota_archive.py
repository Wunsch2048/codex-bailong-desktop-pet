"""Display-only recovery for older personal quota windows.

Old ledgers had no signed account column. Never relabel a whole conversation
or a saved mixed snapshot. Corroborate closed windows and a possible prior
stage of the first signed window separately. Keep this evidence out of live
balances and comparisons.
"""
from collections import defaultdict
from contextlib import closing, contextmanager
from datetime import date
import json
import math
from pathlib import Path
import sqlite3

from quota_identity import _digest, valid_key
from quota_ledger import RESET_DRIFT, MATCHED_USAGE

PERSONAL = frozenset(('free', 'go', 'plus', 'pro', 'prolite', 'proheavy'))
WEEK = 7 * 86400
LIVE_GRACE = 150


@contextmanager
def _reader(path):
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=.12)) as db:
        db.execute('PRAGMA query_only=ON')
        yield db


def _seconds(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0:
        return value / 1000 if value > 1e11 else value
    return 0


def _events(db, thread, first, last):
    # A legacy token timestamp can only be used as evidence when both sides
    # are unique. Also reject an explicitly contradictory newer fingerprint.
    return db.execute("""SELECT q.stamp,q.deadline,q.remaining,q.plan
        FROM usage u JOIN quota_observations q ON q.stamp=u.stamp AND q.source='log'
        LEFT JOIN quota_event_links e ON e.fingerprint=u.fingerprint
        WHERE u.stamp BETWEEN ? AND ? AND u.session=? AND u.tokens>0
          AND NOT EXISTS(SELECT 1 FROM usage x WHERE x.stamp=u.stamp AND x.fingerprint<>u.fingerprint)
          AND (SELECT count(*) FROM quota_observations x WHERE x.stamp=q.stamp AND x.source='log')=1
          AND (e.fingerprint IS NULL OR (e.stamp=q.stamp AND e.deadline=q.deadline
               AND (e.plan='' OR e.plan=q.plan))) ORDER BY u.stamp""", (first,last,thread)).fetchall()


def _observed(db, start, end):
    return db.execute("""SELECT stamp,deadline,remaining,plan FROM quota_observations
        WHERE stamp BETWEEN ? AND ? AND source='live' ORDER BY stamp""", (start,end)).fetchall()


def _thread_windows(db, home, before, stop):
    state, turns = home/'state_5.sqlite', home/'thread_history_1.sqlite'
    if not state.is_file() or not turns.is_file():
        return
    with _reader(state) as index, _reader(turns) as firsts:
        # A subagent inherits context, which may have changed accounts. A
        # reopened, forked or imported thread is not proof of the current member.
        threads = index.execute("""SELECT id,creator_account_id,creator_user_id,
            COALESCE(created_at_ms,created_at) FROM threads
            WHERE source IN ('vscode','cli') AND model_provider='openai'
            AND creator_account_id IS NOT NULL AND creator_user_id IS NOT NULL
            AND created_at<? ORDER BY created_at DESC LIMIT 4096""", (before,))
        for thread, account, user, created in threads:
            if stop():return
            created = _seconds(created)
            if not (created and isinstance(user,str) and user.strip() and isinstance(thread,str) and thread):
                continue
            turn = firsts.execute("""SELECT started_at,completed_at FROM thread_turns
                WHERE thread_id=? ORDER BY rollout_ordinal LIMIT 1""",(thread,)).fetchone()
            if not turn:continue
            started, ended = map(_seconds, turn)
            if not (-1 <= started-created <= 45 and started < ended):continue
            cutoff=math.nextafter(before,-math.inf)
            events = _events(db,thread,started,min(ended,created+60,cutoff))
            if not events:continue
            t,deadline,remaining,plan = events[0]
            if plan not in PERSONAL or t>=before:continue
            # A different plan after the cutoff cannot erase evidence for a
            # competing creator in the previous stage.
            witnesses = _observed(db,created-LIVE_GRACE,min(t+LIVE_GRACE,cutoff))
            if not witnesses or not (witnesses[0][0] <= created and witnesses[-1][0] >= t):continue
            # Matching reset alone is insufficient even when both plans match.
            if all(p==plan and abs(d-deadline)<=RESET_DRIFT and abs(r-remaining)<=3
                   for _,d,r,p in witnesses+events):
                yield account, user, deadline, plan


def _reset_windows(db, home, before, stop):
    path=home/'.codex-global-state.sqlite'
    if not path.is_file():return
    with _reader(path) as settings:
        rows=settings.execute("""SELECT value FROM settings
            WHERE key='codex-rate-limit-reset-history' AND length(value)<=1048576 LIMIT 32""").fetchall()
    for (raw,) in rows:
        try:entries=json.loads(raw)
        except (ValueError,TypeError,RecursionError):continue
        if not isinstance(entries,list):continue
        for entry in entries[:1024]:
            if stop():return
            if not isinstance(entry,dict):continue
            account,thread,turn=(entry.get(k) for k in ('accountId','conversationId','turnId'))
            t=_seconds(entry.get('occurredAtMs'))
            if not all(isinstance(s,str) and 0<len(s)<=512 for s in (account,thread,turn)):continue
            if not t or t>=before:continue
            live=_observed(db,t-LIVE_GRACE,t+LIVE_GRACE)
            prior=[r for r in live if r[0]<t]
            after=[r for r in live if r[0]>t]
            if not prior or not after:continue
            _,old,low,plan=prior[-1]
            _,new,high,later=after[0]
            if (plan not in PERSONAL or later!=plan or low>1 or high<98
                    or new-old<1800 or abs(new-t-WEEK)>RESET_DRIFT):continue
            if any(p!=plan or abs(d-old)>RESET_DRIFT for _,d,_,p in prior):continue
            if any(p!=plan or abs(d-new)>RESET_DRIFT for _,d,_,p in after):continue
            logs=_events(db,thread,t-120,t+120)
            if not (any(a<t and r<=1 and abs(d-old)<=RESET_DRIFT for a,d,r,_ in logs) and
                    any(a>t and r>=97 and abs(d-new)<=RESET_DRIFT for a,d,r,_ in logs)):continue
            if any(p!=plan or min(abs(d-new),abs(d-old))>RESET_DRIFT for _,d,_,p in logs):continue
            for d in (old,new):yield account,None,d,plan


def _claims(db,home,secret,before,stop):
    from codex_connection import source_identity
    source=source_identity(home)
    owners=defaultdict(set)
    members=defaultdict(set)
    for reader in (_thread_windows,_reset_windows):
        for raw,user,end,plan in reader(db,home,before,stop):
            key=_digest(raw,source,secret)
            if not key:continue
            owners[end,plan].add(key)
            if user:members[key].add(user)
    return owners,members


def _confirmed(db,home,secret,active,before,stop,*,claims=None):
    owners,members=claims or _claims(db,home,secret,before,stop)
    if len(members[active])>1:return []
    candidates=[]
    for (end,plan),ids in sorted(owners.items()):
        if stop():return []
        if ids!={active}:continue
        if end+RESET_DRIFT>=before:
            # An early refill can close a window long before its original
            # deadline. Require a later window for this owner, and no use of
            # this clock beyond the cutoff, even in a different conversation.
            if (end+2*RESET_DRIFT>=before+WEEK or
                db.execute('SELECT 1 FROM quota_account_samples WHERE deadline BETWEEN ? AND ? LIMIT 1',
                           (end-RESET_DRIFT,end+RESET_DRIFT)).fetchone() or
                db.execute("""SELECT 1 FROM quota_observations
                    WHERE deadline BETWEEN ? AND ? AND stamp>=? LIMIT 1""",
                    (end-RESET_DRIFT,end+RESET_DRIFT,before)).fetchone()):continue
        if any(other!={active} and abs(t-end)<=2*RESET_DRIFT for (t,_),other in owners.items()):continue
        if any(abs(t-end)<=2*RESET_DRIFT and p!=plan for t,p in owners):continue
        if not candidates or end-candidates[-1][0]>2*RESET_DRIFT:
            candidates.append((end,plan))
    return candidates


def _plus_before_upgrade(db,home,secret,active,anchor,claims):
    """Recognize a one-way change on an already running weekly clock.

    Only the *display* may use the pre-ledger stage. The exact locked second,
    a change in the balance, and independently corroborated observations of
    both plans are required. The looser clock tolerance is for vetoes only.
    """
    from quota_history import valid_sample
    from codex_connection import source_identity
    deadline,plan,changed,signed=anchor
    if not deadline-WEEK<changed<signed or plan not in ('pro','prolite','proheavy'):return False
    owners,members=claims
    if len(members[active])>1 or any(abs(t-deadline)<=2*RESET_DRIFT and ids!={active}
                                    for (t,_),ids in owners.items()):return False
    state=Path(home)/'state_5.sqlite'
    if not state.is_file():return False
    stages={'plus':[],plan:[]}
    # A later plan change on the same clock is handled by the signed
    # ledger. It cannot change evidence from before account tracking.
    for stamp,end,remaining,source,label in db.execute("""SELECT stamp,deadline,remaining,source,plan
            FROM quota_observations WHERE deadline BETWEEN ? AND ? AND stamp<? AND source IN ('live','log')
            ORDER BY stamp""",(deadline-RESET_DRIFT,deadline+RESET_DRIFT,signed)):
        if not valid_sample(stamp,end,remaining):return False
        if remaining==100 and abs(end-stamp-WEEK)<=300:continue
        if label!=('plus' if stamp<changed else plan) or abs(end-deadline)>1:return False
        # A rounded second is common, but cannot be a witness for the join.
        if end!=deadline:continue
        stages[label].append((stamp,remaining,source))
    for rows in stages.values():
        live=[(t,n) for t,n,src in rows if src=='live']
        if len(live)<2 or live[0][0]>=live[-1][0]:return False
        if any(b[1]>a[1]+3 for a,b in zip(rows,rows[1:])):return False
    old,new=stages['plus'],stages[plan]
    if new[0][0]!=changed or not old[-1][1]<new[0][1]<100:return False
    # One conversation must have positive, unambiguously matched events
    # corroborated by the desktop on BOTH sides of that same locked clock.
    # Its creator must agree with the signed personal identity too. A
    # switched account can continue writing to someone else's conversation.
    threads=db.execute("""SELECT u.session,MIN(t.stamp) FROM quota_observations t """+MATCHED_USAGE+"""
        AND t.deadline=? AND t.source='log' AND t.remaining<100 AND t.stamp<?
        AND u.tokens>0 AND u.session<>'' AND t.plan IN ('plus',?)
        AND EXISTS(SELECT 1 FROM quota_observations x WHERE x.source='live'
            AND x.stamp BETWEEN t.stamp-? AND t.stamp+? AND x.stamp<?
            AND x.deadline=t.deadline AND x.plan=t.plan AND abs(x.remaining-t.remaining)<=3)
        GROUP BY u.session HAVING COUNT(DISTINCT t.plan)=2""",
        (deadline,signed,plan,LIVE_GRACE,LIVE_GRACE,signed))
    with _reader(state) as index:
        for thread,first in threads:
            row=index.execute("""SELECT creator_account_id,creator_user_id FROM threads
                WHERE id=? AND source IN ('vscode','cli') AND model_provider='openai'
                AND created_at<=?""",(thread,first)).fetchone()
            if not row or _digest(row[0],source_identity(home),secret)!=active:continue
            member=row[1]
            if isinstance(member,str) and member.strip() and (not members[active] or member in members[active]):
                return True
    return False


def _closed_periods(db,confirmed,before,stop,owner):
    from quota_history import valid_sample
    periods=[]
    for end,plan in confirmed:
        if stop():return []
        rows=db.execute("""SELECT stamp,deadline,remaining,source,plan,NULL,'' FROM quota_observations
            WHERE deadline BETWEEN ? AND ? AND stamp<? AND source IN ('live','log')
            ORDER BY stamp,source""",(end-RESET_DRIFT,end+RESET_DRIFT,before)).fetchall()
        # A different plan reported days later is a separate observation.
        # Never stretch a period across interleaved plans or a refill.
        samples=[r for r in rows if r[4]==plan and valid_sample(*r[:3])]
        if len(samples)<2 or samples[0][0]>=samples[-1][0]:continue
        first,last=samples[0],samples[-1]
        if any(p and p!=plan and first[0]<=s<=last[0] for s,_,_,_,p,*_ in rows):continue
        if periods and first[0]<periods[-1]['end']:continue
        if any(b[2]>a[2]+3 for a,b in zip(samples,samples[1:])):continue
        # Aggregate directly from the indexed observations. No private copy of
        # the historical usage table and no alteration of the live temp view.
        used,count=db.execute("""SELECT COALESCE(SUM(tokens),0),COUNT(*) FROM (
            SELECT DISTINCT u.rowid,u.tokens FROM quota_observations t """+MATCHED_USAGE+"""
            AND t.source='log' AND t.plan=? AND t.deadline BETWEEN ? AND ?
            AND t.stamp BETWEEN ? AND ? AND t.stamp>0 AND t.stamp<t.deadline
            AND t.deadline<=t.stamp+604800+300 AND t.remaining BETWEEN 0 AND 100)""",
            (plan,end-RESET_DRIFT,end+RESET_DRIFT,first[0],last[0])).fetchone()
        if not used:continue
        # Show the measured interval, not a fictional continuous week. Closed
        # intervals are exclusive at the end, including the last actual event.
        previous=periods[-1] if periods else None
        # Only describe an observed early rise. Neither sample timestamp
        # proves when it happened or whether a reset card was involved.
        rise=bool(previous and previous['plan']==plan and first[0]<previous['reset_at']-120
                  and end>previous['reset_at']+1800 and first[2]>=98
                  and first[2]-previous['remaining']>=10)
        periods.append(dict(id=f'{owner}/archive/{int(end)}',start=first[0],closed=True,early_rise=rise,
                            end=math.nextafter(last[0],math.inf),plan=plan,
                            kind='recovered',recovered=True,used=used,records=count,
                            through=last[0],reset_at=last[1],remaining=last[2],
                            estimated_total=None,complete=False,eligible=False,change=None))
    return list(reversed(periods))


def _scope(history):
    owner=history.get('active')
    if not owner or not history.get('cycles') or history.get('conflict'):return
    owners=[a for a in history.get('accounts',()) if a['id']==owner]
    if len(owners)!=1:return
    row=owners[0]
    key=getattr(row,'identity','')
    if valid_key(key) and row.get('plan') in PERSONAL and not row.get('conflict'):
        return key,owner,history['cycles'][-1]['start'],getattr(row,'archive_anchor',None)


def cached_periods(history,now,cache):
    """No disk access in the normal refresh path. None means a cache miss."""
    scope=_scope(history)
    if not scope:return []
    cached=cache.get('archive',{}).get(scope[1])
    # A verified nonempty prefix lives until the day rolls over or an old
    # observation changes. Only retry an empty search during the same day.
    if cached and cached[0]==scope and now>=cached[1] and (cached[2] or now-cached[1]<1800):
        if history.get('partial') or history.get('pending') or date.fromtimestamp(now)==date.fromtimestamp(cached[1]):
            return cached[2]


def _during_lock(error,history,cache,stop):
    """Only a day-boundary retry can still have a verified, unchanged entry."""
    code=(getattr(error,'sqlite_errorcode',0) or 0)&255
    if stop() or code not in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):return []
    scope=_scope(history)
    previous=scope and cache.get('archive',{}).get(scope[1])
    return previous[2] if previous and previous[0]==scope else []


def read_archive(path,home,history,now,cache,stop):
    """Use a separate read-only snapshot, outside the index transaction."""
    from codex_connection import is_wsl_source
    if stop() or history.get('pending') or history.get('partial') or is_wsl_source(home):return []
    if cached_periods(history,now,cache) is not None:return []
    try:
        with _reader(path) as db:
            db.execute('PRAGMA cache_size=-12288')
            db.execute('PRAGMA temp_store=MEMORY')
            db.set_progress_handler(stop,4000)
            db.execute('BEGIN')
            return recover(db,home,path.parent,history,now,cache,stop)
    except (OSError,ValueError,sqlite3.Error) as error:
        return _during_lock(error,history,cache,stop)


def recover(db,home,directory,history,now,cache,stop=lambda:False):
    """Do not attribute any old period that overlaps the signed ledger."""
    from codex_connection import is_wsl_source
    if stop() or is_wsl_source(home):return []
    current=cached_periods(history,now,cache)
    if current is not None:return current
    if history.get('pending') or history.get('partial'):return []
    key_tag=_scope(history)
    key,owner,start,anchor=key_tag
    from quota_reviewed import periods,merge
    reviewed=[]
    try:
        signed=db.execute('SELECT digest FROM quota_accounts WHERE id=?',(owner,)).fetchone()
        if not signed or signed[0]!=key:return []
        stamp=db.execute('SELECT MIN(stamp) FROM quota_account_samples').fetchone()[0]
        if not stamp:return []
        before=min(stamp,start)
        # Do not generate a missing local secret, attach private Codex databases,
        # read credentials, or persist the original account/thread identifiers.
        with (Path(directory)/'quota-identity.key').open('rb') as f:secret=f.read(33)
        if len(secret)!=32:return []
        if anchor:
            end,plan,changed,at=anchor
            if (changed>=stamp or not db.execute("""SELECT 1 FROM quota_account_samples
                    WHERE owner=? AND stamp=? AND deadline=? AND plan=?""",(owner,at,end,plan)).fetchone()
                    or db.execute("""SELECT 1 FROM quota_account_samples
                        WHERE owner<>? AND deadline BETWEEN ? AND ? LIMIT 1""",
                        (owner,end-RESET_DRIFT,end+RESET_DRIFT)).fetchone()):
                anchor=None
            else:
                # Evidence for both stages has to predate the first signed
                # observation, including when a different owner arrived first.
                anchor=end,plan,changed,stamp
        observed_until=max(before,anchor[2]) if anchor else before
        # Optional Codex metadata can be locked or rotated. Local receipts
        # remain independently verifiable against the usage index.
        reviewed=periods(db,secret,key,owner,before,stop)
        claims=_claims(db,Path(home),secret,observed_until,stop)
        reviewed=[c for c in reviewed if not any(abs(t-c['reset_at'])<=RESET_DRIFT and ids!={key}
                  for (t,_),ids in claims[0].items())]
        confirmed=_confirmed(db,Path(home),secret,key,before,stop,claims=claims)
        if confirmed and db.execute("SELECT 1 FROM sqlite_master WHERE name='quota_reviewed_periods'").fetchone():
            # A different conversation creator cannot borrow a locally
            # reviewed clock from this source, even on a later login.
            reserved=[r[0] for r in db.execute('SELECT deadline FROM quota_reviewed_periods WHERE owner<>?',(owner,))]
            confirmed=[(t,p) for t,p in confirmed if all(abs(t-d)>RESET_DRIFT for d in reserved)]
        cycles=_closed_periods(db,confirmed,before,stop,owner)
        if anchor and not stop() and _plus_before_upgrade(db,home,secret,key,anchor,claims):
            prior=_closed_periods(db,[(anchor[0],'plus')],anchor[2],stop,owner)
            if prior and (not cycles or prior[0]['start']>=cycles[0]['end']):
                prior[0]['precedes']=history['cycles'][-1]['id']
                cycles=prior+cycles
        cycles=merge(cycles,reviewed)
    except (OSError,ValueError,TypeError,OverflowError,sqlite3.Error) as error:
        # Optional metadata missing, locked or from a different client schema.
        if stop():return []
        return _during_lock(error,history,cache,stop) or merge([],reviewed)
    if stop():return []
    # Keep a small number of switch-back results. A different digest or
    # signed boundary cannot reuse the same numeric row after a rebuild.
    recent=cache.setdefault('archive',{})
    recent.pop(owner,None)
    recent[owner]=(key_tag,now,cycles)
    if len(recent)>4:del recent[next(iter(recent))]
    return cycles
