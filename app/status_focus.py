"""Resolve the foreground Codex thread from its own title control only.

No messages, URL history, sidebar search or inferred recency. A missing control,
ambiguous name, switched foreground window or different source is a normal miss.
"""
from contextlib import closing
from pathlib import Path
import sqlite3
import threading
import time


def unique_target(home, title, targets):
    if not isinstance(title, str) or not title.strip() or len(title) > 512:
        return ''
    path = Path(home) / 'state_5.sqlite'
    try:
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=.06)) as db:
            rows = db.execute("""SELECT id FROM threads WHERE archived=0 AND
                coalesce(nullif(trim(name),''),trim(title)) = ? LIMIT 2""", (title.strip(),)).fetchall()
        if len(rows) == 1 and rows[0][0] in targets:
            return rows[0][0]
    except (OSError, sqlite3.Error, ValueError):
        pass
    return ''


class ForegroundTitle:
    """COM interfaces and matching live on the owner worker, off the GUI thread."""
    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.api = ctypes.WinDLL('user32')
        self.api.GetForegroundWindow.restype = wintypes.HWND
        self.api.GetWindowThreadProcessId.argtypes = (wintypes.HWND,ctypes.POINTER(wintypes.DWORD))
        self.automation = self.com = None
        self.last = self.control = None

    def foreground(self):
        import ctypes
        from ctypes import wintypes
        from desktop_services import codex_desktop_process, FOREGROUND_RETRY_SECONDS
        hwnd = self.api.GetForegroundWindow()
        pid = wintypes.DWORD()
        if not hwnd or not self.api.GetWindowThreadProcessId(hwnd,ctypes.byref(pid)):
            return None
        key = (hwnd,pid.value)
        if key != self.last or (self.allowed is None and time.monotonic()>=self.retry_at):
            self.control = None
            self.allowed = codex_desktop_process(pid.value)
            if self.allowed is None:self.retry_at=time.monotonic()+FOREGROUND_RETRY_SECONDS
            self.last = key
        return key if self.allowed else None

    def open(self):
        import comtypes,comtypes.client as client
        if self.com is None:
            comtypes.CoInitializeEx(0)
            self.com = comtypes
        if self.automation is None:
            t = self.types = client.GetModule('UIAutomationCore.dll')
            u = client.CreateObject(t.CUIAutomation8,interface=t.IUIAutomation2)
            u.ConnectionTimeout = 350
            u.TransactionTimeout = 450
            self.document = u.CreatePropertyCondition(t.UIA_ControlTypePropertyId,t.UIA_DocumentControlTypeId)
            self.root = u.CreatePropertyCondition(t.UIA_AutomationIdPropertyId,'root')
            self.banner = u.CreatePropertyCondition(t.UIA_AriaRolePropertyId,'banner')
            self.toolbar = u.CreatePropertyCondition(t.UIA_ControlTypePropertyId,t.UIA_ToolBarControlTypeId)
            self.button = u.CreatePropertyCondition(t.UIA_ControlTypePropertyId,t.UIA_ButtonControlTypeId)
            self.automation = u

    def title(self, hwnd):
        self.open()
        if self.control is None:
            t = self.types
            node = self.automation.ElementFromHandle(hwnd)
            # Only the main banner toolbar's leading button identifies the
            # displayed chat. Never descend into the chat or read its text.
            for scope,condition in ((t.TreeScope_Descendants,self.document),
                                    (t.TreeScope_Descendants,self.root),
                                    (t.TreeScope_Children,self.banner),
                                    (t.TreeScope_Descendants,self.toolbar),
                                    (t.TreeScope_Children,self.button)):
                if not node:return ''
                node = node.FindFirst(scope,condition)
            self.control = node
        if not self.control or self.control.CurrentIsOffscreen:
            self.control = None
            return ''
        return self.control.CurrentName or ''

    def resolve(self, home, targets):
        try:
            window = self.foreground()
            if window is None:return ''
            value = self.title(window[0])
            result = unique_target(home,value,targets)
            return result if result and self.foreground()==window and self.title(window[0])==value else ''
        except Exception:
            # Element destroyed or accessibility disabled while switching tabs.
            self.control = None
            return ''

    def close(self):
        self.control = self.automation = None
        self.document = self.root = self.banner = self.toolbar = self.button = None
        if self.com is not None:
            self.com.CoUninitialize()
            self.com = None


class FocusWatch:
    """One bounded worker, dormant unless distinct active phases compete."""
    def __init__(self,home,stop,publish,probe=ForegroundTitle):
        self.home,self.stop,self.publish,self.probe=home,stop,publish,probe
        self.lock=threading.Lock()
        self.pending=threading.Event()
        self.targets=()
        self.version=0
        self.started=False

    def track(self,targets):
        with self.lock:
            if self.targets==targets or self.stop.is_set():return self.version
            self.targets=targets
            self.version+=1
            if targets and not self.started:
                self.started=True
                threading.Thread(target=self._run,name='BailongActiveTitle',daemon=True).start()
            self.pending.set()
            return self.version

    def _run(self):
        probe=None
        last=None
        try:
            while not self.stop.is_set():
                with self.lock:
                    targets,version=self.targets,self.version
                    self.pending.clear()
                    if not targets:return
                if probe is None:probe=self.probe()
                sid=probe.resolve(self.home,targets)
                with self.lock:
                    if version!=self.version:continue
                if not self.stop.is_set() and (version,sid)!=last:
                    last=version,sid
                    self.publish(version,sid)
                self.pending.wait(.6)
        except (RuntimeError,OSError):
            pass
        finally:
            if probe is not None:probe.close()
            with self.lock:
                self.started=False
                # A new competing pair may have arrived just as the old one ended.
                if self.pending.is_set() and self.targets and not self.stop.is_set():
                    self.started=True
                    threading.Thread(target=self._run,name='BailongActiveTitle',daemon=True).start()
