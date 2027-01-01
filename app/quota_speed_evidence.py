"""Read Codex's local sampling settings; retain only matched speed evidence."""
from bisect import bisect_right
from collections import defaultdict
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3

from enhanced_core import TERMINAL_ABORTS, TERMINAL_COMPLETIONS, TERMINAL_FAILURES, terminal_status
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
_EVENT_MARKERS = tuple(name.encode('ascii') for name in (
    'task_started', 'turn_started', 'turn_context', 'token_count',
    *TERMINAL_COMPLETIONS, *TERMINAL_FAILURES, *TERMINAL_ABORTS))
_NON_EVENT = re.compile(rb'^\{\s*(?:"timestamp"\s*:\s*"[^"]{1,48}"\s*,\s*)?(?:"ordinal"\s*:\s*\d+\s*,\s*)?"type"\s*:\s*"(?:compacted|response_item)"\s*[,}]')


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


def _read_prefix(path, thread, turn, start, end, previous=None):
    """Read complete lines, resuming only from a verified start of this turn."""
    from token_analytics import stamp_of, usage_fingerprint
    from token_calendar import counter
    offset = previous['offset'] if previous else start
    try:
        with path.open('rb') as stream:
            header=json.loads(stream.readline(1024*1024))
            if header.get('type')!='session_meta' or (header.get('payload') or {}).get('id')!=thread:
                return None
            stream.seek(offset)
            data=stream.read(end-offset)
    except (OSError, ValueError, TypeError, AttributeError):return None
    if len(data)!=end-offset:return None
    # Compaction snapshots can be larger than an entire read budget. Only
    # discard a split line when its top-level type rules out a turn or token.
    skip=previous and previous['skip']
    if skip:
        split=data.find(b'\n')
        if split<0:return dict(previous,offset=end)
        offset+=split+1
        data=data[split+1:]
    split=data.rfind(b'\n')+1
    skip=split<len(data) and bool(_NON_EVENT.match(data[split:split+128]))
    cursor=end if skip else offset+split
    if cursor<=(previous['offset'] if previous else start):return None
    data=data[:split]
    began=bool(previous);finished=False
    items=dict(previous['items']) if previous else {}
    persistent=dict(previous['persistent']) if previous else {}
    context=previous['context'] if previous else ''
    for line in data.splitlines():
        if _NON_EVENT.match(line):continue
        if not any(k in line for k in _EVENT_MARKERS):
            continue
        try:
            obj=json.loads(line);payload=obj.get('payload') or {}
            if obj.get('type')=='turn_context' and began:
                if payload.get('turn_id') not in (None,turn):return None
                context=(payload.get('model') if payload.get('turn_id')==turn
                         and (payload.get('effort') or payload.get('reasoning_effort'))=='persistent' else '')
                continue
            if obj.get('type')!='event_msg':continue
            kind=payload.get('type')
            if kind in ('task_started','turn_started'):
                if began or payload.get('turn_id')!=turn:return None
                began=True
            elif (outcome:=terminal_status(payload)) is not None:
                # Require agreement with the history row, including the status
                # carried by a completion-shaped failure or cancellation.
                if outcome!='completed' or not began or finished or payload.get('turn_id')!=turn:return None
                finished=True
            elif kind=='token_count' and began and not finished:
                if payload.get('turn_id') not in (None,turn):return None
                stamp=stamp_of(obj)
                if stamp is None:continue
                info=payload.get('info') or {}
                usage=info.get('total_token_usage') or {}
                total=counter(usage.get('total_tokens'))
                if total is None:
                    a,b=(counter(usage.get(k)) for k in ('input_tokens','output_tokens'))
                    if a is None or b is None:continue
                    total=a+b
                if total:
                    key=usage_fingerprint(obj,total,usage)
                    items[key]=stamp
                    if any(k in src for src in (info,payload) for k in ('effort','reasoning_effort')):
                        context=''
                    if context and isinstance(context,str) and (payload.get('model') or info.get('model') or context)==context:
                        persistent[key]=context
        except (ValueError, TypeError, AttributeError):return None
    if not began or len(items)>16384:return None
    return dict(offset=cursor,skip=skip,finished=finished,items=items,persistent=persistent,context=context)


def rollout_tokens(path,thread,turn,start,end,earliest):
    """Closed-turn reader for offline replay. Both exact boundaries are required."""
    state=_read_prefix(path,thread,turn,start,end)
    if state and state['offset']==end and state['finished'] and not state['skip']:
        return tuple((k,t) for k,t in state['items'].items() if t>=earliest)


def _indexed_turn(path,thread,turn,start,limit,live,cache,result,stop):
    """Bound work on large rollouts and keep only fingerprints in the read cache."""
    from token_analytics import _edge_digest
    info=path.stat()
    if not isinstance(limit,int) or not 0<=start<limit<=info.st_size:return None
    key=(path,info.st_dev,info.st_ino,thread,turn,start)
    state=cache.get(key)
    if state and (state['offset']>limit or
                  (state['offset']==limit and state['mtime']!=info.st_mtime_ns and info.st_size==state['size']) or
                  (state['offset']<limit and state['edge']!=_edge_digest(path,state['offset']))):
        state=None
        cache.pop(key,None)
    while not state or state['offset']<limit:
        pos=state['offset'] if state else start
        # A first read of a large turn may take multiple passes. Never count
        # an interval before its whole indexed prefix has been verified.
        if stop() or result['rolloutBytes']>=_PASS_LIMIT or (state and state['finished']):return None
        end=min(limit,pos+_RANGE_LIMIT,pos+_PASS_LIMIT-result['rolloutBytes'])
        result['rolloutBytes']+=end-pos
        state=_read_prefix(path,thread,turn,start,end,state)
        if not state:return None
        state.update(edge=_edge_digest(path,state['offset']),mtime=info.st_mtime_ns,size=info.st_size)
        if len(cache)>=512 and key not in cache:cache.pop(next(iter(cache)))
        cache[key]=state
    if state['finished']==live or state['skip']:return None
    return state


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
    """Use identity-checked rollout intervals with explicit sampling settings.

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
        cache=verified if verified is not None else {}
        for thread,name,indexed,turn in db.execute("SELECT session,path,offset,turn FROM files WHERE session<>''"):
            files[thread].append((Path(name),indexed,turn))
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
                live=status=='inProgress' and not end
                if not start or not isinstance(offset,int) or offset<0:continue
                if not live and (not end or status!='completed' or end<=start or end+1>now):continue
                if result['samplingRows']>8000 and start<=oldest:continue
                finish=now if live else end+1
                if any(not start<=stamp<finish for stamp,_,_ in samples):continue
                choices={(model,tier) for _,model,tier in samples}
                model,tier=next(iter(choices)) if len(choices)==1 else ('','')
                if not model:tier=''
                boundaries=sorted({stamp for stamp,_,_ in samples})
                if live and len(boundaries)<2:continue
                items={};efforts={}
                for file,indexed,current_turn in files[thread]:
                    try:
                        file=file.resolve()
                        if not file.is_relative_to(root.resolve()) or file.suffix!='.jsonl':continue
                        if live and current_turn!=turn:continue
                        if not live and (not isinstance(limit,int) or not isinstance(indexed,int) or indexed<limit):continue
                        state=_indexed_turn(file,thread,turn,offset,indexed if live else limit,live,cache,result,stop)
                    except OSError:continue
                    if not state:continue
                    # Only directly recorded turn settings can repair an older
                    # index that did not recognise persistent reasoning.
                    efforts.update(state['persistent'])
                    items.update((k,t) for k,t in state['items'].items() if boundaries[0]<=t<finish)
                if stop():break
                if efforts and model:
                    db.executemany("""UPDATE quota_workload_events SET effort='persistent'
                        WHERE fingerprint=? AND model=? AND tokens>0 AND COALESCE(effort,'')=''
                        AND EXISTS(SELECT 1 FROM usage u WHERE u.fingerprint=quota_workload_events.fingerprint
                          AND u.session=? AND u.model=quota_workload_events.model AND u.tokens=quota_workload_events.tokens)""",
                        ((key,model,thread) for key,value in efforts.items() if value==model))
                if not items:continue
                if not tier:result['conflicts']+=1
                keys=distinct_sampling_matches(db,thread,samples,items) if tier else items
                # During a long task the last sampling interval has no end.
                # Wait for the next observed start in the very same turn. Do
                # not extrapolate into that open interval or a different task.
                if live:keys=[key for key in keys if items[key]<boundaries[-1]]
                if not keys:continue
                result['matchedTurns']+=1
                def known_at(key):
                    if not live:return finish
                    return boundaries[bisect_right(boundaries,items[key])]
                changed = db.executemany('''INSERT INTO quota_speed_evidence(fingerprint,tier,known_at)
                    SELECT u.fingerprint,?,? FROM usage u LEFT JOIN quota_workload_events w ON w.fingerprint=u.fingerprint
                    WHERE u.fingerprint=? AND u.session=? AND (?='' OR u.model=?) AND COALESCE(w.speed,'')=''
                    ON CONFLICT(fingerprint) DO UPDATE SET tier='', known_at=excluded.known_at
                    WHERE quota_speed_evidence.tier<>'' AND quota_speed_evidence.tier<>excluded.tier''',
                    ((tier,known_at(key),key,thread,model,model) for key in keys))
                result['newEvidence'] += changed.rowcount
        db.execute('RELEASE quota_speed_backfill')
    except (OSError, sqlite3.Error, ValueError, TypeError):
        db.execute('ROLLBACK TO quota_speed_backfill')
        db.execute('RELEASE quota_speed_backfill')
        return dict(samplingRows=0, matchedTurns=0, newEvidence=0, conflicts=0, unavailable=True)
    return result
