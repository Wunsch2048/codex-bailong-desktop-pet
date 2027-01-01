"""Incremental analytics metadata; store identifiers and counters, never prose."""
import hashlib,json,math
from bisect import bisect_left
from datetime import date,datetime,timedelta
from report_dates import chart_groups
from token_calendar import counter

UNKNOWN='未识别模型'

def migrate(db):
    from quota_workload import migrate as workload_migrate
    workload_migrate(db)
    db.execute('CREATE TABLE IF NOT EXISTS token_segment_repairs (path TEXT PRIMARY KEY, offset INTEGER NOT NULL, skipping INTEGER NOT NULL DEFAULT 0)')
    db.execute('''CREATE TABLE IF NOT EXISTS token_sources (
        id INTEGER PRIMARY KEY, path TEXT UNIQUE, signature TEXT, rebuilding INTEGER)''')
    db.execute('''CREATE TABLE IF NOT EXISTS token_members (
        source INTEGER, kind INTEGER, event TEXT, PRIMARY KEY(source,kind,event))''')
    db.execute('CREATE INDEX IF NOT EXISTS token_event_owners ON token_members(kind,event)')
    db.execute('''CREATE TABLE IF NOT EXISTS token_pending (
        source INTEGER, kind INTEGER, event TEXT, data TEXT, PRIMARY KEY(source,kind,event))''')
    if db.execute('PRAGMA user_version').fetchone()[0]>=2:return
    existing={r[1] for r in db.execute('PRAGMA table_info(usage)')}
    for name,kind in [('session','TEXT DEFAULT ""'),('model',f'TEXT DEFAULT "{UNKNOWN}"'),('input_tokens','INTEGER'),('output_tokens','INTEGER'),('known','INTEGER DEFAULT 0')]:
        if name not in existing:db.execute(f'ALTER TABLE usage ADD COLUMN {name} {kind}')
    existing={r[1] for r in db.execute('PRAGMA table_info(files)')}
    for name,kind in [('session','TEXT DEFAULT ""'),('model',f'TEXT DEFAULT "{UNKNOWN}"'),('turn','TEXT DEFAULT ""'),('input_water','INTEGER DEFAULT 0'),('output_water','INTEGER DEFAULT 0')]:
        if name not in existing:db.execute(f'ALTER TABLE files ADD COLUMN {name} {kind}')
    db.execute('CREATE TABLE IF NOT EXISTS messages (fingerprint TEXT PRIMARY KEY, stamp REAL, session TEXT, role TEXT)')
    db.execute('CREATE INDEX IF NOT EXISTS messages_stamp ON messages(stamp)')
    db.execute('CREATE INDEX IF NOT EXISTS usage_model_stamp ON usage(model,stamp)')
    db.execute('UPDATE files SET offset=0,highwater=0')
    db.execute('PRAGMA user_version=2');db.commit()

def stamp_of(obj):
    try:
        value=datetime.fromisoformat(str(obj.get('timestamp')).replace('Z','+00:00')).timestamp()
        return value if math.isfinite(value) and value>0 else None
    except (ValueError,TypeError,OverflowError):return None

def model_name(value):
    return value[:128] if isinstance(value,str) and value.strip() else None

def message_text(content):
    if isinstance(content,str):return content
    if isinstance(content,list):return '\n'.join(v.get('text','') for v in content if isinstance(v,dict) and isinstance(v.get('text'),str))
    return ''

def continuation(meta):
    """Codex paginated logs can start with counters inherited from a prior segment."""
    if not isinstance(meta,dict) or meta.get('type')!='session_meta':return False
    payload=meta.get('payload')
    return isinstance(payload,dict) and isinstance(payload.get('history_base'),dict) and bool(payload['history_base'].get('thread_id'))


def initial_delta(info,total,a,b):
    last=info.get('last_token_usage')
    if not isinstance(last,dict):return 0,None,None,None
    delta,di,do,cached=(counter(last.get(k)) for k in
                         ('total_tokens','input_tokens','output_tokens','cached_input_tokens'))
    if delta is None and di is not None and do is not None:delta=di+do
    if delta is None or delta>total:return 0,None,None,None
    if di is None or do is None or di+do!=delta or a is None or b is None or di>a or do>b:
        return delta,None,None,None
    return delta,di,do,cached if cached is not None and cached<=di else None


def proven_fork_start(info,total,a,b,created,stamp):
    """A new child can report its own usage as both total and last.

    A copied counter, a missing creation time, or a partial breakdown is
    insufficient evidence. Never charge the parent's baseline to the child.
    """
    if created is None or stamp<created or not total:return False
    delta,di,do,cached=initial_delta(info,total,a,b)
    cumulative=info.get('total_token_usage') or {}
    return (delta==total and di is not None and (di,do)==(a,b)
            and cached is not None and cached==counter(cumulative.get('cached_input_tokens')))


def usage_fingerprint(obj,total,usage):
    identity=json.dumps([obj.get('timestamp'),total,usage.get('input_tokens'),usage.get('output_tokens')],separators=(',',':'))
    return hashlib.sha256(identity.encode()).hexdigest()


def correct_segment_sample(db,obj,usage,total,delta,di,do,cached):
    if delta>=total:return
    fingerprint=usage_fingerprint(obj,total,usage)
    changed=db.execute('UPDATE usage SET tokens=?,input_tokens=?,output_tokens=?,known=? WHERE fingerprint=? AND tokens=?',
                       (delta,di,do,int(di is not None),fingerprint,total))
    if not changed.rowcount:return
    db.execute('UPDATE quota_workload_events SET tokens=?,cached=? WHERE fingerprint=? AND tokens=?',
               (delta,cached,fingerprint,total))
    stamp=stamp_of(obj)
    db.execute("""DELETE FROM quota_cycle_snapshots WHERE json_valid(record)
        AND json_extract(record,'$.start')<=? AND json_extract(record,'$.through')>=?""",(stamp,stamp))


def repair_segment(db,path,key,limit,stop):
    """Repair only the previously booked first sample; resume long prefixes."""
    row=db.execute('SELECT offset,skipping FROM token_segment_repairs WHERE path=?',(key,)).fetchone()
    offset,skipping=row or (0,False)
    if offset<0:return
    with path.open('rb') as stream:
        stream.seek(offset)
        budget=1024*1024
        while offset<limit and budget>0 and not stop():
            line=stream.readline(min(4*1024*1024,limit-offset))
            if not line:break
            offset=stream.tell();budget-=len(line)
            complete=line.endswith(b'\n')
            if skipping or not complete:
                skipping=not complete
                continue
            if b'token_count' not in line or b'total_token_usage' not in line:continue
            try:
                obj=json.loads(line);payload=obj['payload']
                if obj.get('type')!='event_msg' or payload.get('type')!='token_count':continue
                info=payload.get('info') or {};usage=info.get('total_token_usage') or {}
                total,a,b=(counter(usage.get(k)) for k in ('total_tokens','input_tokens','output_tokens'))
                if total is None and a is not None and b is not None:total=a+b
            except (ValueError,TypeError,KeyError,AttributeError):continue
            if not total or stamp_of(obj) is None:continue
            correct_segment_sample(db,obj,usage,total,*initial_delta(info,total,a,b))
            offset=-1;break
    db.execute('INSERT OR REPLACE INTO token_segment_repairs VALUES (?,?,?)',(key,offset,int(skipping)))


def _signature(stat):
    return [getattr(stat,k,None) for k in ('st_dev','st_ino','st_size','st_mtime_ns')]


def _edge_digest(path,end):
    # Compare the old boundary, not the new EOF of an append.
    with path.open('rb') as stream:
        head=stream.read(min(end,4096))
        stream.seek(max(0,end-4096))
        return hashlib.sha256(head+stream.read(min(end,4096))).hexdigest()


def _publish(db,source,kind,event,fields):
    db.execute('INSERT OR IGNORE INTO token_members VALUES(?,?,?)',(source,kind,event))
    if kind==1:
        db.execute('INSERT OR IGNORE INTO messages VALUES (?,?,?,?)',(event,*fields))
        return
    stamp,delta,sid,model,di,do,known,cached,speed,effort=fields
    db.execute('''INSERT INTO usage (fingerprint,stamp,tokens,session,model,input_tokens,output_tokens,known) VALUES (?,?,?,?,?,?,?,?)
        ON CONFLICT(fingerprint) DO UPDATE SET session=CASE WHEN usage.session='' THEN excluded.session ELSE usage.session END,
        model=CASE WHEN usage.model=? THEN excluded.model ELSE usage.model END,
        input_tokens=CASE WHEN usage.known=0 AND usage.tokens=excluded.tokens THEN excluded.input_tokens ELSE usage.input_tokens END,
        output_tokens=CASE WHEN usage.known=0 AND usage.tokens=excluded.tokens THEN excluded.output_tokens ELSE usage.output_tokens END,
        known=CASE WHEN usage.tokens=excluded.tokens THEN MAX(usage.known,excluded.known) ELSE usage.known END''',
        (event,stamp,delta,sid,model,di,do,known,UNKNOWN))
    from quota_workload import store
    store(db,event,model,delta,cached,dict(speed=speed,effort=effort))


def _adopt_verified_index(db,path,key,source,row,stat):
    """Reuse the verified project index for unchanged, non-forked logs.

    An older installation may have many GB of logs. The cost index already
    links each event to a file revision. Bind only matching, unambiguous
    records. Never infer ownership of a token by session alone.
    """
    offset,previous,sid,model,turn,pi,po=row
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='cost_source_active'").fetchone():return
    active=db.execute('SELECT revision,state,fingerprint,offset FROM cost_source_active WHERE path=? AND session=?',
                      (key,sid)).fetchone()
    if not active:return
    revision,state,fp,boundary=active
    from project_cost_store import same_boundary
    try:
        state=json.loads(state);fp=json.loads(fp)
        if (not state.get('header_seen') or state.get('fork') or not fp.get('digest')
                or boundary<=0 or fp['boundary']!=boundary or stat.st_size<offset
                or (stat.st_size==fp['size'] and stat.st_mtime_ns!=fp['mtime'])
                or not same_boundary(path,fp)):return
        if boundary<offset:
            # The independent project worker can lag behind the Token reader.
            # Resume at their verified common prefix, never at a guessed delta.
            a,b,c,total=(counter(state.get(k)) for k in ('a','b','c','water'))
            if (None in (a,b,c,total) or a+b!=total or c>a or
                    a>pi or b>po or total>previous or state.get('unresolved_events')):return
            model=model_name(state.get('model')) or UNKNOWN
            turn=str(state.get('turn') or '')[:128]
            row=(boundary,total,sid,model,turn,a,b)
            from quota_workload import save
            resume=dict(cached=c,speed='',effort='',header=True)
            # Retain the old endpoint across scan slices. The independent
            # cost index cannot establish ownership beyond its own boundary.
            if previous>total and previous==pi+po and not state.get('history_base'):
                resume['legacy_tail']=[offset,previous,pi,po]
            save(db,key,boundary,resume)
    except (ValueError,TypeError,KeyError,AttributeError):return
    db.execute('''INSERT OR IGNORE INTO token_members
        SELECT ?,0,u.fingerprint FROM cost_source_events r
        CROSS JOIN cost_revision_events e ON e.id=r.event
        CROSS JOIN usage u ON u.stamp=e.stamp AND u.session=e.session AND u.tokens=e.tokens
        WHERE r.path=? AND r.revision=? AND e.session=?
        AND NOT EXISTS (SELECT 1 FROM usage t WHERE t.stamp=u.stamp AND t.session=u.session
            AND t.tokens=u.tokens AND t.fingerprint<>u.fingerprint)''',(source,key,revision,sid))
    if not db.execute('SELECT 1 FROM cost_source_active WHERE session=? AND path<>?',(sid,key)).fetchone():
        db.execute('INSERT OR IGNORE INTO token_members SELECT ?,1,fingerprint FROM messages WHERE session=?',(source,sid))
    return row


def _invalidate_cycles(db,first):
    if first is not None and db.execute("SELECT 1 FROM sqlite_master WHERE name='quota_cycle_snapshots'").fetchone():
        db.execute("""DELETE FROM quota_cycle_snapshots WHERE json_valid(record)
            AND json_extract(record,'$.end')>=?""",(first,))


def _retire_replaced_tail(db,key,sid,obj,stamp,tail,before):
    # The old counters and the timestamp at the exact same byte boundary
    # must reproduce one unowned, fully known delta from this source alone.
    _,total,a,b=tail
    event=usage_fingerprint(obj,total,dict(input_tokens=a,output_tokens=b))
    removed=db.execute('''DELETE FROM usage WHERE fingerprint=? AND stamp=? AND session=?
        AND known=1 AND tokens=? AND input_tokens=? AND output_tokens=?
        AND NOT EXISTS (SELECT 1 FROM token_members WHERE kind=0 AND event=?)
        AND NOT EXISTS (SELECT 1 FROM files WHERE session=? AND path<>?)
        AND NOT EXISTS (SELECT 1 FROM cost_source_active WHERE session=? AND path<>?)''',
        (event,stamp,sid,total-before[0],a-before[1],b-before[2],event,sid,key,sid,key))
    if removed.rowcount:
        db.execute('DELETE FROM quota_workload_events WHERE fingerprint=?',(event,))
        db.execute('DELETE FROM quota_speed_evidence WHERE fingerprint=?',(event,))
        _invalidate_cycles(db,stamp)


def _replace_source(db,source):
    # A temporarily truncated prefix is not evidence that its suffix was
    # revoked. Same keys with changed fields are a complete replacement.
    old=db.execute('SELECT COUNT(*) FROM token_members WHERE source=? AND kind=0',(source,)).fetchone()[0]
    new=db.execute('SELECT COUNT(*) FROM token_pending WHERE source=? AND kind=0',(source,)).fetchone()[0]
    if new<old and not db.execute('''SELECT 1 FROM token_pending p WHERE p.source=? AND p.kind=0
        AND NOT EXISTS (SELECT 1 FROM token_members m WHERE m.source=p.source
        AND m.kind=0 AND m.event=p.event) LIMIT 1''',(source,)).fetchone():return False
    if not new and not db.execute('SELECT 1 FROM token_pending WHERE source=? LIMIT 1',(source,)).fetchone():return False
    earliest=db.execute('''SELECT MIN(stamp) FROM (
        SELECT u.stamp FROM token_members m JOIN usage u ON u.fingerprint=m.event WHERE m.source=? AND m.kind=0
        UNION ALL SELECT json_extract(data,'$[0]') FROM token_pending WHERE source=? AND kind=0)''',(source,source)).fetchone()[0]
    _invalidate_cycles(db,earliest)
    row_floor=db.execute('SELECT COALESCE(MAX(rowid),0) FROM usage').fetchone()[0]
    for table,kind in (('quota_workload_events',0),('quota_speed_evidence',0),('usage',0),('messages',1)):
        db.execute(f'''DELETE FROM {table} WHERE fingerprint IN (
            SELECT m.event FROM token_members m WHERE m.source=? AND m.kind=?
            AND NOT EXISTS (SELECT 1 FROM token_members other WHERE other.kind=m.kind
                AND other.event=m.event AND other.source<>m.source))''',(source,kind))
    db.execute('DELETE FROM token_members WHERE source=?',(source,))
    # Publish in sets inside the scan savepoint. Only shared records require
    # per-event conflict resolution. Keep old totals visible until this point.
    db.execute('''INSERT OR IGNORE INTO messages SELECT event,json_extract(data,'$[0]'),
        json_extract(data,'$[1]'),json_extract(data,'$[2]') FROM token_pending WHERE source=? AND kind=1''',(source,))
    for event,raw in db.execute('''SELECT p.event,p.data FROM token_pending p JOIN usage u
            ON u.fingerprint=p.event WHERE p.source=? AND p.kind=0''',(source,)):
        _publish(db,source,0,event,json.loads(raw))
    # LiveToday reconciles against the last committed rowid. A replacement
    # must not appear in that snapshot by reusing recently removed rowids.
    columns=','.join(f"json_extract(data,'$[{i}]')" for i in range(7))
    db.execute(f'''INSERT OR IGNORE INTO usage(rowid,fingerprint,stamp,tokens,session,model,input_tokens,output_tokens,known)
        SELECT ?+ROW_NUMBER() OVER (),event,{columns} FROM token_pending WHERE source=? AND kind=0''',(row_floor,source))
    columns=','.join(f"json_extract(data,'$[{i}]')" for i in (3,1,7,8,9))
    db.execute(f'INSERT OR IGNORE INTO quota_workload_events SELECT event,{columns} FROM token_pending WHERE source=? AND kind=0',(source,))
    db.execute('INSERT OR IGNORE INTO token_members SELECT source,kind,event FROM token_pending WHERE source=?',(source,))
    db.execute('DELETE FROM token_pending WHERE source=?',(source,))
    return True


def scan_file(index,db,path,stop):
    key=str(path.resolve());stat=path.stat()
    old=db.execute('SELECT id,signature,rebuilding FROM token_sources WHERE path=?',(key,)).fetchone()
    row=db.execute('SELECT offset,highwater,session,model,turn,input_water,output_water FROM files WHERE path=?',(key,)).fetchone()
    if not db.in_transaction:db.execute('BEGIN')
    db.execute('SAVEPOINT token_read')
    try:
        result=_scan(index,db,path,stop,key,stat,old,row)
    except Exception:
        db.execute('ROLLBACK TO token_read')
        index.format_known.pop(key,None)
        raise
    finally:db.execute('RELEASE token_read')
    return result


def _scan(index,db,path,stop,key,stat,old,row):
    size=stat.st_size;sig=_signature(stat)
    offset,previous,sid,model,turn,pi,po=row or (0,0,path.stem,UNKNOWN,'',0,0)
    segments=index.__dict__.setdefault('continued_logs',set())
    if old:
        source,raw,rebuilding=old
        prior,edge=json.loads(raw)
        changed=(size<offset or sig[:2]!=prior[:2] or
            (size==offset and sig[3]!=prior[3]) or
            ((sig!=prior or sig[3] is None) and size>=offset and _edge_digest(path,offset)!=edge))
    else:
        # Reuse stable non-forked offsets. Replay other logs in budgeted
        # slices, preserving unmatched history and unavailable sources.
        source=db.execute('INSERT INTO token_sources(path) VALUES(?)',(key,)).lastrowid
        verified=_adopt_verified_index(db,path,key,source,row,stat) if offset else None
        if verified:offset,previous,sid,model,turn,pi,po=verified
        changed=bool(offset) and not verified
        rebuilding=False
    if changed:
        rebuilding=bool(old)
        db.execute('DELETE FROM token_pending WHERE source=?',(source,))
        offset,previous,sid,model,turn,pi,po=0,0,path.stem,UNKNOWN,'',0,0
        index.format_known.pop(key,None);segments.discard(key)
        db.execute('DELETE FROM token_segment_repairs WHERE path=?',(key,))
    def record(kind,event,fields):
        if rebuilding:
            db.execute('INSERT OR REPLACE INTO token_pending VALUES(?,?,?,?)',
                       (source,kind,event,json.dumps(fields,separators=(',',':'))))
        else:_publish(db,source,kind,event,fields)
    import quota_workload as workload
    condition=workload.resume(db,key,offset,pi) if offset else dict(cached=0,speed='',effort='')
    if not old and row and row[0]:
        if changed:condition['legacy_session']=row[2]
        else:condition['header']=True
    # The saved offset survives a restart; the in-memory format cache does not.
    # A newly appended tail may contain only progress/completion events that
    # the token scanner deliberately skips. Validate the header independently
    # of whether the file grew, and retry a previous negative after it settles.
    if not index.format_known.get(key):
        try:
            with path.open('rb') as header:meta=json.loads(header.readline(4*1024*1024))
            if continuation(meta):segments.add(key)
            index.format_known[key]=isinstance(meta,dict) and meta.get('type') in ('session_meta','event_msg','response_item','turn_context')
        except (ValueError,UnicodeError):index.format_known[key]=False
    if previous and key in segments and not rebuilding:repair_segment(db,path,key,offset,stop)
    if size==offset and old and row and not changed:
        return index.format_known[key]
    recognized=index.format_known.get(key,False)
    if not sid:sid=path.stem
    with path.open('rb') as stream:
        stream.seek(offset)
        while offset<size and not stop():
            line=stream.readline(min(4*1024*1024,size-offset))
            from performance_metrics import METRICS
            METRICS.add('token_bytes',bytes_read=len(line))
            if not line:break
            if not line.endswith(b'\n'):
                if len(line)<4*1024*1024:break
                while line and not line.endswith(b'\n') and not stop():
                    line=stream.readline(min(4*1024*1024,size-stream.tell()))
                if not line.endswith(b'\n'):break
                offset=stream.tell();continue
            offset=stream.tell()
            if not any(k in line for k in (b'token_count',b'turn_context',b'session_meta',b'task_started',b'turn_started',b'user_message',b'agent_message',b'"message"',b'item_completed')):continue
            try:obj=json.loads(line);p=obj.get('payload') or {};kind=obj.get('type');typ=p.get('type')
            except (ValueError,TypeError,AttributeError):continue
            if not isinstance(p,dict):continue
            if kind in ('session_meta','event_msg','response_item','turn_context'):recognized=True
            if kind=='session_meta':
                if condition.get('header'):continue
                ident=p.get('id') or p.get('session_id')
                if isinstance(ident,str) and ident:
                    sid=ident[:128];condition['header']=True
                if p.get('forked_from_id'):
                    condition['fork']=True;condition['created']=stamp_of(obj)
                    condition['parent']=str(p['forked_from_id'])[:128]
                model=model_name(p.get('model')) or model
            elif kind=='turn_context':
                model=model_name(p.get('model')) or model
                workload.context(condition,p)
            elif kind=='event_msg' and typ in ('task_started','turn_started'):
                turn=str(p.get('turn_id') or obj.get('timestamp',''))[:128]
                # The next turn can start without a turn_context. A previous
                # turn's explicit settings are not evidence for the new one.
                if not turn or condition.get('context_turn')!=turn:condition.update(speed='',effort='')
            stamp=stamp_of(obj)
            if stamp is None:continue
            inherited=condition.get('fork') and stamp<(condition.get('created') or 0)
            if inherited and typ!='token_count':continue
            role=text=None
            if kind=='event_msg' and typ in ('user_message','agent_message'):
                role='user' if typ=='user_message' else 'assistant';text=message_text(p.get('message'))
            elif kind=='response_item' and typ=='message' and p.get('role')=='assistant':
                role=p['role'];text=message_text(p.get('content'))
            elif kind=='event_msg' and typ=='item_completed':
                item=p.get('item') or {}
                if isinstance(item,dict) and item.get('type') in ('UserMessage','AgentMessage'):
                    role='user' if item['type']=='UserMessage' else 'assistant';text=message_text(item.get('content'))
            if role and text:
                digest=hashlib.sha256(text.strip().encode()).hexdigest()
                # Same logical message is often emitted as an event and an item.
                identity=json.dumps([turn or obj.get('timestamp'),role,digest],separators=(',',':'))
                fingerprint=hashlib.sha256(identity.encode()).hexdigest()
                record(1,fingerprint,(stamp,sid,role))
            if kind!='event_msg' or typ!='token_count':continue
            try:
                info=p.get('info') or {};usage=info.get('total_token_usage') or {}
                total=counter(usage.get('total_tokens'));a=counter(usage.get('input_tokens'));b=counter(usage.get('output_tokens'))
                if total is None:
                    if a is None or b is None:continue
                    total=a+b
                model=model_name(p.get('model')) or model_name(info.get('model')) or model
            except (TypeError,AttributeError):continue
            workload.event_context(condition,model,p,info)
            first_in_segment=not previous and key in segments
            first_in_fork=not previous and condition.get('fork') and not condition.get('baseline')
            delta=max(0,total-previous);previous=max(previous,total)
            di=max(0,a-pi) if a is not None else None;do=max(0,b-po) if b is not None else None
            if a is not None:pi=max(pi,a)
            if b is not None:po=max(po,b)
            known=di is not None and do is not None and di+do==delta
            cached=workload.observe(condition,usage,di,known)
            if inherited:
                condition['baseline']=True
                continue
            if first_in_fork and not proven_fork_start(info,total,a,b,condition.get('created'),stamp):
                condition['baseline']=True
                if condition.get('legacy_session')==sid and condition.get('created') and total:
                    event=usage_fingerprint(obj,total,usage)
                    removed=db.execute('''DELETE FROM usage WHERE fingerprint=? AND session=? AND tokens=?
                        AND NOT EXISTS(SELECT 1 FROM token_members WHERE kind=0 AND event=?)''',(event,sid,total,event))
                    if removed.rowcount:
                        db.execute('DELETE FROM quota_workload_events WHERE fingerprint=?',(event,))
                        db.execute('DELETE FROM quota_speed_evidence WHERE fingerprint=?',(event,))
                        _invalidate_cycles(db,stamp)
                continue
            if first_in_segment:
                delta,di,do,cached=initial_delta(info,total,a,b)
                known=di is not None
                if total:
                    if not rebuilding:correct_segment_sample(db,obj,usage,total,delta,di,do,cached)
                    db.execute('INSERT OR REPLACE INTO token_segment_repairs VALUES (?,-1,0)',(key,))
            if not delta:continue
            fingerprint=usage_fingerprint(obj,total,usage)
            if (condition.get('fork') and condition.get('created') and
                    condition.get('legacy_session')==condition.get('parent') and not rebuilding):
                db.execute('''UPDATE usage SET session=? WHERE fingerprint=? AND session=? AND tokens=?
                    AND NOT EXISTS(SELECT 1 FROM token_members WHERE kind=0 AND event=? AND source<>?)''',
                    (sid,fingerprint,condition['parent'],delta,fingerprint,source))
            record(0,fingerprint,(stamp,delta,sid,model,di if known else None,do if known else None,
                                   int(known),cached,condition.get('speed',''),condition.get('effort','')))
            tail=condition.get('legacy_tail')
            if tail and offset==tail[0] and known and not rebuilding and [total,a,b]!=tail[1:]:
                _retire_replaced_tail(db,key,sid,obj,stamp,tail,(total-delta,a-di,b-do))
    end_stat=_signature(path.stat())
    if end_stat[:2]!=sig[:2] or end_stat[2]<size or (end_stat[2]==size and sig[3]!=end_stat[3]):
        raise OSError('Token 日志读取期间已变化，稍后重试')
    if rebuilding and offset>=size and recognized and _replace_source(db,source):
        rebuilding=False
    if offset>=size:condition.pop('legacy_session',None)
    if condition.get('legacy_tail') and offset>=condition['legacy_tail'][0]:condition.pop('legacy_tail')
    signature=json.dumps([sig,_edge_digest(path,offset)])
    db.execute('UPDATE token_sources SET signature=?,rebuilding=? WHERE id=?',(signature,int(rebuilding),source))
    db.execute('INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,?,?)',(key,offset,previous,sid,model,turn,pi,po))
    workload.save(db,key,offset,condition)
    index.format_known[key]=recognized
    return recognized

def daily_model_rows(db,start,end,include_end=False):
    upper='<=' if include_end else '<'
    lower='stamp>=? AND ' if start is not None else ''
    args=(start,end) if start is not None else (end,)
    # Historical rows are interleaved by session. Looking up almost every
    # row through usage_stamp thrashes the page cache. Keep it for date slices.
    source='usage NOT INDEXED' if start is None else 'usage'
    return db.execute(f"SELECT date(stamp,'unixepoch','localtime'),model,SUM(tokens),SUM(input_tokens),SUM(output_tokens),MIN(known) FROM {source} WHERE {lower}stamp{upper}? GROUP BY 1,2 ORDER BY 1,2",args).fetchall()


def report_metadata(db,start,end,*,include_end=False):
    """Keep distinct identities, not daily counts. One session may span days."""
    upper='<=' if include_end else '<'
    source='usage NOT INDEXED WHERE' if start is None else 'usage WHERE stamp>=? AND'
    args=(UNKNOWN,end) if start is None else (UNKNOWN,start,end)
    rows=db.execute(f"SELECT DISTINCT session,session='' OR model=? FROM {source} stamp{upper}?",args)
    ids=set()
    incomplete=False
    for session,missing in rows:
        if session is not None and session!='':ids.add(session)
        if missing:incomplete=True
    return frozenset(ids),incomplete


def hourly_usage(db,start,end,include_end=False):
    upper='<=' if include_end else '<'
    hours=[0]*24
    models=[{} for _ in hours]
    for hour,model,total in db.execute(
        f"SELECT strftime('%H',stamp,'unixepoch','localtime'),model,SUM(tokens) FROM usage WHERE stamp>=? AND stamp{upper}? GROUP BY 1,2",
        (start,end)):
        slot=int(hour);name=model or UNKNOWN
        hours[slot]+=total
        models[slot][name]=models[slot].get(name,0)+total
    return hours,models


def report_snapshot(db,now,rows=None,closed_metadata=None):
    current=datetime.fromtimestamp(now);end=current.replace(hour=0,minute=0,second=0,microsecond=0);start=end-timedelta(days=1)
    if rows is None:rows=daily_model_rows(db,None,now,include_end=True)
    daily=[dict(day=d,model=m or UNKNOWN,total=t,input=i,output=o,known=bool(k)) for d,m,t,i,o,k in rows]
    model_totals={}
    for r in daily:model_totals[r['model']]=model_totals.get(r['model'],0)+r['total']
    ids,incomplete=report_metadata(db,end.timestamp() if closed_metadata is not None else None,now,include_end=True)
    if closed_metadata is not None:
        ids=ids|closed_metadata[0]
        incomplete=incomplete or closed_metadata[1]
    sessions=len(ids)
    messages=db.execute('SELECT COUNT(*) FROM messages WHERE stamp>=? AND stamp<?',(start.timestamp(),end.timestamp())).fetchone()[0]
    hours,hour_models=hourly_usage(db,start.timestamp(),end.timestamp())
    total=sum(r['total'] for r in daily)
    return dict(day=start.date().isoformat(),through=current.date().isoformat(),hours=hours,hour_models=hour_models,daily_models=daily,
                sessions=sessions,active_days=len({r['day'] for r in daily}),all_total=total,
                favorite_model=max(model_totals,key=model_totals.get) if model_totals else '暂无记录',
                messages=messages,yesterday_total=sum(hours),peak_hour=max(range(24),key=lambda h:hours[h]) if any(hours) else None,
                metadata_incomplete=incomplete)

def model_series(report,period='7d',bounds=None):
    report=report or {}
    # "day" identifies the completed daily report. The live chart runs through
    # the scan date, even when today's first recorded usage has not arrived.
    cutoff=report.get('through') or report.get('day') or date.today().isoformat()
    rows=[r for r in report.get('daily_models',[]) if r['day']<=cutoff]
    if bounds:first_day,last=bounds
    else:
        last=date.fromisoformat(cutoff)
        if period=='all':first_day=date.fromisoformat(min((r['day'] for r in rows),default=cutoff))
        else:first_day=last-timedelta(days=29 if period=='30d' else 6)
    first,end=first_day.isoformat(),last.isoformat()
    through=min(cutoff,end)
    rows=[r for r in rows if first<=r['day']<=through];totals={}
    groups,grouping=chart_groups(first_day,last,period)
    bins=[dict(start=a.isoformat(),end=b.isoformat(),values={},total=0) for a,b in groups]
    ends=[b['end'] for b in bins]
    # Assign each row once. The previous nested scan reformatted two dates for
    # every row in every bin, blocking the GUI on large local histories.
    day_bins={};daily_usage={}
    for r in rows:
        m=totals.setdefault(r['model'],dict(model=r['model'],total=0,input=0,output=0,known=True))
        m['total']+=r['total'];m['input']+=r['input'] or 0;m['output']+=r['output'] or 0;m['known']&=r['known']
        day=r['day']
        if day not in day_bins:day_bins[day]=bisect_left(ends,day)
        daily=daily_usage.setdefault(day,{})
        daily[r['model']]=daily.get(r['model'],0)+r['total']
        bucket=bins[day_bins[day]];values=bucket['values']
        values[r['model']]=values.get(r['model'],0)+r['total'];bucket['total']+=r['total']
    models=sorted(totals.values(),key=lambda m:(-m['total'],m['model']));total=sum(m['total'] for m in models)
    peak=None;model_peaks={}
    for daily in daily_usage.values():
        amount=sum(daily.values())
        peak=amount if peak is None else max(peak,amount)
        for model,value in daily.items():model_peaks[model]=max(value,model_peaks.get(model,0))
    days=max(1,(date.fromisoformat(through)-first_day).days+1)
    return dict(models=models,bins=bins,total=total,start=first,end=end,through=through,days=days,
                grouping=grouping,peak=peak,model_peaks=model_peaks)

def token_analogy(total,index=0):
    from book_reference import analogy
    return analogy(total,index)['sentence']
