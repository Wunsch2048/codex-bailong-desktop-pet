"""Display recovery preserves decoded frame size and native window placement."""
import os,unittest
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from unittest.mock import Mock,patch
from PySide6.QtCore import QObject
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication
from decode_runtime import display_decode_size
from desktop import DesktopPet
APP=QApplication.instance() or QApplication([])

class Owner(QObject):
    desired_decode_size=DesktopPet.desired_decode_size
    request_decode_sync=DesktopPet.request_decode_sync
    sync_decode_size=DesktopPet.sync_decode_size
    def __init__(self):
        super().__init__();self.settings={'scale':1};self.dpr=.5;self.frame_size=128
        self.player=Mock(size=128);self.sustained=Mock(active=False)
        self.player.resize.side_effect=lambda size:QPixmap(size,size)
        self.update_frame=Mock()
    def devicePixelRatioF(self):return self.dpr
    def height(self):raise AssertionError('Transient native height is not display policy')

class DecodeGeometryTests(unittest.TestCase):
    def test_physical_policy_preserves_fractional_dpi_and_source_cap(self):
        for scale,dpr,result in ((1,1,256),(1,1.25,320),(1,1.5,384),(.5,1,128),(2.5,2,720)):
            self.assertEqual(display_decode_size(scale,dpr),result)
    def test_restored_display_uses_configured_size_not_transient_native_height(self):
        owner=Owner();owner.dpr=1
        self.assertEqual(owner.desired_decode_size(),256)
        owner.sync_decode_size();self.assertEqual(owner.frame_size,256)
        self.assertEqual(owner.frames[0].width(),256);self.assertEqual(owner._hit_image.width(),256)
    def test_metric_requests_read_settled_dpi_and_coalesce(self):
        owner=Owner();queued=[]
        with patch('desktop.QTimer.singleShot',side_effect=lambda delay,context,callback:queued.append(callback)):
            owner.request_decode_sync();owner.request_decode_sync()
        self.assertEqual(len(queued),1)
        owner.dpr=1;queued[0]()
        owner.player.resize.assert_called_once_with(256)
        self.assertFalse(owner._decode_sync_pending)
    def test_same_metrics_do_not_redecode(self):
        owner=Owner();queued=[]
        with patch('desktop.QTimer.singleShot',side_effect=lambda delay,context,callback:queued.append(callback)):owner.request_decode_sync()
        queued[0]();owner.player.resize.assert_not_called()
    def test_remote_dpi_mismatch_moves_companion_in_anchor_physical_coordinates(self):
        from ctypes import cast,POINTER
        from ctypes.wintypes import RECT
        from native_coordinates import align_companion_position
        api=Mock();rects={1:(-1400,288,-1195,493),2:(-200,622,470,1132)}
        def read(hwnd,result):
            cast(result,POINTER(RECT))[0]=RECT(*rects[hwnd]);return True
        api.GetWindowRect.side_effect=read
        api.GetDpiForWindow.side_effect=lambda hwnd:96 if hwnd==1 else 240
        align_companion_position(1,2,(-32,-212),(268,204),1,api)
        api.SetWindowPos.assert_called_once_with(2,None,-1432,76,268,204,0x215)
        api.SetWindowPos.reset_mock()
        rects[2]=(-1432,76,-762,586)
        api.GetDpiForWindow.side_effect=lambda hwnd:96
        align_companion_position(1,2,(-32,-212),(268,204),1,api)
        api.SetWindowPos.assert_called_once_with(2,None,-1432,76,268,204,0x216)
        api.SetWindowPos.reset_mock()
        rects[2]=(-1432,76,-1164,280)
        align_companion_position(1,2,(-32,-212),(268,204),1,api)
        api.SetWindowPos.assert_not_called()

    def test_native_recovery_returns_clipped_pet_to_its_monitor_without_resizing(self):
        from ctypes import cast,POINTER
        from ctypes.wintypes import RECT
        from native_coordinates import MonitorInfo,keep_window_in_work_area

        api=Mock()
        api.SetThreadDpiAwarenessContext.return_value=42
        rect=RECT(-1800,1420,-1287,1933)

        def read_window(hwnd,result):
            cast(result,POINTER(RECT))[0]=rect
            return True

        def read_monitor(monitor,result):
            cast(result,POINTER(MonitorInfo)).contents.work=RECT(-2560,0,0,1392)
            return True

        api.GetWindowRect.side_effect=read_window
        api.GetMonitorInfoW.side_effect=read_monitor
        self.assertTrue(keep_window_in_work_area(7,api))
        api.SetWindowPos.assert_called_once_with(7,None,-1800,879,0,0,0x0215)
        api.SetThreadDpiAwarenessContext.assert_called_with(42)
        api.SetWindowPos.reset_mock()
        rect=RECT(-1800,879,-1287,1392)
        self.assertFalse(keep_window_in_work_area(7,api))
        api.SetWindowPos.assert_not_called()
        # After the switch back to 100%, Qt and Windows agree on DPI but
        # the character HWND can still be the size from the 250% display.
        api.GetDpiForWindow.return_value=240
        self.assertFalse(keep_window_in_work_area(7,api,logical_size=205,qt_ratio=1))
        api.SetWindowPos.assert_not_called()
        api.GetDpiForWindow.return_value=96
        self.assertTrue(keep_window_in_work_area(7,api,logical_size=205,qt_ratio=1))
        api.SetWindowPos.assert_called_once_with(7,None,-1646,1187,205,205,0x0214)

if __name__=='__main__':unittest.main()
