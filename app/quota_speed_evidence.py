"""Read Codex's local sampling settings; retain only matched speed evidence."""
from bisect import bisect_right
from collections import defaultdict
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3

from quota_workload import SPEEDS, label

_ID = r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}'
_THREAD = re.compile(r'(?<![\w.])thread_id=(' + _ID + r')(?=[\s}])')
_TURN = re.compile(r'(?<![\w.])turn_id=(' + _ID + r')(?=[\s}])')
_MODEL = re.compile(r'(?<![\w.])model="([\w.-]{1,128})"')
_CHATGPT = re.compile(r'(?<![\w.])auth_mode=Some\(Chatgpt\)(?=[\s}])')
_TAGS = re.compile(r'\btags_json\s*=\s*(?=\{)')
_DECODER = json.JSONDecoder()
_RANGE_LIMIT = 8 * 1024 * 1024
_PASS_LIMIT = 32 * 1024 * 1024


def sampling_record(thread, body):
    if not isinstance(thread, str) or not isinstance(body, str):
        return None
    marker = _TAGS.search(body)
    prefix = body[:marker.start()] if marker else body
    turns = set(_TURN.findall(prefix))
    if set(_THREAD.findall(prefix)) != {thread} or len(turns) != 1:
        return None
    models = set(_MODEL.findall(prefix))
    try:
        tags, _ = _DECODER.raw_decode(body[marker.end():]) if marker else ({}, 0)
    except ValueError:
        tags = {}
    tier = label(tags.get('service_tier'), SPEEDS) if _CHATGPT.search(prefix) else ''
    tier = 'standard' if tier == 'default' else tier
    return turns.pop(), models.pop() if len(models) == 1 else '', tier


def migrate(db):
    db.execute('''CREATE TABLE IF NOT EXISTS quota_speed_evidence (
        fingerprint TEXT PRIMARY KEY, tier TEXT NOT NULL, known_at REAL NOT NULL)''')


def _readonly(path):
    return sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=.15)


def rollout_tokens(path, thread, turn, start, end, earliest):
    """Verify both turn boundaries before attributing indexed Token fingerprints."""
    from token_analytics import stamp_of, usage_fingerprint
    from token_calendar import counter
    try:
        with path.open('rb') as stream:
            header=json.loads(stream.readline(1024*1024))
            if header.get('type')!='session_meta' or (header.get('payload') or {}).get('id')!=thread:
                return None
            stream.seek(start)
            data=stream.read(end-start)
    except (OSError, ValueError, TypeError, AttributeError):return None
    if len(data)!=end-start or not data.endswith(b'\n'):return None
    began=False;finished=False;items={}
    for line in data.splitlines():
        if not any(k in line for k in (b'task_started',b'turn_started',b'task_complete',b'turn_completed',b'token_count')):
            continue
        try:
            obj=json.loads(line);payload=obj.get('payload') or {}
            if obj.get('type')!='event_msg':continue
            kind=payload.get('type')
            if kind in ('task_started','turn_started'):
                if began or payload.get('turn_id')!=turn:return None
                began=True
            elif kind in ('task_complete','turn_completed'):
                if not began or finished or payload.get('turn_id')!=turn:return None
                finished=True
            elif kind=='token_count' and began and not finished:
                if payload.get('turn_id') not in (None,turn):return None
                stamp=stamp_of(obj)
                if stamp is None or stamp<earliest:continue
                usage=(payload.get('info') or {}).get('total_token_usage') or {}
                total=counter(usage.get('total_tokens'))
                if total is None:
                    a,b=(counter(usage.get(k)) for k in ('input_tokens','output_tokens'))
                    if a is None or b is None:continue
                    total=a+b
                if total:items[usage_fingerprint(obj,total,usage)]=stamp
        except (ValueError, TypeError, AttributeError):return None
    return tuple(items.items()) if began and finished else None


def distinct_sampling_matches(db,thread,observations,items):
    """Require a unique indexed usage entry between consecutive sampling starts."""
    boundaries=sorted({stamp for stamp,_,_ in observations})
    buckets=defaultdict(list)
    for key,stamp in items.items():
        if not db.execute('SELECT 1 FROM usage WHERE fingerprint=? AND session=?',(key,thread)).fetchone():
            continue  # Repeated cumulative samples normally have no indexed delta.
        slot=bisect_right(boundaries,stamp)-1
        if slot>=0:buckets[slot].append(key)
    return [keys[0] for keys in buckets.values() if len(keys)==1]


def backfill(db, home, now, stop=lambda: False, *, verified=None):
    """Use completed, identity-checked rollout turns with observed sampling settings.

    No nearest-timestamp match is sufficient on its own. Older installations
    or missing files can leave a turn unprovable.
    """
    root = Path(home)
    logs, turns = root/'logs_2.sqlite', root/'thread_history_1.sqlite'
    result = dict(samplingRows=0, matchedTurns=0, newEvidence=0, conflicts=0, rolloutBytes=0)
    if not logs.is_file() or not turns.is_file() or stop():
        return result
    db.execute('SAVEPOINT quota_speed_backfill')
    try:
        files=defaultdict(list)
        for thread,name in db.execute("SELECT session,path FROM files WHERE session<>''"):
            files[thread].append(Path(name))
        with closing(_readonly(logs)) as telemetry, closing(_readonly(turns)) as history:
            first = max(0, int(now)-45*86400)
            groups = defaultdict(list)
            oldest=first
            query = telemetry.execute('''SELECT thread_id,ts,ts_nanos,feedback_log_body FROM logs
                WHERE target='feedback_tags' AND module_path='codex_core::session::turn' AND ts>=? AND ts<=?
                ORDER BY ts DESC,ts_nanos DESC,id DESC LIMIT 8001''',(first,int(now)))
            for thread,stamp,nanos,body in query:
                if stop():break
                oldest=stamp
                result['samplingRows'] += 1
                record = sampling_record(thread,body)
                if record:
                    turn,model,tier = record
                    groups[thread,turn].append((stamp+(nanos or 0)/1e9,model,tier))
            if stop():
                db.execute('RELEASE quota_speed_backfill')
                return result
            for (thread,turn),samples in groups.items():
                if stop():break
                if thread not in files:continue
                bounds = history.execute('''SELECT started_at,completed_at,status,rollout_byte_offset,rollout_end_byte_offset FROM thread_turns
                    WHERE thread_id=? AND turn_id=?''',(thread,turn)).fetchone()
                if not bounds:continue
                start,end,status,offset,limit = bounds
                if not start or not end or status!='completed' or end<=start or end+1>now:continue
                # Do not classify a turn that could have sampling rows before the retained slice.
                if result['samplingRows']>8000 and start<=oldest:continue
                if not isinstance(offset,int) or not isinstance(limit,int) or not 0<=offset<limit or limit-offset>_RANGE_LIMIT:continue
                if any(not start<=stamp<end+1 for stamp,_,_ in samples):continue
                choices = {(model,tier) for _,model,tier in samples}
                earliest = min(s[0] for s in samples)
                items={}
                for file in files[thread]:
                    try:
                        file=file.resolve()
                        if not file.is_relative_to(root.resolve()) or file.suffix!='.jsonl':continue
                        info=file.stat()
                    except OSError:continue
                    if info.st_size<limit:continue
                    cache_key=(file,info.st_ino,thread,turn,offset,limit,earliest)
                    if verified is not None and cache_key in verified:
                        fingerprints=verified[cache_key]
                    else:
                        if result['rolloutBytes']+limit-offset>_PASS_LIMIT:continue
                        result['rolloutBytes']+=limit-offset
                        fingerprints=rollout_tokens(file,thread,turn,offset,limit,earliest)
                        if fingerprints is not None and verified is not None and len(verified)<1024:
                            verified[cache_key]=fingerprints
                    if fingerprints:items.update(fingerprints)
                if not items:continue
                model,tier=next(iter(choices)) if len(choices)==1 else ('','')
                if not model:tier=''
                if not tier:result['conflicts']+=1
                keys=distinct_sampling_matches(db,thread,samples,items) if tier else items
                if not keys:continue
                result['matchedTurns'] += 1
                changed = db.executemany('''INSERT INTO quota_speed_evidence(fingerprint,tier,known_at)
                    SELECT u.fingerprint,?,? FROM usage u LEFT JOIN quota_workload_events w ON w.fingerprint=u.fingerprint
                    WHERE u.fingerprint=? AND u.session=? AND (?='' OR u.model=?) AND COALESCE(w.speed,'')=''
                    ON CONFLICT(fingerprint) DO UPDATE SET tier='', known_at=excluded.known_at
                    WHERE quota_speed_evidence.tier<>'' AND quota_speed_evidence.tier<>excluded.tier''',
                    ((tier,end+1,key,thread,model,model) for key in keys))
                result['newEvidence'] += changed.rowcount
        db.execute('RELEASE quota_speed_backfill')
    except (OSError, sqlite3.Error, ValueError, TypeError):
        db.execute('ROLLBACK TO quota_speed_backfill')
        db.execute('RELEASE quota_speed_backfill')
        return dict(samplingRows=0, matchedTurns=0, newEvidence=0, conflicts=0, unavailable=True)
    return result
