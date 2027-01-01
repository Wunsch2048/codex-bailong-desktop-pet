"""Run tests in isolated child processes with optional same-candidate resume."""
import argparse,concurrent.futures,hashlib,json,os,platform,re,subprocess,sys,tempfile,time
from pathlib import Path
from build_local import ROOT,source_hashes,valid_result,atomic,sha
from storage_locations import install_root

# Qt invokes sys.excepthook instead of propagating Python slot failures to unittest.
CHILD=r"""
import faulthandler,sys,unittest,threading
module,budget=sys.argv[1:]
sys.argv=sys.argv[:1]
faulthandler.dump_traceback_later(int(budget)-10)
uncaught=[]
def failed(kind,error,tb):
    uncaught.append(True)
    sys.__excepthook__(kind,error,tb)
sys.excepthook=failed
threading.excepthook=lambda args:failed(args.exc_type,args.exc_value,args.exc_traceback)
suite=unittest.defaultTestLoader.loadTestsFromName(module)
result=unittest.TextTestRunner(verbosity=2).run(suite)
print('\nBAILONG_TEST_COUNT',result.testsRun,flush=True)
raise SystemExit(0 if result.testsRun and result.wasSuccessful() and not uncaught else 1)
"""

def run(path,log):
    began=time.monotonic()
    with tempfile.TemporaryDirectory(prefix='bl-') as folder:
        env=dict(os.environ,LOCALAPPDATA=folder,APPDATA=str(Path(folder)/'r'),CODEX_HOME=str(Path(folder)/'c'),
                 QT_QPA_PLATFORM='offscreen',PYTHONIOENCODING='utf-8',BAILONG_ISOLATED='1',
                 PYTHONDONTWRITEBYTECODE='1',TEMP=folder,TMP=folder,TMPDIR=folder)
        env.pop('BAILONG_CODEX_HOME',None)
        budget=150 if path.stem=='test_interaction_batch' else 75
        p=subprocess.Popen([sys.executable,'-B','-c',CHILD,path.stem,str(budget)],cwd=path.parent,
                           env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        try:
            output=p.communicate(timeout=budget)[0];rc=p.returncode
        except subprocess.TimeoutExpired:
            # Windows venv python.exe may own a child retaining the pipes.
            import psutil
            try:children=psutil.Process(p.pid).children(recursive=True)
            except psutil.Error:children=[]
            for child in reversed(children):
                try:child.kill()
                except psutil.Error:pass
            if p.poll() is None:p.kill()
            try:output=p.communicate(timeout=10)[0]
            except subprocess.TimeoutExpired as exc:output=exc.output or b''
            rc='timeout'
        log.write_bytes(output)
        count=re.findall(rb'(?m)^BAILONG_TEST_COUNT (\d+)\r?$',output)
        result=dict(module=path.stem,returncode=rc,seconds=round(time.monotonic()-began,2),
                    timeoutSeconds=budget,tests=int(count[0]) if len(count)==1 else 0,
                    logSha256=sha(log))
        if not valid_result(result):result['tail']=output[-4500:].decode('utf-8',errors='replace')
        return result

def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True).encode()).hexdigest()

def identity(phase,modules,sources,guard):
    from importlib.metadata import distributions
    packages=sorted((str(d.metadata['Name']),d.version) for d in distributions())
    return digest([str(ROOT.resolve()),phase,modules,sources,guard,platform.platform(),
                   sys.executable,sha(sys.executable),sys.version,sys.path,packages,
                   {k:v for k,v in os.environ.items() if k!='CODEX_TOOL_CALL_ID'}])

def load(path):
    try:
        value=json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value,dict) else {}
    except (OSError,ValueError):return {}

def reusable(previous,key,logs):
    if previous.get('key')!=key:return {}
    rows=previous.get('records')
    if not isinstance(rows,dict) or previous.get('checksum')!=digest([key,rows]):return {}
    return {name:row for name,path in logs.items() if valid_result(row:=rows.get(name))
            and row['module']==name and path.is_file() and row.get('logSha256')==sha(path)}

def scheduled(paths,durations,logs):
    # Pair long Qt journeys with short jobs while both queues have work.
    def cost(path):return durations.get(path.stem,{'test_interaction_batch':90,'test_desktop':28,
        'test_panel_transition':20,'test_large_card_layout':19,'test_edge_dock':18,
        'test_continuous_desktop':18,'test_drag_panel':17,'test_daily_report':15}.get(path.stem,1))
    paths=sorted(paths,key=cost)
    active={}
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        while paths or active:
            while paths and len(active)<2:
                path=paths.pop(0 if any(cost(p)>=10 for p in active.values()) else -1)
                active[pool.submit(run,path,logs[path.stem])]=path
            for task in concurrent.futures.wait(active,return_when=concurrent.futures.FIRST_COMPLETED).done:
                del active[task]
                yield task.result()

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase',nargs='?',default='current');parser.add_argument('tests',nargs='*')
    parser.add_argument('--resume-check',action='store_true')
    parser.add_argument('--patch-check',action='store_true')
    args=parser.parse_intermixed_args(argv);phase=args.phase
    if not re.fullmatch(r'[\w.-]+',phase):parser.error('Invalid phase')
    paths=sorted((ROOT/'app').glob('test_*.py'))
    paths += [ROOT/name for name in ('test_release_version.py','test_release_retention.py','test_local_workflow.py')]
    expected=sorted(p.stem for p in paths)
    unknown=set(args.tests)-set(expected)
    if unknown:parser.error('Unknown test modules: '+', '.join(sorted(unknown)))
    if args.patch_check:
        from build_local import PATCH_CORE
        if not PATCH_CORE.issubset(args.tests):parser.error('Patch checks require the release core')
    if args.tests:paths=[p for p in paths if p.stem in args.tests]
    modules=sorted(p.stem for p in paths)
    if not modules or len(set(expected))!=len(expected):parser.error('Empty or duplicate module list')
    here=ROOT/'本地实装/回归验收';here.mkdir(parents=True,exist_ok=True)
    report=here/f'{phase}-regressions.json';checkpoint=here/f'{phase}-progress.json'
    logs={name:here/f'{phase}-{name}.log' for name in modules}
    guard=install_root()/'installations.json'
    def manifest():return sha(guard) if guard.is_file() else None
    before=manifest()
    if before is not None:(here/f'{phase}-installation-manifest-backup.json').write_bytes(guard.read_bytes())
    initial=source_hashes();key=identity(phase,modules,initial,before)
    old=load(checkpoint)
    records=reusable(old,key,logs) if args.resume_check else {}
    resumed=sorted(records)
    durations={r['module']:r['seconds'] for r in load(report).get('records',[]) if valid_result(r) and type(r.get('seconds')) in (int,float)}
    def save():
        successes={k:v for k,v in records.items() if valid_result(v)}
        atomic(checkpoint,dict(key=key,records=successes,checksum=digest([key,successes])))
    atomic(report,dict(passed=False,phase=phase));save()
    for row in scheduled([p for p in paths if p.stem not in records],durations,logs):
        name=row['module'];records[name]=row
        if not valid_result(row):
            (here/f'{phase}-{name}-failed-{time.time_ns()}.log').write_bytes(logs[name].read_bytes())
        save()
        print(json.dumps({k:v for k,v in row.items() if k!='tail'}),flush=True)
    rows=[records[name] for name in modules]
    unchanged=source_hashes()==initial;guarded=manifest()==before
    if not unchanged or not guarded:atomic(checkpoint,{})
    failed=[r['module'] for r in rows if not valid_result(r)]
    scope='patch' if args.patch_check else 'full' if modules==expected else 'targeted'
    proof=dict(scope=scope,expectedModules=expected,phase=phase,
               sourceHashes=initial,sourceUnchangedDuringTests=unchanged,installationManifestUnchanged=guarded,
               modules=len(rows),tests=sum(r['tests'] for r in rows),passed=unchanged and guarded and not failed,
               records=rows,resumed=resumed)
    atomic(report,proof)
    print(json.dumps(dict(modules=len(rows),tests=proof['tests'],failed=failed,resumed=len(resumed))))
    return 0 if proof['passed'] else 1

if __name__=='__main__':raise SystemExit(main())
