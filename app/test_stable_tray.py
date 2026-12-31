import os,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
os.environ['QT_QPA_PLATFORM']='offscreen'
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QIcon,QPixmap,QColor
from stable_tray import StableTray,prepare_host
APP=QApplication.instance() or QApplication([])

class Socket:
    def __init__(self,data):self.data=data;self.sent=[];self.closed=False
    def readAll(self):data=self.data;self.data=b'';return data
    def write(self,data):self.sent.append(data)
    def flush(self):pass
    def disconnectFromServer(self):self.closed=True
    def deleteLater(self):pass

class StableTrayTests(unittest.TestCase):
    def test_disconnect_releases_connection_and_restarts_until_hidden(self):
        tray=self.tray();tray._visible=True;tray.ready=True
        tray.socket=Socket(b'');tray._buffer=b'old fragment'
        tray._disconnected()
        self.assertIsNone(tray.socket);self.assertEqual(tray._buffer,b'')
        self.assertFalse(tray.isVisible());self.assertTrue(tray._restart.isActive())
        with patch('storage_locations.install_root',return_value=Path('install')),patch('stable_tray.prepare_host',return_value=Path('BailongTray.exe')),patch('stable_tray.subprocess.Popen') as start:
            tray._start_host();start.assert_called_once()
        tray.hide()
        self.assertFalse(tray._restart.isActive());tray.deleteLater()
    def tray(self):
        image=QPixmap(24,24);image.fill(QColor('#75618d'));return StableTray(QIcon(image))
    def test_quota_switch_reconnect_keeps_global_events_and_pipe_separate(self):
        from PySide6.QtCore import QEvent,QObject
        from PySide6.QtNetwork import QLocalSocket
        from PySide6.QtTest import QTest
        from enhanced import EnhancedPet
        from shiboken6 import isValid
        import base64,time
        from PySide6.QtGui import QImage
        bad=[]
        class Filter(QObject):
            def eventFilter(self,obj,event):
                if not isinstance(event,QEvent):bad.append(type(event).__name__)
                return False
        audit=Filter()
        APP.installEventFilter(audit)
        self.addCleanup(APP.removeEventFilter,audit)
        def wait(predicate):
            end=time.monotonic()+2
            while not predicate() and not bad and time.monotonic()<end:QTest.qWait(1)
            self.assertEqual(bad,[])
            self.assertTrue(predicate())
        for i in range(24):
            tray=self.tray()
            client=QLocalSocket()
            try:
                self.assertTrue(tray.server.listen(tray.pipe))
                client.connectToServer(tray.pipe)
                self.assertTrue(client.waitForConnected(1000))
                for kind in ('connected','ready'):
                    client.write((json.dumps(dict(kind=kind,secret=tray.nonce,ok=True))+'\n').encode())
                client.flush()
                wait(lambda:tray.ready and client.canReadLine())
                client.readLine()
                pet=EnhancedPet.__new__(EnhancedPet)
                pet.tray=tray;pet._tray_icon_key=None
                images=[]
                for value in (62,None,9,None,62):
                    pet.quota_windows=[dict(name='一周',remaining=value)] if value is not None else []
                    pet._refresh_tray_icon()
                    wait(client.canReadLine)
                    icon=json.loads(bytes(client.readLine()))
                    image=QImage.fromData(base64.b64decode(icon['png']))
                    self.assertFalse(image.isNull())
                    self.assertEqual(image,tray.icon().pixmap(32,32).toImage().convertToFormat(image.format()))
                    images.append(image)
                self.assertEqual(images[0],images[-1])
                self.assertEqual(images[1],images[3])
                self.assertNotEqual(images[0],images[2])
                self.assertNotEqual(images[1],images[2])
                self.assertTrue(isValid(tray.socket))
                client.abort()
                wait(lambda:tray.socket is None)
            finally:
                client.abort();tray.hide()
                tray.deleteLater();client.deleteLater()
                APP.sendPostedEvents(None,QEvent.Type.DeferredDelete)
        self.assertEqual(bad,[])
    def test_authenticated_handshake_sends_existing_icon_and_ready(self):
        tray=self.tray();socket=Socket((json.dumps(dict(kind='connected',secret=tray.nonce))+'\n'+json.dumps(dict(kind='ready',secret=tray.nonce,ok=True))+'\n').encode());tray.socket=socket
        tray._read();self.assertTrue(tray.ready);self.assertTrue(json.loads(socket.sent[0])['png']);self.assertEqual(tray.toolTip(),'');tray.socket=None;tray.deleteLater()
    def test_live_pipe_recovers_wrapper_and_delivers_latest_quota(self):
        import base64
        from PySide6.QtNetwork import QLocalSocket,QLocalServer
        from PySide6.QtTest import QTest
        from PySide6.QtGui import QImage
        from enhanced import EnhancedPet
        from shiboken6 import invalidate,isValid
        # A Python-created pipe stays valid through shiboken.invalidate().
        # Use Qt's native accept path to exercise the recovery path for an
        # actual invalidated wrapper on a still-connected pipe.
        with patch('stable_tray.LocalServer',QLocalServer):
            tray=self.tray()
        peer=QLocalSocket()
        self.addCleanup(tray.deleteLater);self.addCleanup(tray.hide)
        self.addCleanup(peer.deleteLater);self.addCleanup(peer.abort)
        self.assertTrue(tray.server.listen(tray.pipe))
        peer.connectToServer(tray.pipe)
        self.assertTrue(peer.waitForConnected(1000))
        def wait_for(check):
            for _ in range(100):
                if check():return
                QTest.qWait(10)
            self.fail('Local tray exchange timed out')
        wait_for(lambda:tray.socket is not None)
        tray.setIcon(tray.icon())
        QTest.qWait(20)
        self.assertFalse(peer.canReadLine())
        for kind in ('connected','ready'):
            peer.write((json.dumps(dict(kind=kind,secret=tray.nonce,ok=True))+'\n').encode())
        peer.flush()
        wait_for(lambda:tray.ready and peer.canReadLine())
        peer.readLine()
        self.assertFalse(peer.canReadLine())
        stale=tray.socket
        invalidate(stale)
        self.assertFalse(isValid(stale))
        pet=EnhancedPet.__new__(EnhancedPet)
        pet.tray=tray;pet._tray_icon_key=None
        pet.quota_windows=[dict(name='一周',remaining=21)]
        pet._refresh_tray_icon()
        wait_for(peer.canReadLine)
        command=json.loads(bytes(peer.readLine()))
        image=QImage.fromData(base64.b64decode(command['png']))
        self.assertEqual(command['kind'],'icon')
        self.assertFalse(image.isNull())
        self.assertEqual(image,tray.icon().pixmap(32,32).toImage().convertToFormat(image.format()))
        self.assertTrue(tray.ready and isValid(tray.socket))
        peer.abort();wait_for(lambda:tray.socket is None)
        self.assertFalse(tray.ready)
    def test_dead_socket_resets_readiness_and_replays_latest_after_reconnect(self):
        from PySide6.QtNetwork import QLocalSocket
        from shiboken6 import delete
        tray=self.tray();self.addCleanup(tray.deleteLater);self.addCleanup(tray.hide)
        tray._visible=tray.ready=tray._authenticated=True
        tray._connection='old';tray.socket=QLocalSocket(tray.server)
        delete(tray.socket)
        tray.setIcon(tray.icon())
        self.assertIsNone(tray.socket);self.assertFalse(tray.ready)
        self.assertTrue(tray._restart.isActive())
        tray._restart.stop()
        pix=QPixmap(32,32);pix.fill(QColor('#ffd633'))
        tray.setIcon(QIcon(pix))
        tray._connection='new'
        tray.socket=Socket((json.dumps(dict(kind='connected',secret=tray.nonce))+'\n').encode())
        tray._disconnected('old');tray._read('new')
        self.assertEqual(len(tray.socket.sent),1)
        from PySide6.QtGui import QImage
        import base64
        image=QImage.fromData(base64.b64decode(json.loads(tray.socket.sent[0])['png']))
        self.assertEqual(image.pixelColor(16,16).name(),'#ffd633')
    def test_other_client_does_not_get_icon_or_register_identity(self):
        tray=self.tray();socket=Socket(b'{"kind":"connected","secret":"wrong"}\n');tray.socket=socket;tray._read()
        self.assertTrue(socket.closed);self.assertFalse(socket.sent);self.assertFalse(tray.ready);tray.socket=None;tray.deleteLater()
    def test_version_payloads_reuse_one_target_and_backup_previous_component(self):
        with tempfile.TemporaryDirectory() as folder,patch('psutil.process_iter',return_value=[]):
            root=Path(folder);a=root/'version-a.exe';b=root/'version-b.exe';a.write_bytes(b'first');b.write_bytes(b'next')
            first=prepare_host(a,root/'install');second=prepare_host(b,root/'install')
            self.assertEqual(first,second);self.assertEqual(second.read_bytes(),b'next');self.assertEqual(second.with_suffix('.previous').read_bytes(),b'first')

if __name__=='__main__':unittest.main()
