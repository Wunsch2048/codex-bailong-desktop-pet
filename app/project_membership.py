"""Read portable desktop membership by session ID; paths are never membership lists."""
import json,sqlite3,time
from pathlib import Path
from contextlib import closing

def parent_of(source):
    if isinstance(source,str):
        try:source=json.loads(source)
        except (ValueError,TypeError):return None
    if not isinstance(source,dict):return None
    child=source.get('subagent')
    if not isinstance(child,dict):return None
    spawn=child.get('thread_spawn') or child.get('threadSpawn') or child
    if isinstance(spawn,dict):return spawn.get('parent_thread_id') or spawn.get('parentThreadId')

def _review_parents(home,children,threads):
    """Guardian threads can lack a spawn edge. Require one owner for every root turn."""
    if not children:return {}
    try:
        uri=(home/'thread_history_1.sqlite').resolve().as_uri()+'?mode=ro'
        with closing(sqlite3.connect(uri,uri=True,timeout=.1)) as db:
            db.execute('BEGIN')
            # Only read turn identifiers, never item_json or conversation text.
            roots={}
            pending=list(children)
            for start in range(0,len(pending),256):
                batch=pending[start:start+256]
                keys=','.join('?' for _ in batch)
                for sid,turn in db.execute(f'SELECT thread_id,root_turn_id FROM thread_turns WHERE thread_id IN ({keys})',batch):
                    roots.setdefault(sid,set()).add(turn)
            turns={turn for ids in roots.values() for turn in ids if turn}
            if not turns:return {}
            db.execute('CREATE TEMP TABLE review_roots(turn TEXT PRIMARY KEY) WITHOUT ROWID')
            db.executemany('INSERT INTO review_roots VALUES(?)',((turn,) for turn in turns))
            owners={}
            for parent,turn in db.execute('SELECT thread_id,turn_id FROM thread_turns WHERE turn_id IN (SELECT turn FROM review_roots)'):
                owners.setdefault(turn,set()).add(parent)
            result={}
            for child,ids in roots.items():
                if not all(turn and len(owners.get(turn,()))==1 for turn in ids):continue
                matches=set().union(*(owners[turn] for turn in ids))
                if len(matches)!=1:continue
                parent=matches.pop()
                if parent in threads and parent!=child and threads[parent].get('thread_source')!='guardian_review':
                    result[child]=parent
            return result
    except (OSError,sqlite3.Error):
        return {}

def _desktop_projects(db):
    """Recent desktop versions keep the project catalogue in state_5.sqlite."""
    try:
        return list(db.execute('''SELECT p.id,p.name,
            (SELECT r.path FROM project_roots r WHERE r.project_id=p.id ORDER BY r.position LIMIT 1)
            FROM projects p'''))
    except sqlite3.Error:
        return []  # Older versions only have the JSON catalogue.

def read_membership(home,ledger,cache=None):
    from project_cost import project_path
    ledger.execute('CREATE TABLE IF NOT EXISTS cost_project_catalog(id TEXT PRIMARY KEY,name TEXT,path TEXT)')
    ledger.execute('CREATE TABLE IF NOT EXISTS cost_parent(session TEXT PRIMARY KEY,parent TEXT)')
    catalog={key:dict(name=name,path=path) for key,name,path in ledger.execute('SELECT * FROM cost_project_catalog')}
    parents=dict(ledger.execute('SELECT * FROM cost_parent'));overrides={};metadata={};health=dict(projects=False,threads=False)
    home=Path(home);removed=set();explicit=set()
    try:
        state=json.loads((home/'.codex-global-state.json').read_text(encoding='utf-8'))
        projects=state.get('local-projects')
        assignments=state.get('thread-project-assignments')
        if not isinstance(projects,dict) or not isinstance(assignments,dict):raise ValueError('Unsupported membership format')
        health['projects']=True
        projectless=state.get('projectless-thread-ids')
        health['projectless_ids']=[sid for sid in projectless if isinstance(sid,str)] if isinstance(projectless,list) else []
        health['projectless_ids'].extend(
            sid for sid,value in assignments.items()
            if value is None or isinstance(value,dict) and 'projectId' in value and value['projectId'] is None
        )
        explicit.update(assignments);explicit.update(health['projectless_ids'])
        for key,p in projects.items():
            if not isinstance(p,dict):continue
            roots=p.get('rootPaths') or [];root=next((r for r in roots if isinstance(r,str) and r.strip()),'')
            item=dict(name=str(p.get('name') or root or key),path=project_path(root))
            identity='project:'+key
            if catalog.get(identity)!=item:
                catalog[identity]=item;ledger.execute('INSERT OR REPLACE INTO cost_project_catalog VALUES (?,?,?)',(identity,item['name'],item['path']))
        for sid,a in assignments.items():
            key=a.get('projectId') if isinstance(a,dict) else a if isinstance(a,str) else None
            if key and key in projects and 'project:'+key in catalog:overrides[sid]='project:'+key
            elif a is None or (isinstance(a,dict) and 'projectId' in a and a['projectId'] is None):overrides[sid]=None
        # The JSON map may only cover the old desktop projects. Defer revocation
        # until the current thread's own project ID has also been checked.
        if ledger.execute("SELECT 1 FROM sqlite_master WHERE name='cost_session_assignment'").fetchone():
            for sid,project in ledger.execute('SELECT session,project FROM cost_session_assignment'):
                if project.startswith('project:') and sid not in assignments:removed.add(sid)
    except (OSError,ValueError,TypeError,AttributeError):pass
    try:
        with closing(sqlite3.connect((home/'state_5.sqlite').resolve().as_uri()+'?mode=ro',uri=True,timeout=.1)) as db:
            db.execute('BEGIN')
            cols={r[1] for r in db.execute('PRAGMA table_info(threads)')}
            fields=[k for k in ('id','cwd','name','title','archived','source','agent_path','attached_thread_parent_id','project_id','thread_source') if k in cols]
            if 'id' in fields:
                if 'project_id' in fields:
                    for pid,name,path in _desktop_projects(db):
                        if not isinstance(pid,str) or not pid:continue
                        key='project:'+pid
                        if health['projects'] and pid in projects:continue
                        directory=project_path(path)
                        item=dict(name=str(name or Path(directory).name or pid),path=directory)
                        if catalog.get(key)!=item:
                            catalog[key]=item
                            ledger.execute('INSERT OR REPLACE INTO cost_project_catalog VALUES (?,?,?)',(key,item['name'],item['path']))
                from session_read_state import is_subagent_metadata
                reviews=set()
                for row in db.execute('SELECT '+','.join(fields)+' FROM threads'):
                    m=dict(zip(fields,row));sid=m['id'];metadata[sid]=m
                    pid=m.get('project_id')
                    if sid not in overrides and isinstance(pid,str) and pid:
                        key='project:'+pid
                        if key not in catalog:
                            path=project_path(m.get('cwd'));catalog[key]=dict(name=Path(path).name or pid,path=path)
                        overrides[sid]=key
                    if is_subagent_metadata(m):
                        parent=parent_of(m.get('source')) or m.get('attached_thread_parent_id')
                        if isinstance(parent,str) and parent!=sid and parents.get(sid)!=parent:
                            parents[sid]=parent;ledger.execute('INSERT OR REPLACE INTO cost_parent VALUES (?,?)',(sid,parent))
                        elif (m.get('thread_source')=='guardian_review' and not parent and sid not in parents
                              and not pid and sid not in explicit):
                            reviews.add(sid)
                health['threads']=True
        if health['threads'] and reviews:
            # Retry missing evidence on the regular scans, not on every price
            # edit or calendar click. New threads bypass the negative cache.
            previous=(cache or {}).get('unresolved_reviews')
            if not previous or previous[:2]!=(reviews,metadata.keys()) or time.monotonic()>=previous[2]:
                for child,parent in _review_parents(home,reviews,metadata).items():
                    if root_session(parent,parents)==child:continue
                    parents[child]=parent
                    ledger.execute('INSERT OR REPLACE INTO cost_parent VALUES (?,?)',(child,parent))
                if cache is not None:
                    cache['unresolved_reviews']=(frozenset(reviews-parents.keys()),frozenset(metadata),time.monotonic()+120)
            # A helper's working directory alone is not a project assignment.
            health.setdefault('projectless_ids',[]).extend(reviews-parents.keys())
    except (OSError,sqlite3.Error,ValueError):pass
    if health['threads'] or not (home/'state_5.sqlite').exists():
        for sid in removed:overrides.setdefault(sid,None)
    return overrides,catalog,parents,metadata,health

def root_session(sid,parents):
    seen=set();current=sid
    while current in parents:
        if current in seen:return sid
        seen.add(current);current=parents[current]
    return current
