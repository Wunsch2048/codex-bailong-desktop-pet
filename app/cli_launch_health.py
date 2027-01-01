"""Back off transient CLI launches. Native crashes require an explicit retry or a new binary."""
import hashlib,json,os,threading,time
from pathlib import Path
from storage_locations import data_dir

_LOCK=threading.RLock()
_MEMORY={}
STARTUP_ERRORS={'cli_native_exit','cli_startup_failed','cli_startup_timeout','cli_startup_blocked'}

def state_path(path=None):
    if path is False:return None
    return Path(path) if path is not None else data_dir()/'quota-cli-startup.json'

def identity(executable):
    path=Path(executable).resolve()
    try:st=path.stat();stamp=(st.st_size,st.st_mtime_ns)
    except OSError:stamp=(None,None)
    return hashlib.sha256(repr((str(path).casefold(),stamp)).encode()).hexdigest()

def load(path=None):
    path=state_path(path)
    if path is None:return {}
    try:
        data=json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data,dict) and data.get('code') in STARTUP_ERRORS else {}
    except (OSError,ValueError):return dict(_MEMORY.get(str(path),{}))

def save(data,path=None):
    path=state_path(path)
    if path is None:return
    with _LOCK:
        if len(_MEMORY)>=4 and str(path) not in _MEMORY:_MEMORY.pop(next(iter(_MEMORY)))
        _MEMORY[str(path)]=dict(data)
    try:
        with _LOCK:
            path.parent.mkdir(parents=True,exist_ok=True);temp=path.with_suffix('.tmp')
            temp.write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8');os.replace(temp,path)
    except OSError:pass

TRANSIENT={'cli_startup_failed','cli_startup_timeout'}
RETRY_DELAYS=(120,240,480,900)

def _failures(data):
    count=data.get('failures',1)
    return min(len(RETRY_DELAYS),max(1,count)) if type(count) is int else 1

def record(executable,code,exit_code=None,path=None,phase='launch'):
    key=identity(executable)
    with _LOCK:
        old=load(path)
        repeated=(old.get('identity')==key and old.get('code') in TRANSIENT and code in TRANSIENT)
        count=min(len(RETRY_DELAYS),_failures(old)+1) if repeated else 1
        save(dict(identity=key,executable=str(Path(executable).resolve()),code=code,
                  exit_code=exit_code,phase=phase,time=time.time(),failures=count),path)

def blocked(executable,path=None):
    data=load(path)
    if data.get('identity')!=identity(executable):return False
    if data.get('code') not in TRANSIENT:return True
    when=data.get('time')
    return type(when) in (float,int) and 0<=time.time()-when<RETRY_DELAYS[_failures(data)-1]
