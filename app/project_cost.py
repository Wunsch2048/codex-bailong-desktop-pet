"""Independent, incremental cost metadata. Never change the existing Token ledger."""
import hashlib,json,re,time,unicodedata,sqlite3
from bisect import bisect_right
from contextlib import closing
from datetime import date,datetime,timedelta
from pathlib import PureWindowsPath,Path
from token_calendar import counter
from report_dates import MONTH,WEEK,date_bounds,range_key

PRICE_VERSION='2027-01-02-standard-short-first-listing'
PRICE_SOURCE='https://developers.openai.com/api/docs/pricing'
# Current standard short-context USD per million. No generic model fallback.
# Verified launch prices cover usage before the first local price observation.
RATES={'gpt-6.3-astra':(8,.4,40),'gpt-6.2-astra':(8,.4,40),'gpt-6.2-sol':(2,.1,10),
       'gpt-6-astra':(10,1,50),'gpt-6.1-sol':(2,.1,10),
       'gpt-6.1-terra':(1,.05,5),'gpt-6-luna':(.1,.01,.5),
       'gpt-6-sol':(2,.2,10),'gpt-5.6-luna':(.2,.02,1.2)}
# Legacy models are still used in historical sessions. Verify their own model
# pages, not the four flagship rows shown by default on the pricing page.
RATE_SOURCES={name:'https://developers.openai.com/api/docs/models/'+name
              for name in ('gpt-6-sol','gpt-5.6-luna')}
RATE_SOURCES['gpt-6.3-astra']='https://openai.com/index/introducing-gpt-6-3-astra/'

def rate(model,prices=None,stamp=None,history=None,cached=None):
    if history is not None and stamp is not None:
        from official_api_prices import historical_rate
        return historical_rate(model,stamp,history,cached)
    from official_api_prices import applicable_rate,model_key
    table=RATES if prices is None else prices
    return applicable_rate(table.get(model if model in table else model_key(model)),cached)

def pricing_revision(prices=None,history=None):
    """Bind each projection to the entire price table, not just its label."""
    value=RATES if prices is None else prices
    if history is not None:value=dict(prices=value,history=history)
    return PRICE_VERSION+':'+hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()[:16]

def migrate(db):
    db.execute('CREATE TABLE IF NOT EXISTS cost_files(path TEXT PRIMARY KEY,offset INTEGER,state TEXT,archived INTEGER)')
    db.execute('''CREATE TABLE IF NOT EXISTS cost_events(id TEXT PRIMARY KEY,stamp REAL,session TEXT,project TEXT,
                model TEXT,tokens INTEGER,input INTEGER,cached INTEGER,output INTEGER,known INTEGER)''')
    db.execute('CREATE INDEX IF NOT EXISTS cost_project_stamp ON cost_events(project,stamp)')
    db.execute('CREATE TABLE IF NOT EXISTS cost_cursor(key TEXT PRIMARY KEY,value TEXT)')

def project_path(value):
    if not isinstance(value,str) or not value.strip():return ''
    value=value.replace('\\','/')
    if value.lower().startswith('//?/unc/'):value='//'+value[8:]
    elif value.startswith('//?/'):value=value[4:]
    # Windows paths are case insensitive; Linux and WSL paths retain case.
    if re.match(r'^[a-zA-Z]:[\\/]',value) or value.startswith('//'):
        return str(PureWindowsPath(value)).replace('\\','/').casefold()
    return value.rstrip('/') or '/'

def parse_line(line,state,path):
    if not any(k in line for k in (b'session_meta',b'turn_context',b'token_count',b'task_started',b'turn_started')):return None
    try:
        obj=json.loads(line);p=obj.get('payload') or {}
        if not isinstance(p,dict):return None
        kind=obj.get('type')
        if kind=='event_msg' and p.get('type') in ('task_started','turn_started'):
            state['turn']=str(p.get('turn_id') or p.get('id') or '')[:128];return None
        if kind=='session_meta':
            if state.get('header_seen'):return None  # later headers may be copied parent history
            state['header_seen']=True
            sid=p.get('id') or p.get('session_id')
            if isinstance(sid,str) and sid:state['session']=sid[:128]
            else:state['limited']=True
            state['project']=project_path(p.get('cwd'))
            state['model']=p.get('model') or ''
            state['fork']=bool(p.get('forked_from_id'))
            state['created']=obj.get('timestamp')
            from token_analytics import continuation
            if continuation(obj):
                base=p['history_base']
                state['history_base']={'thread_id':base['thread_id'],'end_byte_offset':base.get('end_byte_offset')}
            return None
        if kind=='turn_context':
            state['turn']=str(p.get('turn_id') or p.get('id') or state.get('turn') or '')[:128]
            state['project']=project_path(p.get('cwd')) or state.get('project','')
            state['model']=p.get('model') or state.get('model','')
            return None
        if kind!='event_msg' or p.get('type')!='token_count':return None
        info=p.get('info') or {};u=info.get('total_token_usage') or {}
        a,b,c=(counter(u.get(k)) for k in ('input_tokens','output_tokens','cached_input_tokens'))
        total=counter(u.get('total_tokens'))
        if total is None:total=a+b if a is not None and b is not None else None
        if total is None:
            state['limited']=True;state['unresolved_events']=state.get('unresolved_events',0)+1;return None
        previous=state.get('water');stamp=datetime.fromisoformat(str(obj.get('timestamp')).replace('Z','+00:00')).timestamp()
        state['last_stamp']=max(stamp,state.get('last_stamp',0))
        if state.get('fork') and state.get('created') and stamp<datetime.fromisoformat(state['created'].replace('Z','+00:00')).timestamp():
            state.update(water=total,a=a,b=b,c=c,inherited_baseline=True);return None
        da=a-state.get('a',0) if a is not None and state.get('a',0) is not None else None
        dbb=b-state.get('b',0) if b is not None and state.get('b',0) is not None else None
        dc=c-state.get('c',0) if c is not None and state.get('c',0) is not None else None
        delta=total-(previous or 0)
        state.update(water=total,a=a,b=b,c=c)
        if state.get('fork') and previous is None:
            from token_analytics import proven_fork_start,stamp_of
            created=stamp_of({'timestamp':state.get('created')})
            if not proven_fork_start(info,total,a,b,created,stamp):
                state['limited']=True;state['unresolved_events']=state.get('unresolved_events',0)+1;return None
        if delta<=0:
            if delta<0:state['limited']=True
            return None
        if previous is None and state.get('history_base'):
            from token_analytics import initial_delta
            delta,da,dbb,dc=initial_delta(info,total,a,b)
            if not delta:return None
        known=all(v is not None and v>=0 for v in (da,dbb,dc)) and da+dbb==delta and dc<=da
        model=p.get('model') or info.get('model') or state.get('model','')
        if not isinstance(model,str):model=''
        sid=state.get('session')
        if not sid:state['limited']=True;return None
        identity='v2:'+hashlib.sha256(json.dumps([sid,obj.get('timestamp'),total,a,b,c,delta,da,dc,dbb,model],separators=(',',':')).encode()).hexdigest()
        return (identity,stamp,sid,state.get('project',''),model,delta,da,dc,dbb,int(known))
    except (ValueError,TypeError,AttributeError,OverflowError):state['limited']=True
    return None


def scan(db,path,stop,deadline,audit=None):
    from project_cost_store import scan as scan_revision
    return scan_revision(db,path,stop,deadline,parse_line,audit)

def source_key(path,indexed):
    # Catalog entries are normally absolute. Resolve only possible aliases
    # (including directory junctions), not every known log on every slice.
    key=str(path)
    if key in indexed:return key
    try:return str(Path(path).resolve())
    except (OSError,RuntimeError,ValueError):return key

def update(db,files,stop=lambda:False,budget=.35):
    """Advance one sorted pass. Its frontier commits with the indexed rows."""
    from project_cost_store import migrate as migrate_sources,AuditBatch
    migrate(db);migrate_sources(db)
    paths=sorted(files,key=str)
    audit=AuditBatch(paths)
    saved=db.execute("SELECT value FROM cost_cursor WHERE key='pass_v1'").fetchone()
    # The legacy wrapping cursor has no end-of-pass information. Start fresh
    # once on upgrade. Never use a persisted path to open a file.
    last,errors,deferred='',0,False
    if saved:
        try:
            cursor=json.loads(saved[0])
            if (isinstance(cursor,list) and len(cursor)==3 and isinstance(cursor[0],str)
                and type(cursor[1]) is int and cursor[1]>=0 and type(cursor[2]) is bool):
                last,errors,deferred=cursor
        except (ValueError,TypeError):
            pass  # An unreadable progress marker only costs a fresh pass.
    deadline=time.monotonic()+budget
    paused=False
    for path in paths:
        if str(path)<=last:continue
        if stop() or time.monotonic()>=deadline:
            paused=True
            break
        try:
            if scan(db,path,stop,deadline,audit):
                # Resume a budgeted source first so its digest isn't evicted.
                if stop() or time.monotonic()>=deadline:
                    paused=True
                    break
                # Incomplete line or concurrent rewrite. Let the other logs
                # finish, then wait for the next poll instead of busy-looping.
                deferred=True
        except (OSError,ValueError):
            errors+=1
        last=str(path)
    if paused:
        value=json.dumps((last,errors,deferred),separators=(',',':'))
        if not saved or value!=saved[0]:
            db.execute("INSERT OR REPLACE INTO cost_cursor VALUES('pass_v1',?)",(value,))
    elif saved:
        db.execute("DELETE FROM cost_cursor WHERE key='pass_v1'")
    if not stop() and time.monotonic()<deadline:
        from index_maintenance import prune_slice
        prune_slice(db)
    pending=paused or deferred
    initial=False
    if pending:
        indexed={row[0] for row in db.execute('SELECT path FROM cost_source_active')}
        initial=any(source_key(path,indexed) not in indexed for path in paths)
    return dict(pending=pending,initial_pending=initial,syncing=pending and not initial,
                waiting_tail=deferred and not paused,errors=errors)

def cost_parts(a,c,b,prices):
    return [(a-c)*prices[0]/1e6,c*prices[1]/1e6,b*prices[2]/1e6]

def add_chart_cost(totals,model,tokens,usd):
    pair=totals.setdefault(model or '未识别模型',[0.,0])
    pair[0]+=usd;pair[1]+=tokens

class _CostTotals:
    """Keep numeric usage by price interval, not amounts bound to a price list."""
    def __init__(self,scope,selection,now,link,times,previous=None):
        self.scope=scope
        self.selection=selection
        self.through=now
        self.link=link
        self.boundaries=tuple(times[:bisect_right(times,now)])
        self.event=previous.event if previous else 0
        self.future=previous.future if previous else float('inf')
        # A failed transaction or a consumer changing a chart must not mutate
        # the previous committed sums. No individual events are cached.
        self.buckets={k:v.copy() for k,v in previous.buckets.items()} if previous else {}
        self._day_start=self._day_end=0

    def add(self,event,today):
        _,stamp,sid,project,model,tokens,a,c,b,known=event
        if stamp>self.through:
            self.future=min(self.future,stamp)
            return
        # Consecutive rows generally belong to the same local day. Compute
        # both midnights from the calendar so DST days need not last 24 hours.
        if self._day_start<=stamp<self._day_end:
            day=self._day
            hour=datetime.fromtimestamp(stamp).hour if day==today else None
        else:
            recorded=datetime.fromtimestamp(stamp);day=recorded.date().isoformat()
            hour=recorded.hour if day==today else None
            self._day=day
            try:
                midnight=recorded.replace(hour=0,minute=0,second=0,microsecond=0)
                self._day_start=midnight.timestamp()
                self._day_end=(midnight+timedelta(days=1)).timestamp()
            except (OSError,ValueError,OverflowError):
                self._day_start=self._day_end=0
        # A missing cache price is usable only for proven zero cached input.
        # Preserve that distinction through later price edits.
        key=(project,model,sid,day,bool(known),bisect_right(self.boundaries,stamp),
             bool(known and c==0),hour)
        sums=self.buckets.setdefault(key,[0,0,0,0])
        sums[0]+=tokens;sums[1]+=a or 0;sums[2]+=c or 0;sums[3]+=b or 0

    def priced(self,book,billable):
        buckets={};hours={}
        for (project,model,sid,day,known,slot,empty_cache,hour),values in self.buckets.items():
            applied=book.rate_at(model,slot,0 if empty_cache else None)
            key=(project,model,sid,day,known,applied)
            sums=buckets.setdefault(key,[0,0,0,0])
            for i,n in enumerate(values):sums[i]+=n
            if hour is not None and known and applied is not None and billable(sid,project):
                tokens,a,c,b=values
                add_chart_cost(hours.setdefault(str(hour),{}),model,tokens,sum(cost_parts(a,c,b,applied)))
        return buckets,hours


def _event_totals(db,now,midnight,selection,price_book,assignments,parents,cache):
    from project_cost_store import extends_selection,last_selected_link,links_old_event,revision_events,legacy_events
    from project_membership import root_session
    def billable(sid,project):
        root=root_session(sid,parents)
        entry=assignments.get(root) or assignments.get(sid)
        return bool(entry[0] if entry else project_path(project))

    today=midnight.date().isoformat()
    # Local midnight can precede the Windows timestamp epoch for early data.
    scope=(today,time.tzname,time.timezone,time.altzone,time.localtime(now).tm_isdst)
    link=last_selected_link(db) if selection and cache is not None else 0
    prior=cache.get('totals') if cache is not None else None
    # A new observation after the previous cutoff or a manual price change
    # needs only a fresh projection. An edit inside history can split a group.
    times=price_book.times
    if prior and (scope!=prior.scope or not prior.through<=now<prior.future
                  or prior.boundaries!=tuple(times[:bisect_right(times,prior.through)])
                  or not extends_selection(db,prior.selection,selection,prior.link)
                  or link<prior.link
                  or (link>prior.link and links_old_event(db,prior.link,prior.event))):
        prior=None
    totals=_CostTotals(scope,selection,now,link,times,prior)
    if prior is None or link!=prior.link:
        with closing(revision_events(db,prior.event if prior else None)) as rows:
            for row in rows:
                totals.event=row[0]
                totals.add(row[1:],today)
    if cache is not None:cache['totals']=totals
    # Apply the legacy fallback last, preserving the original summation order
    # even when a session transitions from legacy to a verified revision.
    with closing(legacy_events(db)) as rows:
        for row in rows:
            if cache is not None and totals is cache['totals']:
                totals=_CostTotals(scope,selection,now,link,times,totals)
            totals.add(row,today)
    return totals.priced(price_book,billable)


def snapshot(db,now,progress,files=None,home=None,calendar_range=None,*,cache=None):
    from cost_preferences import load as pricing_settings,prices as saved_prices,price_history as saved_history
    settings=pricing_settings()
    prices=saved_prices(settings);history=saved_history(settings);price_revision=pricing_revision(prices,history)
    from official_api_prices import PriceBook
    price_book=PriceBook(history)
    statuses={};limited=False;membership_health={};unresolved=0;metadata={}
    db.execute('CREATE TABLE IF NOT EXISTS cost_session_assignment(session TEXT PRIMARY KEY,project TEXT,archived INTEGER)')
    assignments={sid:(project,bool(archived)) for sid,project,archived in db.execute('SELECT * FROM cost_session_assignment')}
    archived_meta={sid:v[1] for sid,v in assignments.items()}
    catalog={};parents={}
    if home is not None:
        from project_membership import read_membership,root_session
        overrides,catalog,parents,metadata,membership_health=read_membership(home,db,cache)
        for sid,m in metadata.items():
            if 'archived' in m:archived_meta[sid]=bool(m['archived'])
            directory=(overrides[sid] or project_path(m.get('cwd'))) if sid in overrides else (assignments.get(sid,('',False))[0] if assignments.get(sid,('',False))[0].startswith('project:') else '') or project_path(m.get('cwd'))
            if directory or sid in overrides:
                archived=archived_meta.get(sid,False)
                changed=assignments.get(sid)!=(directory,archived);assignments[sid]=(directory,archived)
                if changed:db.execute('INSERT OR REPLACE INTO cost_session_assignment VALUES (?,?,?)',(sid,directory,int(archived)))
        for sid,directory in overrides.items():
            directory=directory or project_path(metadata.get(sid,{}).get('cwd'))
            a=archived_meta.get(sid,False)
            if assignments.get(sid)!=(directory,a):db.execute('INSERT OR REPLACE INTO cost_session_assignment VALUES (?,?,?)',(sid,directory,int(a)))
            assignments[sid]=(directory,a)
    from project_cost_store import file_metadata
    sources=list(file_metadata(db))
    present=None
    if files is not None:
        indexed={path for path,_,_ in sources}
        present={source_key(p,indexed) for p in files}
    for path,state,archived in sources:
        meta=json.loads(state);sid=meta.get('session')
        if sid and sid not in assignments and meta.get('project'):assignments[sid]=(project_path(meta['project']),bool(archived))
        if sid and (present is None or path in present):statuses.setdefault(sid,[]).append(bool(archived))
        limited=limited or bool(meta.get('limited'))
        unresolved+=meta.get('unresolved_events',0)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='cost_source_work'").fetchone():
        for (raw,) in db.execute('SELECT state FROM cost_source_work'):
            stage=json.loads(raw);limited=limited or bool(stage.get('limited'))
    if not membership_health.get('projects',True) and any(p.startswith('project:') for p,a in assignments.values()):limited=True
    parent_conflicts=sum(1 for sid in parents if root_session(sid,parents)==sid)
    limited=limited or bool(parent_conflicts)
    result={}
    current=datetime.fromtimestamp(now);midnight=current.replace(hour=0,minute=0,second=0,microsecond=0)
    from project_cost_store import select_sources
    selection,conflicts=select_sources(db,prepare=False,cache=cache)
    limited=limited or bool(conflicts)
    revisions={}
    from project_membership import root_session
    from session_read_state import conversation_display_name
    for sid,revision,offset,fp in db.execute('SELECT a.session,a.revision,a.offset,a.fingerprint FROM cost_source_active a JOIN temp.cost_selected_source s ON a.path=s.path AND a.revision=s.revision'):
        revisions.setdefault(root_session(sid,parents),[]).append((sid,offset,json.loads(fp).get('digest','')))
    revisions={sid:hashlib.sha256(json.dumps(sorted(values),separators=(',',':')).encode()).hexdigest()[:20] for sid,values in revisions.items()}
    buckets,chart_hours=_event_totals(db,now,midnight,selection,price_book,assignments,parents,cache)
    chart_days={}
    today=current.date().isoformat()
    # A missing thread and missing rollout leave historical usage, but no
    # current evidence that its old working directory is still its project.
    # Only apply this when both sources were available for comparison.
    check_missing = present is not None and membership_health.get('threads')
    live_roots = {root_session(sid,parents) for sid in metadata.keys() | statuses.keys()} if check_missing else set()
    unassigned='unassigned:'
    projectless=set(membership_health.pop('projectless_ids',()))
    scratch_root=project_path(str(Path.home()/'Documents'/'Codex'))
    grouped=[]
    for (project,model,sid,day,known,applied),values in buckets.items():
        root=root_session(sid,parents)
        entry=assignments.get(root) or assignments.get(sid)
        path=entry[0] if entry else project_path(project)
        original_path=path
        if check_missing and root not in live_roots:
            path=''
        elif path and not path.startswith('project:'):
            relative=path.removeprefix(scratch_root+'/')
            date_folder,separator,leaf=relative.partition('/')
            scratch=(relative!=path and separator and leaf and
                     len(date_folder)==10 and date_folder[4]==date_folder[7]=='-' and
                     date_folder.replace('-','').isdigit())
            if root in projectless or scratch:
                path=unassigned
        grouped.append((path,model,root,day,*values,known,original_path,(sid,project),applied))
        if known and applied is not None and original_path:
            tokens,a,c,b=values
            add_chart_cost(chart_days.setdefault(day,{}),model,tokens,sum(cost_parts(a,c,b,applied)))
    project_archives={}
    for path,model,sid,*_ in grouped:
        archived=archived_meta.get(sid,bool(statuses.get(sid)) and all(statuses[sid]))
        project_archives[path]=project_archives.get(path,True) and archived
    yesterday=(midnight-timedelta(days=1)).strftime('%Y-%m-%d')
    ranges=[('all','',''),('30d',(midnight-timedelta(days=29)).date().isoformat(),''),
            ('7d',(midnight-timedelta(days=6)).date().isoformat(),''),('yesterday',yesterday,yesterday)]
    cutoff=current.date()
    calendar_ranges=[date_bounds(period,cutoff) for period in (MONTH,WEEK)]
    if calendar_range:calendar_ranges.append(calendar_range)
    for first,last in dict.fromkeys(calendar_ranges):
        ranges.append((range_key((first,last)),first.isoformat(),min(last.isoformat(),today)))
    for period,start,end in ranges:
        projects={}
        for path,model,sid,day,tokens,a,c,b,known,original_path,source,applied in grouped:
            if day<start or (end and day>end):continue
            display=dict(name='未归属项目',path='') if path==unassigned else catalog.get(path,{})
            name=display.get('name') or (PureWindowsPath(path).name if path else '未识别项目') or path
            p=projects.setdefault(path,dict(id=path,name=name,path=display.get('path',path),tokens=0,cost=0.,parts=[0.,0.,0.],pending_tokens=0,pending_reasons={},sessions=set(),models=set(),archived=True,model_usage={},session_usage={}))
            p['tokens']+=tokens;p['sessions'].add(sid);p['models'].add(model or '未识别模型')
            m=p['model_usage'].setdefault(model or '未识别模型',dict(model=model or '未识别模型',tokens=0,cost=0.,pending_tokens=0,pending_reasons={}))
            m['tokens']+=tokens
            title=' '.join((conversation_display_name(metadata.get(sid,{})) or ('会话 '+sid[-8:])).split())[:240]
            session=p['session_usage'].setdefault(sid,dict(id=sid,name=title,tokens=0,cost=0.,pending_tokens=0,detail_revision=revisions.get(sid,'')))
            if path==unassigned:session['directory']=original_path
            session['tokens']+=tokens
            p['archived']=project_archives[path]
            model_prices=applied
            if not path and original_path:
                p.setdefault('priced_history_sources',set()).add(source)
            if not known or model_prices is None or not original_path:
                # Exclusive reasons keep their sum equal to pending_tokens.
                reason='incomplete_counts' if not known else 'unknown_model' if model_prices is None else 'unknown_project'
                for row in (p,m):
                    row['pending_tokens']+=tokens;row['pending_reasons'][reason]=row['pending_reasons'].get(reason,0)+tokens
                session['pending_tokens']+=tokens
                continue
            parts=cost_parts(a,c,b,model_prices)
            p['parts']=[x+y for x,y in zip(p['parts'],parts)];p['cost']+=sum(parts)
            m['cost']+=sum(parts)
            session['cost']+=sum(parts)
        for p in projects.values():
            for row in [p,*p['model_usage'].values()]:
                row['priced_tokens']=row['tokens']-row['pending_tokens']
                row['price_coverage']=row['priced_tokens']/row['tokens'] if row['tokens'] else None
            p['session_ids']=sorted(p['sessions']);p['sessions']=len(p['sessions']);p['models']=sorted(p['models']);p['cost']=round(p['cost'],6)
            p['model_usage']=sorted(p['model_usage'].values(),key=lambda v:-v['cost'])
            p['session_usage']=sorted(p['session_usage'].values(),key=lambda v:-v['cost'])
        result[period]=sorted(projects.values(),key=lambda p:-p['cost'])
    return dict(ranges=result,chart_cost=dict(days=chart_days,hours=chart_hours,day=today,currency=settings['currency'],fx=settings['fx']),today=today,yesterday=yesterday,calendar_days=sorted({day for _,_,_,day,*_ in grouped}),**progress,limited=limited,unresolved_events=unresolved,source_conflicts=conflicts,parent_conflicts=parent_conflicts,membership_health=membership_health,price_version=PRICE_VERSION,price_revision=price_revision,price_table=prices,price_history=history,price_source=PRICE_SOURCE,checked=now)

def search_rows(data,period='all',query='',archive='active'):
    def norm(s):return unicodedata.normalize('NFKC',s).casefold().replace('\\','/')
    words=norm(query).split()
    return [p for p in (data or {}).get('ranges',{}).get(period,[]) if
            (archive=='all' or p['archived']==(archive=='archived')) and
            (not words or all(w in norm(' '.join([p['name'],p['path'],*(s.get('directory','') for s in p.get('session_usage',[]))])) for w in words))]
