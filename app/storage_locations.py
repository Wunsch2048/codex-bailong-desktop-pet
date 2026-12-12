"""Explicit install/material locations and verified background tree migration."""
import hashlib,json,os,re,shutil,stat,sys,time,uuid
from pathlib import Path,PurePosixPath

MARKER='.bailong-storage.json'

REGISTRY=r'Software\Microsoft\Windows\CurrentVersion\Uninstall\BailongEnhanced'
_bound_data=None

def default_data_dir(fallback=None):
    from platform_paths import data_dir
    return data_dir(fallback)


def data_dir(fallback=None):
    return _bound_data or default_data_dir(fallback)


def _registration():
    if sys.platform!='win32' or os.environ.get('BAILONG_ISOLATED')=='1':return None,None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,REGISTRY) as key:
            root=winreg.QueryValueEx(key,'InstallLocation')[0]
            try:data=winreg.QueryValueEx(key,'DataLocation')[0]
            except FileNotFoundError:data=None
        if not isinstance(root,str) or not Path(root).is_absolute():return None,None
        if data is not None and (not isinstance(data,str) or not Path(data).is_absolute()):return None,None
        return Path(root),Path(data) if data else None
    except (OSError,ValueError,TypeError,KeyError):return None,None


def reparse(path):
    try:info=Path(path).lstat()
    except (FileNotFoundError,NotADirectoryError):return False
    return bool(getattr(info,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT or stat.S_ISLNK(info.st_mode))


def _existing_directory(path):
    """Resolve a single directory junction at an already selected application boundary."""
    if not reparse(path):return plain(path)
    plain(path.parent)
    if not path.is_junction():raise ValueError('应用目录只支持本地 NTFS 目录联接')
    target=Path(os.readlink(path).removeprefix('\\\\?\\'))
    if len(target.drive)!=2 or not target.is_absolute():raise ValueError('应用目录联接目标必须是本地目录')
    target=plain(target)
    if not target.is_dir():raise ValueError('应用目录联接目标不存在')
    return target


def existing_program(root):
    from deployment_state import owned_destination
    program=_existing_directory(root)
    manifest=plain(program/'installations.json')
    try:
        record=json.loads(manifest.read_text(encoding='utf-8'))
        current=record['current']
        if not isinstance(current,str) or not re.fullmatch(r'\d+\.\d+\.\d+-[A-Za-z0-9-]+',current):raise ValueError
        if not isinstance(record['versions'],list) or current not in record['versions']:raise ValueError
        if plain(owned_destination(program,current)/'BailongEnhanced.exe').is_file():return program
    except (OSError,ValueError,TypeError,KeyError,RecursionError):pass
    raise ValueError('目录联接缺少可核验的白龙安装记录')


def deployment_program(path):
    path=Path(path).absolute()
    if not reparse(path):return plain(path)
    default=default_data_dir().parent/'Programs/BailongEnhanced'
    if os.environ.get('BAILONG_ISOLATED')=='1' or path not in (default,registered_install_root()):
        raise ValueError('部署路径不能是链接或目录联接')
    return existing_program(path)


def _known_data(root):
    for name in ('token-usage.sqlite3','codex-watch-state.json','codex-connection-check.json'):
        if plain(root/name).is_file():return True
    for entry in root.glob('token-usage-source-*.sqlite3'):
        if re.fullmatch(r'token-usage-source-[0-9a-f]{16}\.sqlite3',entry.name) and plain(entry).is_file():return True
    settings=plain(root/'settings.json')
    try:
        with settings.open('rb') as stream:value=json.loads(stream.read(1024*1024))
        return isinstance(value,dict) and value.get('schema')==2 and {'ui_animation_mode','bubble_mode'}<=value.keys()
    except (OSError,ValueError,RecursionError):return False


def _paired_data(path,program):
    physical=_existing_directory(path)
    if program.is_relative_to(physical) or physical.is_relative_to(program):
        raise ValueError('程序目录和用户数据目录不能相互包含')
    if reparse(path) and not _known_data(physical):raise ValueError('目录联接目标缺少可核验的白龙用户数据')
    return physical


def deployment_data(path,root):
    path=Path(path).absolute()
    if not reparse(path):return plain(path)
    if os.environ.get('BAILONG_ISOLATED')=='1':raise ValueError('部署路径不能是链接或目录联接')
    registered=registered_install_root()
    _,bound=_registration()
    if path!=default_data_dir() and (path!=bound or registered is None):
        raise ValueError('部署路径不能是链接或目录联接')
    default=default_data_dir().parent/'Programs/BailongEnhanced'
    program=existing_program(root)
    if not any(program==_existing_directory(entry) for entry in (registered,default) if entry is not None):
        raise ValueError('用户数据联接未绑定到这套安装')
    return _paired_data(path,program)


def configure_data_environment():
    """Bind the managed executable (or staged updater) to its own user data."""
    global _bound_data
    if sys.platform!='win32' or not getattr(sys,'frozen',False) or os.environ.get('BAILONG_ISOLATED')=='1':return None
    exe=Path(sys.executable).absolute()
    registered,bound=_registration()
    default=default_data_dir()
    try:
        if exe.parent.parent.name=='versions':
            entry=exe.parent.parent.parent
            program=deployment_program(entry)
            plain(program/exe.relative_to(entry))
            if registered is not None and _existing_directory(registered)==program:
                selected=bound or default
            elif program==deployment_program(default.parent/'Programs/BailongEnhanced'):
                selected=default
            else:return None
            if selected.name.casefold()!='bailongenhanced' and not (reparse(default) and _existing_directory(default)==selected):
                return None
            if reparse(selected):program=existing_program(program)
            _bound_data=_paired_data(selected,program)
            if selected!=default and not reparse(selected) and selected.name.casefold()=='bailongenhanced':
                os.environ['LOCALAPPDATA']=str(_bound_data.parent)
        elif '--apply-program-update' in sys.argv:
            # A verified program can be launched outside the installed tree,
            # while the Store host and the installer see different LocalAppData.
            if registered is not None and bound is not None and len(exe.parents)>4:
                stage_data=exe.parents[4]
                relative=exe.relative_to(stage_data).parts
                if (relative[0]=='updates' and re.fullmatch(r'\d+\.\d+\.\d+',relative[1])
                        and relative[2:]==('program','source','BailongEnhanced.exe')
                        and plain(stage_data)==_existing_directory(bound)):
                    plain(exe)  # A substituted stage must still fail verification.
                    program=existing_program(registered) if reparse(bound) else _existing_directory(registered)
                    _bound_data=_paired_data(bound,program)
                    return _bound_data
            root=registered_install_root() or default.parent/'Programs/BailongEnhanced'
            _bound_data=deployment_data(default,root)
        else:return None
        return _bound_data
    except (OSError,ValueError,TypeError):return None


def registered_install_root():
    root,bound=_registration()
    if root is None:return None
    default=default_data_dir().parent/'Programs/BailongEnhanced'
    try:
        if bound is not None:
            if _existing_directory(bound)!=_existing_directory(data_dir()):return None
        elif root!=default:return None
        if reparse(root) or root.name.casefold()!='bailongenhanced':existing_program(root)
        else:plain(root)
        return root
    except (OSError,ValueError,TypeError):return None


def install_root():
    default=default_data_dir().parent/'Programs/BailongEnhanced'
    if os.environ.get('BAILONG_ISOLATED')=='1':return default
    exe=Path(sys.executable).absolute()
    if getattr(sys,'frozen',False) and exe.parent.parent.name=='versions':
        root=exe.parent.parent.parent
    else:root=registered_install_root() or default
    try:return deployment_program(root) if reparse(root) else root
    except (OSError,ValueError):return root


def program_aliases(root):
    root=Path(root)
    registered,_=_registration()
    default=default_data_dir().parent/'Programs/BailongEnhanced'
    for entry in dict.fromkeys((registered,default)):
        if entry is not None and entry!=root:
            try:
                if reparse(entry) and deployment_program(entry)==root:yield entry
            except (OSError,ValueError):pass


def registered_data_entry(physical):
    """Keep the known logical name so older binaries and launch hosts find the same data."""
    _,bound=_registration()
    for path in (bound,default_data_dir()):
        if path is not None:
            try:
                if _existing_directory(path)==physical:return path
            except (OSError,ValueError):pass
    return physical


def material_root(state):
    state=Path(state);path=state/'material-location.json'
    if not path.exists():return state/'materials'
    value=json.loads(path.read_text(encoding='utf-8'))
    p=Path(value['path'])
    if value.get('schema')!=1 or not p.is_absolute():raise ValueError('动画目录配置无效')
    plain(p)
    return p

def save_material_root(state,path):
    from desktop_core import atomic_json
    path=plain(path)
    atomic_json(Path(state)/'material-location.json',dict(schema=1,path=str(path)))

def system_alias(p):
    """macOS only: rewrite Apple's fixed /var, /tmp and /etc aliases to /private; every other path and platform is returned unchanged.

    Temporary and per-user cache folders live under /var on macOS, so the link checks
    below would reject them all. User-created links are not followed here.
    """
    if sys.platform=='darwin':
        for alias in ('/var','/tmp','/etc'):
            base=Path(alias)
            if p==base or base in p.parents:
                # Rewrite only when the alias really is Apple's link to /private; otherwise keep the path as given.
                target=Path('/private')/base.name
                return target/p.relative_to(base) if base.resolve()==target else p
    return p

def plain(path):
    p=system_alias(Path(path).absolute())
    if not p.is_absolute() or p==Path(p.anchor) or '..' in p.parts:raise ValueError('请选择独立的应用文件夹')
    for part in (p,*p.parents):
        if reparse(part):raise ValueError('目录不能是符号链接或目录联接')
    return p.parent.resolve()/p.name

def destination(path,kind,source=None):
    p=plain(path)
    if source:
        old=plain(source)
        if p==old or p.is_relative_to(old) or old.is_relative_to(p):raise ValueError('新旧目录不能相同或相互包含')
    state=plain(data_dir())
    if kind=='program' and (p.is_relative_to(state) or state.is_relative_to(p)):raise ValueError('程序目录不能包含用户数据目录')
    if p.exists() and any(p.iterdir()):
        try:marker=json.loads((p/MARKER).read_text(encoding='utf-8'))
        except (OSError,ValueError):raise ValueError('请选择空文件夹，避免覆盖已有文件') from None
        if marker.get('kind')!=kind or marker.get('source')!=str(Path(source).absolute() if source else ''):
            raise ValueError('目标文件夹已被其他内容占用')
    return p

def digest(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()

def copy_tree(source,target,kind,cancel=lambda:False,progress=lambda *a:None):
    """No source removal here. Retain partial owned destinations for safe retry."""
    source=plain(source);target=destination(target,kind,source)
    records=[];directories=[]
    if source.exists():
        for folder,children,files in os.walk(source,followlinks=False):
            base=plain(folder);directories.append(base.relative_to(source).as_posix())
            for name in children:plain(base/name)
            for name in files:
                p=plain(base/name)
                if p==source/MARKER:continue
                s=p.stat();records.append((p.relative_to(source).as_posix(),s.st_size,s.st_mtime_ns,s.st_dev,s.st_ino))
    total=sum(x[1] for x in records)
    target.mkdir(parents=True,exist_ok=True)
    from desktop_core import atomic_json
    atomic_json(target/MARKER,dict(schema=1,kind=kind,source=str(source),target=str(target)))
    physical={((d,i) if i else name):size for name,size,mtime,d,i in records}
    if shutil.disk_usage(target).free<sum(physical.values())+16*1024*1024:raise OSError('目标磁盘剩余空间不足')
    copied=[];links={};done=0
    for name,size,mtime,device,inode in records:
        if cancel():raise InterruptedError('目录迁移已取消，原目录继续保留')
        src=plain(source/name);dst=plain(target/name);dst.parent.mkdir(parents=True,exist_ok=True)
        before=src.stat();sha=digest(src)
        if (before.st_size,before.st_mtime_ns)!=(size,mtime):raise OSError('迁移期间源文件已变化，请重试')
        if not dst.is_file() or dst.stat().st_size!=size or digest(dst)!=sha:
            temp=dst.with_name(dst.name+'.moving-'+uuid.uuid4().hex)
            key=(device,inode) if inode else None
            if key in links:
                try:os.link(links[key],temp)
                except OSError:shutil.copy2(src,temp)
            else:shutil.copy2(src,temp)
            os.replace(temp,dst)
        if digest(dst)!=sha or digest(src)!=sha:raise OSError('迁移校验失败，原目录已保留')
        if inode:links[(device,inode)]=dst
        copied.append(dict(path=name,bytes=size,sha256=sha));done+=size;progress(done,total,'moving')
    return dict(schema=1,kind=kind,source=str(source),target=str(target),files=copied,directories=directories)

def clean_source(plan):
    """Only delete unchanged files listed in the user's confirmed migration."""
    source=plain(plan['source']);target=plain(plan['target'])
    if source==target or source.is_relative_to(target) or target.is_relative_to(source):raise ValueError('迁移目录相互包含')
    marker=json.loads((target/MARKER).read_text(encoding='utf-8'))
    if marker.get('source')!=str(source) or marker.get('kind')!=plan['kind']:raise ValueError('迁移凭证不匹配')
    for name in [*[item['path'] for item in plan['files']],*plan['directories']]:
        rel=PurePosixPath(name)
        if rel.is_absolute() or '..' in rel.parts or '\\' in name or ':' in name:raise ValueError('迁移路径无效')
    for item in plan['files']:
        rel=PurePosixPath(item['path'])
        if rel.is_absolute() or '..' in rel.parts or '\\' in item['path'] or ':' in item['path']:raise ValueError('迁移文件路径无效')
        src=plain(source/rel);dst=plain(target/rel)
        if not src.exists():continue
        if src.stat().st_size!=item['bytes'] or digest(src)!=item['sha256'] or digest(dst)!=item['sha256']:
            raise OSError('原目录有变化，未清理变化文件')
        src.unlink()
    if (source/MARKER).exists():(source/MARKER).unlink()
    for name in sorted(plan['directories'],key=lambda p:len(PurePosixPath(p).parts),reverse=True):
        rel=PurePosixPath(name)
        if rel.is_absolute() or '..' in rel.parts or '\\' in name or ':' in name:raise ValueError('迁移目录路径无效')
        p=plain(source/name)
        try:p.rmdir()
        except OSError:pass
    return not source.exists()

def cleanup_main(plan_path):
    """Run from the new install, after the old maintenance window exits."""
    import psutil
    path=Path(plan_path).absolute();root=install_root().absolute()
    if path.parent!=root or path.name!='location-migration.json':raise ValueError('清理凭证位置无效')
    plan=json.loads(path.read_text(encoding='utf-8'))
    if plain(plan['target'])!=root:raise ValueError('清理目标与当前安装不匹配')
    deadline=time.monotonic()+600
    def waiting():
        try:return psutil.Process(plan['wait_pid']).create_time()==plan.get('wait_created')
        except psutil.NoSuchProcess:return False
    while waiting():
        if time.monotonic()>=deadline:return 1
        time.sleep(.3)
    try:
        plan['sourceCleaned']=clean_source(plan)
    except (OSError,ValueError) as exc:plan['cleanupError']=str(exc)[:200]
    from desktop_core import atomic_json
    atomic_json(path,plan)
    return 0 if plan.get('sourceCleaned') else 1
