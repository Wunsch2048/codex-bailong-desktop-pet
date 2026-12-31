"""Display-only recovery for older personal quota windows.

Old ledgers had no signed account column. Never relabel a whole conversation
or a saved mixed snapshot. A fresh first turn witnessed on both sides by the
desktop, or a recorded Codex reset witnessed on the same thread, can identify
a closed weekly window. Keep this evidence out of live balances and comparisons.
"""
from collections import defaultdict
from contextlib import closing, contextmanager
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
            events = _events(db,thread,started,min(ended,created+60))
            if not events:continue
            t,deadline,remaining,plan = events[0]
            if plan not in PERSONAL or deadline+RESET_DRIFT>=before:continue
            witnesses = _observed(db,created-LIVE_GRACE,t+LIVE_GRACE)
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
            if not t or t+WEEK+RESET_DRIFT>=before:continue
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


def _confirmed(db,home,secret,active,before,stop):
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
    if len(members[active])>1:return []
    candidates=[]
    for (end,plan),ids in sorted(owners.items()):
        if stop():return []
        if ids!={active} or end+RESET_DRIFT>=before:continue
        if any(other!={active} and abs(t-end)<=2*RESET_DRIFT for (t,_),other in owners.items()):continue
        if any(abs(t-end)<=2*RESET_DRIFT and p!=plan for t,p in owners):continue
        if not candidates or end-candidates[-1][0]>2*RESET_DRIFT:
            candidates.append((end,plan))
    return candidates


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
        periods.append(dict(id=f'{owner}/archive/{int(end)}',start=first[0],closed=True,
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
        return key,owner,history['cycles'][-1]['start']


def cached_periods(history,now,cache):
    """No disk access in the normal refresh path. None means a cache miss."""
    scope=_scope(history)
    if not scope:return []
    cached=cache.get('archive',{}).get(scope[1])
    # A verified nonempty prefix lives until the day rolls over or an old
    # observation changes. Only retry an empty search during the same day.
    if cached and cached[0]==scope and now>=cached[1] and (cached[2] or now-cached[1]<1800):
        return cached[2]


def read_archive(path,home,history,now,cache,stop):
    """After the worker has published live totals, use a separate read-only snapshot."""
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
    except (OSError,ValueError,sqlite3.Error):
        return []


def recover(db,home,directory,history,now,cache,stop=lambda:False):
    """Do not attribute any old period that overlaps the signed ledger."""
    from codex_connection import is_wsl_source
    if stop() or is_wsl_source(home):return []
    current=cached_periods(history,now,cache)
    if current is not None:return current
    if history.get('pending') or history.get('partial'):return []
    key_tag=_scope(history)
    key,owner,start=key_tag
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
        confirmed=_confirmed(db,Path(home),secret,key,before,stop)
        cycles=_closed_periods(db,confirmed,before,stop,owner)
    except (OSError,ValueError,TypeError,OverflowError,sqlite3.Error):
        # Optional metadata missing, locked or from a different client schema.
        return []
    if stop():return []
    # Keep a small number of switch-back results. A different digest or
    # signed boundary cannot reuse the same numeric row after a rebuild.
    recent=cache.setdefault('archive',{})
    recent.pop(owner,None)
    recent[owner]=(key_tag,now,cycles)
    if len(recent)>4:del recent[next(iter(recent))]
    return cycles
