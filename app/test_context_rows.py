"""Interaction and geometry checks for the normal and expanded session rows."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import time
import unittest
import weakref
from unittest.mock import patch
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from compact_bubble import CompactBubble
from session_context import ContextReading, EMPTY
from theme_registry import activate, current

APP=QApplication.instance() or QApplication([])
A=ContextReading(105940,258400,244800)
B=ContextReading(237800,258400,244800)


class ContextRows(unittest.TestCase):
    def setUp(self):
        self.b=b=CompactBubble()
        b.windows=[dict(name='一周',remaining=36,resetsAt=time.time()+360000)]
        for sid,title,detail in [('a','研究规划','正在核对昨天的用量统计'),('b','研究执行','已查看 4 张图像'),('c','界面调整','正在检查面板布局')]:
            b.roster.observe(dict(session=sid,title=title,display=detail,state='working',active=3))
        b.set_session_contexts({'a':A,'b':B})
        b.redraw();b.move(115,100);b.show()
        self.settle()
        self.view=b.status_view
        self.h=b.inline_explanations

    def settle(self):
        self.b.size_transition.complete()
        self.b.size_transition.release_landing()
        for _ in range(3):APP.processEvents()

    def tearDown(self):
        self.h.dismiss(True)
        self.b.close();self.b.deleteLater()
        APP.sendPostedEvents(None,QEvent.Type.DeferredDelete)
        APP.processEvents()

    def test_ring_geometry_and_full_status_with_overflow(self):
        self.assertEqual(self.b.width(),268)
        self.assertEqual(self.view.overflow.text(),'+1')
        self.assertEqual(self.view.height(),2*self.view.line_height)
        for row in self.view.rows.values():
            geom=row.transition_regions()
            self.assertEqual(row.text_left()-row.title_width,22)
            self.assertFalse(geom['title'].intersects(geom['divider']))
            self.assertFalse(geom['divider'].intersects(geom['detail']))
            self.assertLessEqual(row.geometry().right(),self.view.overflow.x())
            self.assertEqual(row.lines_for(row.text()),[row.text()])
        self.assertIn('41%',self.view.rows['a'].accessibleDescription())
        self.assertIn('92%',self.view.rows['b'].accessibleDescription())

    def test_sample_update_does_not_restart_clocks_reorder_or_rebuild(self):
        b=self.b;row=self.view.rows['a']
        row.set_status('正在检查其他内容')
        first=row.animation.currentTime()
        serial=b.roster.serial
        size=b.size()
        deck=b.deck
        before=row.grab().toImage()
        with patch.object(b,'redraw',side_effect=AssertionError),patch.object(b,'refresh_status',side_effect=AssertionError):
            b.set_session_contexts({'a':B,'b':B})
        self.assertNotEqual(before,row.grab().toImage())
        self.assertIs(deck,b.deck)
        self.assertEqual(size,b.size())
        self.assertEqual(row.animation.currentTime(),first)
        self.assertEqual(b.roster.serial,serial)
        self.assertEqual(list(self.view.rows),['a','b'])
        self.assertFalse(b.status_indicator.unread)

    def test_waiting_missing_compacting_and_slot_selection_by_identity(self):
        self.view.overflow.click();self.settle()
        self.assertEqual(list(self.view.rows),['c','a'])
        self.assertEqual(self.view.rows['c'].context_hint[1],EMPTY)
        self.assertEqual(self.view.rows['a'].context_hint[1],A)
        self.b.set_session_contexts({'a':B,'b':A,'c':ContextReading(compacting=True)})
        self.assertIn('正在压缩',self.view.rows['c'].accessibleDescription())
        self.assertEqual(self.b.roster.page,1)
        self.view.overflow.click();self.settle()
        self.assertEqual(list(self.view.rows),['b','c'])
        self.assertEqual(self.view.rows['b'].context_hint[1],A)
        self.b.set_session_contexts({})
        self.assertNotIn('0%',self.view.rows['b'].accessibleDescription())

    def test_expand_during_sample_then_reverse_without_losing_value(self):
        b=self.b;normal=b.size()
        b.toggle_details()
        b.set_session_contexts({'a':B,'b':A})
        self.settle()
        row=self.view.rows['a']
        regions=row.transition_regions()
        self.assertEqual(row.height(),43)
        self.assertFalse(regions['context'].intersects(regions['detail']))
        self.assertFalse(regions['context'].intersects(regions['badge']))
        self.assertEqual(row.context_hint[1],B)
        self.assertEqual(b.width(),360)
        b.toggle_details();self.settle()
        self.assertEqual(b.size(),normal)
        self.assertEqual(self.view.rows['a'].context_hint[1],B)

    def test_hover_whole_row_stays_open_during_refresh_and_uses_shared_surface(self):
        b=self.b;row=self.view.rows['b']
        h=self.h
        QTest.mouseMove(b,QPoint(3,b.height()-3))
        QTest.mouseMove(row,QPoint(row.width()-5,row.height()//2))
        end=time.monotonic()+2
        while time.monotonic()<end and not h.popup.isVisible():QTest.qWait(20)
        self.assertTrue(h.popup.isVisible())
        self.assertEqual(h.popup.title,'研究执行')
        self.assertIn('7.0K',h.popup.subtitle)
        self.assertEqual(h.popup.width(),b.normal_card_width())
        self.assertTrue(h.popup.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating))
        self.assertTrue(h.popup.windowFlags()&Qt.WindowType.WindowTransparentForInput)
        self.assertFalse(h.popup.geometry().intersects(QRect(row.mapToGlobal(QPoint()),row.size())))
        h.popup.animation.setCurrentTime(h.popup.animation.duration())
        with patch.object(h.popup,'hide',wraps=h.popup.hide) as hide:
            b.set_session_contexts({'b':A})
            self.assertEqual(h.popup.level,1.)
            self.assertEqual(h.popup.context_reading,A)
            hide.assert_not_called()
        QTest.mouseMove(self.view.rows['a'],QPoint(6,7));APP.processEvents()
        self.assertEqual(h.popup.title,'研究规划')
        self.assertEqual(h.popup.context_reading,EMPTY)
        QTest.mouseMove(b._header_actions[0],QPoint(6,6));APP.processEvents()
        self.assertIsNone(h.popup.context_reading)

    def test_detail_warning_and_unknown_limit_never_promise_a_fixed_time(self):
        row=self.view.rows['b']
        self.h.target=weakref.ref(row);self.h._show()
        self.b.set_session_contexts({'b':ContextReading(249000,258400,244800)})
        self.assertIn('已达到自动压缩参考线',self.h.popup.subtitle)
        self.b.set_session_contexts({'b':ContextReading(249000,258400)})
        self.assertIn('暂无法估算',self.h.popup.subtitle)
        self.assertFalse(self.h.popup.context_reading.near)

    def test_move_only_repairs_a_missed_enter_during_handoff(self):
        h=self.h
        row=self.view.rows['b']
        button=self.b._header_actions[0]
        point=QPointF(button.rect().center())
        def move(buttons):
            event=QMouseEvent(QEvent.Type.MouseMove,point,button.mapToGlobal(point),
                              Qt.MouseButton.NoButton,buttons,Qt.KeyboardModifier.NoModifier)
            self.assertFalse(h.eventFilter(button,event))
        h.target=weakref.ref(row);h._show()
        move(Qt.MouseButton.NoButton)
        self.assertIs(h._target(),row)
        h.eventFilter(row,QEvent(QEvent.Type.Leave))
        move(Qt.MouseButton.LeftButton)
        self.assertIs(h._target(),row)
        move(Qt.MouseButton.NoButton)
        self.assertIs(h._target(),button)
        self.assertEqual(h.popup.title,'刷新')
        self.assertIsNone(h.popup.context_reading)
        self.assertFalse(h.leave.isActive())

    def test_desktop_delivery_filters_hidden_and_never_acts_as_status(self):
        from types import SimpleNamespace
        from desktop import DesktopPet
        host=SimpleNamespace(bubble=self.b,_hidden_activity_sessions={'b'})
        serial=self.b.roster.serial
        DesktopPet.on_activity(host,dict(kind='session_contexts',readings={'a':B,'b':A}))
        self.assertEqual(self.b.roster.serial,serial)
        self.assertEqual(self.view.rows['a'].context_hint[1],B)
        self.assertEqual(self.view.rows['b'].context_hint[1],EMPTY)
        self.assertEqual(self.b.session_contexts,{'a':B})

    def test_navigation_and_press_ownership(self):
        row=self.view.rows['a']
        opened=[];self.b.conversationRequested.connect(opened.append)
        QTest.mouseClick(row,Qt.MouseButton.LeftButton,pos=QPoint(8,row.height()//2))
        self.assertEqual(opened,['a'])
        self.assertFalse(self.b.expanded)
        QTest.mouseClick(row,Qt.MouseButton.LeftButton,pos=row.transition_regions()['divider'].center().toPoint())
        self.settle()
        self.assertTrue(self.b.expanded)
        self.assertEqual(opened,['a'])

    def test_long_titles_theme_changes_and_scaled_cards(self):
        b=self.b
        prev=current()
        try:
            b.roster.update_names({'a':'多会话上下文占用统计与显示效果调整','b':'多会话上下文占用统计与显示效果测试'})
            for name in ('mist','night'):
                activate(name)
                for scale in (1.,1.25,1.5):
                    with patch.object(b,'card_pixels',side_effect=lambda n:round(n*scale)):
                        b.redraw();self.settle()
                        for row in self.view.rows.values():
                            self.assertLess(row.text_left(),row.width()-60)
                            self.assertTrue(row.rect().contains(row.transition_regions()['divider'].toAlignedRect()))
                            self.assertFalse(row.grab().isNull())
                        self.h.target=weakref.ref(self.view.rows['a']);self.h._show()
                        self.assertEqual(self.h.popup.width(),b.normal_card_width())
                        self.h.dismiss(True)
        finally:
            activate(prev)


if __name__=='__main__':
    unittest.main()
