"""Qt-facing adapter for the one fixed-path Windows tray owner."""
import base64,hashlib,json,os,secrets,shutil,subprocess,sys
from pathlib import Path
from PySide6.QtCore import Qt,QObject,Signal,QRect,QPoint,QBuffer,QIODevice,QTimer
from PySide6.QtGui import QCursor,QGuiApplication,QIcon
from PySide6.QtNetwork import QLocalServer,QLocalSocket
from local_ipc import LocalServer
from shiboken6 import isValid
from PySide6.QtWidgets import QSystemTrayIcon

HOST_NAME='BailongTray.exe'
TRAY_GUID='6baea166-d3d9-4ffb-88c4-39a669a20e69'

def sha(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()

def prepare_host(source,installation):
    source=Path(source).resolve();target=Path(installation).resolve()/'tray'/HOST_NAME
    if not source.is_file():raise OSError('缺少固定托盘宿主')
    if target.parent.is_symlink() or target.parent.is_junction():raise OSError('托盘目录不能为链接')
    target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists() and sha(source)==sha(target):return target
    # Never terminate an unrelated process with a similar filename.
    import psutil
    for process in psutil.process_iter(['exe']):
        try:
            if process.info['exe'] and Path(process.info['exe']).resolve()==target.resolve():
                process.terminate();process.wait(2)
        except psutil.NoSuchProcess:pass
    stage=target.with_suffix('.pending')
    shutil.copyfile(source,stage)
    if sha(stage)!=sha(source):raise OSError('托盘宿主复制校验失败')
    if target.exists():shutil.copyfile(target,target.with_suffix('.previous'))
    os.replace(stage,target)
    return target

class StableTray(QObject):
    activated=Signal(object)
    native_hover=Signal()
    changed=Signal()
    def __init__(self,icon,parent=None):
        super().__init__(parent);self._icon=QIcon(icon);self._menu=None;self._visible=False;self._rect=QRect()
        self.ready=False;self.error='';self.process=None;self.socket=None;self._buffer=b'';self._attempts=0
        self._connection='';self._authenticated=False
        self._restart_attempts=0
        self._restart=QTimer(self);self._restart.setSingleShot(True);self._restart.timeout.connect(self._start_host)
        self.server=LocalServer(self);self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._connect)
        self.nonce=secrets.token_hex(24);self.pipe='BailongTray-'+str(os.getpid())+'-'+self.nonce[:12]
    def setToolTip(self,text):pass  # custom HintBubble owns text, never a native tooltip
    def toolTip(self):return ''
    def setContextMenu(self,menu):
        if self._menu is menu:return
        if self._menu is not None:self._menu.aboutToHide.disconnect(self._menu_closed)
        self._menu=menu
        if menu:menu.aboutToHide.connect(self._menu_closed)
    def contextMenu(self):return self._menu
    def _menu_closed(self):
        self._send(dict(kind='focus'))
        if sys.platform=='win32' and self._menu is not None:
            import ctypes
            from ctypes import wintypes
            user=ctypes.WinDLL('user32',use_last_error=True)
            user.PostMessageW.argtypes=[wintypes.HWND,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM]
            user.PostMessageW(int(self._menu.winId()),0,0,0)
    def isVisible(self):return self._visible and self.ready
    def geometry(self):return QRect(self._rect)
    def icon(self):return QIcon(self._icon)
    def setIcon(self,icon):self._icon=QIcon(icon);self._publish_icon()
    def show(self):
        if self._visible:return
        self._visible=True;self._restart_attempts=0
        self._start_host()
    def _start_host(self):
        if not self._visible:return
        # Let the previous host remove its shell icon before reusing the GUID.
        if self.process is not None and self.process.poll() is None:
            self._retry_host()
            return
        try:
            from storage_locations import install_root
            source=Path(sys.executable).resolve().parent/'tray'/HOST_NAME
            self.host=prepare_host(source,install_root())
            if not self.server.listen(self.pipe):raise OSError(self.server.errorString())
            self.process=subprocess.Popen([str(self.host),self.pipe,self.nonce,str(os.getpid())],creationflags=0x08000000)
        except (OSError,ValueError) as e:
            self.server.close();self.error=str(e);self._retry_host();self.changed.emit()
    def _retry_host(self):
        if not self._visible:return
        if self._restart_attempts>=4:self._visible=False;return
        self._restart_attempts+=1
        self._restart.start(500*self._restart_attempts)
    def _connect(self):
        candidate=self.server.nextPendingConnection()
        if candidate is None:return
        if self.socket is not None:candidate.disconnectFromServer();candidate.deleteLater();return
        tag=secrets.token_hex(12)
        candidate.setObjectName(tag)
        self.socket=candidate;self._connection=tag;self._authenticated=False
        candidate.readyRead.connect(lambda:self._read(tag))
        candidate.disconnected.connect(lambda:self._disconnected(tag))
        if candidate.bytesAvailable():self._read()
    def _socket(self):
        socket=self.socket
        if socket is None or isValid(socket):return socket
        # PySide may invalidate only the wrapper. Never bind an unrelated
        # pending client to a connection that has already authenticated.
        live=self.server.findChild(QLocalSocket,self._connection) if self._connection else None
        if live is not None and isValid(live) and live.state()==QLocalSocket.LocalSocketState.ConnectedState:
            self.socket=live
            return live
        self._disconnected()
        return None
    def _disconnected(self,tag=None):
        if tag is not None and tag!=self._connection:return
        socket=self.socket
        if self._connection and socket is not None and not isValid(socket):
            socket=self.server.findChild(QLocalSocket,self._connection)
        self.socket=None;self._connection='';self._authenticated=False
        self._buffer=b'';self._rect=QRect()
        if socket is not None and isValid(socket):
            if isinstance(socket,QLocalSocket):socket.abort()
            socket.deleteLater()
        self.ready=False;self._attempts=0
        if not self._visible:return
        self.server.close();self.error='托盘连接已结束';self._retry_host();self.changed.emit()
    def _send(self,value):
        socket=self._socket()
        if socket is None or not self._authenticated:return
        tag=self._connection
        data=(json.dumps(value,ensure_ascii=False)+'\n').encode('utf-8')
        try:
            written=socket.write(data)
            if written is not None and written!=len(data):
                self._disconnected(tag)
                return
            if self.socket is socket:socket.flush()
        except RuntimeError:
            self._disconnected(tag)
    def _publish_icon(self):
        if self.socket is None:return
        image=self._icon.pixmap(32,32);buffer=QBuffer();buffer.open(QIODevice.OpenModeFlag.WriteOnly);image.save(buffer,'PNG')
        self._send(dict(kind='icon',png=base64.b64encode(bytes(buffer.data())).decode('ascii')))
    def _read(self,tag=None):
        if tag is not None and tag!=self._connection:return
        socket=self._socket()
        if socket is None:return
        try:self._buffer+=bytes(socket.readAll())
        except RuntimeError:self._disconnected(tag);return
        if len(self._buffer)>262144:socket.disconnectFromServer();return
        while self.socket is socket and b'\n' in self._buffer:
            line,self._buffer=self._buffer.split(b'\n',1)
            try:event=json.loads(line)
            except (ValueError,UnicodeError):continue
            if not isinstance(event,dict):continue
            kind=event.get('kind')
            if kind in ('connected','ready'):
                if event.get('secret')!=self.nonce:socket.disconnectFromServer();return
                if kind=='connected':
                    self._authenticated=True
                    self._publish_icon()
                else:
                    if not self._authenticated:socket.disconnectFromServer();return
                    self.ready=bool(event.get('ok'));self.error='' if self.ready else 'Shell拒绝托盘注册：'+str(event.get('error'))
                    if self.ready:self._restart_attempts=0
                    if not self.ready and self._attempts<4:
                        self._attempts+=1;QTimer.singleShot(250*self._attempts,self,self._publish_icon)
                    self.changed.emit()
                continue
            if not self._authenticated:continue
            if kind=='error':self.error=str(event.get('error',''));self.changed.emit();continue
            point=QCursor.pos();screen=QGuiApplication.screenAt(point) or QGuiApplication.primaryScreen();scale=screen.devicePixelRatio()
            if event.get('geometryValid'):
                name=str(event.get('monitor','')).split('\\')[-1].casefold()
                screen=next((s for s in QGuiApplication.screens() if s.name().split('\\')[-1].casefold()==name),screen)
                scale=screen.devicePixelRatio();origin=screen.geometry().topLeft()
                self._rect=QRect(round(origin.x()+(event['left']-event.get('monitorLeft',0))/scale),round(origin.y()+(event['top']-event.get('monitorTop',0))/scale),round(event['width']/scale),round(event['height']/scale))
            if kind=='hover':self.native_hover.emit()
            elif kind in ('click','doubleClick'):
                self.activated.emit(QSystemTrayIcon.ActivationReason.DoubleClick if kind=='doubleClick' else QSystemTrayIcon.ActivationReason.Trigger)
            elif kind=='context' and self._menu:self._show_context(point)
    def _show_context(self,point):
        menu=self._menu
        if menu is None:return
        menu.ensurePolished();handle=int(menu.winId())
        if sys.platform=='win32':
            import ctypes
            from ctypes import wintypes
            user=ctypes.WinDLL('user32',use_last_error=True)
            user.SetForegroundWindow.argtypes=[wintypes.HWND];user.SetForegroundWindow.restype=wintypes.BOOL
            # The host granted foreground rights before forwarding the event.
            user.SetForegroundWindow(handle)
        menu.popup(point)
        if sys.platform=='win32':user.SetForegroundWindow(handle)
        menu.activateWindow();menu.setFocus(Qt.FocusReason.PopupFocusReason)
    def silentMessage(self,title,text):self._send(dict(kind='message',title=title[:63],text=text[:255]))
    def hide(self):
        self._visible=False;self.ready=False;self._restart.stop();self._send(dict(kind='close'))
        socket=self._socket()
        if socket is not None:socket.disconnectFromServer()
        self.server.close()
    def diagnostics(self):return dict(backend='fixed-host',ready=self.ready,error=self.error,guid=TRAY_GUID,path=str(getattr(self,'host','')),pid=self.process.pid if self.process else None)
