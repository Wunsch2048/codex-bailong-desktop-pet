"""Keep long-lived Windows companions out of the Store Codex package."""
import ctypes
import os
from pathlib import Path
import re
import subprocess
import sys

_RELAY = '--bailong-desktop'
_TICKET = '--bailong-ready='
# Probes, the compaction hook, quit requests and migrations are short-lived.
_RESIDENT = {'--watch-codex', '--from-codex', '--settings', '--manage', '--apply-program-update'}


def codex_package():
    """A job can outlive its parent. Check the actual package, not the exe path."""
    if sys.platform != 'win32' or os.environ.get('BAILONG_ISOLATED') == '1':
        return False
    try:
        family = ctypes.WinDLL('kernel32').GetCurrentPackageFamilyName
    except (OSError, AttributeError):
        return False
    family.argtypes = [ctypes.POINTER(ctypes.c_uint), ctypes.c_wchar_p]
    family.restype = ctypes.c_long
    name = ctypes.create_unicode_buffer(256)
    length = ctypes.c_uint(len(name))
    if family(ctypes.byref(length), name) != 0:
        return False  # Includes APPMODEL_ERROR_NO_PACKAGE on ordinary Windows.
    value = name.value.casefold()
    return value.startswith(('openai.codex_', 'openai.codexprimaryruntime.'))


def _desktop_execute(exe, args):
    """Ask the desktop view's Explorer instance, not a local Shell.Application."""
    from ctypes import wintypes as w
    ole = ctypes.WinDLL('ole32')
    init = ole.CoInitializeEx(None, 2)
    if init not in (0, 1, -2147417850):  # Also allow a pre-existing MTA.
        raise OSError('无法连接 Windows 桌面')
    view = windows = None
    try:
        from comtypes.automation import VARIANT
        from comtypes.client import CreateObject
        windows = CreateObject('Shell.Application', dynamic=True).Windows()
        hwnd = w.LONG()
        # SWC_DESKTOP / SWFO_NEEDDISPATCH works without an open folder window.
        view = windows.FindWindowSW(ctypes.byref(VARIANT(0)), ctypes.byref(VARIANT()),
                                    8, ctypes.byref(hwnd), 1)
        user = ctypes.WinDLL('user32')
        user.GetShellWindow.restype = w.HWND
        user.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
        shell_pid, view_pid = w.DWORD(), w.DWORD()
        user.GetWindowThreadProcessId(user.GetShellWindow(), ctypes.byref(shell_pid))
        user.GetWindowThreadProcessId(hwnd.value, ctypes.byref(view_pid))
        if not view or not shell_pid.value or shell_pid.value != view_pid.value:
            raise OSError('Windows 桌面暂时不可用')
        view.Document.Application.ShellExecute(str(exe), subprocess.list2cmdline(args),
                                               str(exe.parent), 'open', 0 if '--watch-codex' in args else 1)
    except Exception as exc:
        raise OSError('白龙未能独立启动，请从桌面快捷方式重试') from exc
    finally:
        view = windows = None
        if init in (0, 1):
            ole.CoUninitialize()


def _mapping(key):
    # The desktop does not inherit the installer's environment. Only transfer
    # the one-time receipt nonce and the real GUI pid, never the environment.
    import mmap
    if not re.fullmatch('[a-f0-9]{32}', key):
        raise OSError('无效的白龙启动交接')
    return mmap.mmap(-1, 36, tagname='Local\\BailongReady-' + key)


def _accept_ticket(key):
    with _mapping(key) as data:
        raw = data[:32]
        if not re.fullmatch(b'[a-f0-9]{32}', raw) or data[32:] != bytes(4):
            raise OSError('白龙启动交接已过期')
        token = raw.decode('ascii')
        receipt = Path(sys.executable).with_name('.ready-' + token + '.json')
        os.environ.update(BAILONG_DEPLOY_TOKEN=token, BAILONG_DEPLOY_RECEIPT=str(receipt))
        data[32:] = os.getpid().to_bytes(4, 'little')


def redirect_start(argv):
    """Return True only when the caller must exit before opening any windows or locks."""
    args = argv[1:]
    relayed = args[:1] == [_RELAY]
    if relayed:
        args = args[1:]
    ticket = len(args) == 1 and args[0].startswith(_TICKET)
    if ticket and not relayed:
        raise OSError('白龙启动交接缺少桌面入口')
    if not ticket and not all(a in _RESIDENT for a in args):
        return False
    if not codex_package():
        if relayed:
            if ticket:
                _accept_ticket(args[0][len(_TICKET):])
                args = []
            argv[1:] = args
        return False
    if relayed or ticket or os.environ.get('BAILONG_DEPLOY_TOKEN'):
        # Never loop, run resident in the host, or impersonate the installer's pid.
        raise OSError('白龙仍关联 Codex，已停止此次启动，请从桌面快捷方式重试')
    exe = Path(sys.executable).absolute()
    if not getattr(sys, 'frozen', False):
        if exe.with_name('pythonw.exe').is_file():
            exe = exe.with_name('pythonw.exe')
        args = [str(Path(__file__).with_name('enhanced.py').resolve()), _RELAY, *args]
    else:
        args = [_RELAY, *args]
    _desktop_execute(exe, args)
    return True


def launch_deployed(exe, token, receipt):
    """Only for a real deployment running in Codex. wait_ready still checks the GUI."""
    import psutil
    import time
    import uuid
    exe = Path(exe).resolve()
    if (exe.name.casefold() != 'bailongenhanced.exe' or not re.fullmatch('[a-f0-9]{32}', token)
            or Path(receipt).resolve() != exe.with_name('.ready-' + token + '.json')):
        raise OSError('白龙启动回执位置无效')
    key = uuid.uuid4().hex
    with _mapping(key) as data:
        data[:32] = token.encode('ascii')
        _desktop_execute(exe, [_RELAY, _TICKET + key])
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            pid = int.from_bytes(data[32:], 'little')
            if pid:
                try:
                    child = psutil.Process(pid)
                    if Path(child.exe()).resolve() == exe and _TICKET + key in child.cmdline():
                        return _DesktopChild(child)
                except psutil.Error:
                    pass
                raise OSError('无法确认白龙独立进程')
            time.sleep(.05)
    raise OSError('白龙独立启动超时')


class _DesktopChild:
    def __init__(self, process):
        self.process = process
        self.pid = process.pid

    def poll(self):
        return None if self.process.is_running() else 1
