"""macOS window helpers: foreground geometry for roaming and native context menus."""
import os,sys,unittest
from unittest.mock import Mock,patch
import mac_native
from roaming_window import ForegroundGeometry

@unittest.skipUnless(sys.platform=='darwin','macOS integration')
class MacRoamingTests(unittest.TestCase):
    def test_negative_origin_and_retina_bounds_are_logical_points(self):
        self.assertEqual(mac_native.clipped_geometry((-2500,20,-500,900),(-1920,0,1920,1080)),(-1920,20,-500,900))
        self.assertIsNone(mac_native.clipped_geometry((0,0,900,900),(-1920,0,1920,1080)))
    def test_roaming_passes_monitor_bounds_without_dividing_by_dpr(self):
        pet=Mock();g=pet.screen.return_value.geometry.return_value
        g.x.return_value=-1920;g.y.return_value=200;g.width.return_value=1920;g.height.return_value=1080
        with patch('mac_native.foreground_geometry',return_value=(-1800,250,-900,800)) as read:
            self.assertEqual(ForegroundGeometry().read(pet),(-1800,250,-900,800))
        read.assert_called_once_with((-1920,200,1920,1080),os.getpid())
    def test_roaming_handles_unavailable_geometry(self):
        pet=Mock();pet.screen.return_value=None
        self.assertIsNone(ForegroundGeometry().read(pet))
        pet.screen.return_value=Mock()
        with patch('mac_native.foreground_geometry',side_effect=OSError('unavailable')):
            self.assertIsNone(ForegroundGeometry().read(pet))
    def test_frontmost_own_app_never_queries_other_windows(self):
        with patch('mac_native._runtime') as runtime,patch('mac_native._send',side_effect=[1,2,os.getpid()]),patch('mac_native._quartz') as quartz:
            self.assertIsNone(mac_native.foreground_geometry((0,0,100,100),os.getpid()))
        quartz.assert_not_called()

class MacContextMenuTests(unittest.TestCase):
    def test_cocoa_context_menus_use_plain_qmenu(self):
        # PySide6 6.9 crashes in QMenu.exec on Cocoa for the animated Python subclass.
        os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
        from PySide6.QtWidgets import QApplication,QMenu
        import popup_motion
        app=QApplication.instance() or QApplication([])
        with patch.object(popup_motion.QApplication,'platformName',return_value='cocoa'):
            menu=popup_motion.ContextMenu()
        self.assertIs(type(menu),QMenu);menu.deleteLater()
        with patch.object(popup_motion.QApplication,'platformName',return_value='xcb'):
            menu=popup_motion.ContextMenu()
        self.assertIsInstance(menu,popup_motion.AnimatedContextMenu);menu.deleteLater()
        app.processEvents()

if __name__=='__main__':unittest.main()
