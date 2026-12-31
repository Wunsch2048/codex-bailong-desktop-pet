"""Exit cancellation and repeated single-instance requests on private endpoints."""
import os
os.environ['QT_QPA_PLATFORM']='offscreen'
import tempfile,threading,time,unittest,uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from PySide6.QtCore import QEvent,QThread
from PySide6.QtNetwork import QLocalSocket
from local_ipc import LocalServer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from desktop import DesktopPet
from enhanced import bind_local_commands
from decode_runtime import STATS
from stream_player import StreamPlayer
from video_yield import VideoYield

APP=QApplication.instance() or QApplication([])

def until(condition,seconds=2):
    deadline=time.monotonic()+seconds
    while not condition() and time.monotonic()<deadline:QTest.qWait(5)
    return condition()

class LocalCommandTests(unittest.TestCase):
    def test_disconnects_release_peers_even_without_a_command(self):
        server=LocalServer()
        name='bl-isolated-'+uuid.uuid4().hex
        self.assertTrue(server.listen(name),server.errorString())
        self.addCleanup(server.close)
        pet=SimpleNamespace(closing=False,close=Mock(),recover=Mock(),open_settings=Mock())
        active=bind_local_commands(server,pet)
        destroyed=[]
        for i,command in enumerate([b'',b'ping',b'settings',b'show',b'quit']*5):
            sock=QLocalSocket()
            sock.connectToServer(name)
            self.assertTrue(sock.waitForConnected(1000),sock.errorString())
            self.assertTrue(until(lambda:len(active)==1))
            next(iter(active)).destroyed.connect(lambda:destroyed.append(True))
            if command:
                sock.write(command);sock.flush()
            else:sock.disconnectFromServer()
            self.assertTrue(until(lambda:not active),i)
            sock.close()
            APP.sendPostedEvents(None,QEvent.Type.DeferredDelete)
            self.assertEqual(server.findChildren(QLocalSocket),[])
            self.assertEqual(len(destroyed),i+1)
        for method in (pet.open_settings,pet.recover,pet.close):self.assertEqual(method.call_count,5)
        # A second instance writes and exits without pumping the server loop.
        for i in range(25):
            sock=QLocalSocket()
            sock.connectToServer(name)
            self.assertTrue(sock.waitForConnected(1000))
            self.assertEqual(sock.write(b'settings'),8)
            sock.flush();sock.disconnectFromServer()
            self.assertTrue(until(lambda:pet.open_settings.call_count==6+i and not active),i)
            sock.close()
        self.assertEqual(pet.recover.call_count,5)

class SlowTask(QThread):
    def __init__(self,parent):
        super().__init__(parent)
        self.stop=threading.Event()
        self.release=threading.Event()
    def run(self):
        self.release.wait(5)

class ShutdownTests(unittest.TestCase):
    def test_idle_cached_reader_wakes_on_final_shutdown(self):
        player=StreamPlayer()
        seen=threading.Event()
        worker=player._submit_cached(seen.set)
        self.assertTrue(seen.wait(1))
        player.shutdown()
        worker.join(.4)
        self.assertFalse(worker.is_alive())
        self.assertIsNone(player._cache_worker)

    def test_switch_and_exit_yields_to_gui_until_all_owners_are_done(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(QApplication,'quit') as quit_app:
            for module in ('desktop','enhanced'):
                for key in ('CONFIG','STATE_DIR'):
                    p=patch(module+'.'+key,Path(folder)/('settings.json' if key=='CONFIG' else ''))
                    p.start();self.addCleanup(p.stop)
            pet=DesktopPet(monitor=False)
            pet.show();pet.tick.stop();pet.motion_timer.stop()
            pet.apply_settings(dict(random_actions=False,wandering=False,sound=False),save=False)
            pet.play(pet.manifest['quotaAnimation'],'quota')
            task=pet.activity=SlowTask(pet)
            # A different worker may have emitted a result and dropped its
            # field reference while QThread.run is still returning.
            last=SlowTask(pet)
            video=pet.video_yield=VideoYield(pet,api=Mock(),start=False)
            unblock=threading.Event()
            probe=video.worker=threading.Thread(target=unblock.wait,args=(5,),daemon=True)
            probe.start();task.start();last.start()
            decoder=STATS.start(lambda:unblock.wait(5),'pet-test-decoder')
            try:
                self.assertFalse(pet.close())
                self.assertFalse(pet.close())
                self.assertTrue(task.stop.is_set() and video.stop.is_set() and pet.player.stop.is_set())
                self.assertTrue(pet._exit_timer.isActive())
                self.assertFalse(pet.isVisible() or pet.bubble.isVisible())
                pet.on_activity({'kind':'status','state':'working','session':'late'})
                self.assertFalse(pet.bubble.isVisible())
                quit_app.assert_not_called()
                task.release.set();self.assertTrue(task.wait(1000))
                self.assertTrue(pet.shutdown_pending())
                last.release.set();self.assertTrue(last.wait(1000))
                self.assertTrue(pet.shutdown_pending())
                unblock.set()
                self.assertTrue(until(lambda:getattr(pet,'_exit_finished',False),4))
                self.assertFalse(pet._exit_timer.isActive())
                self.assertFalse(probe.is_alive() or decoder.is_alive())
                quit_app.assert_called_once()
            finally:
                unblock.set();task.release.set();last.release.set()
                task.wait(1000);last.wait(1000);probe.join(1);decoder.join(1)
                pet.close();APP.processEvents()
