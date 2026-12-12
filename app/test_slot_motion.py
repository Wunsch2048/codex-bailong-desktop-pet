"""Intermediate pixels, interruption and hit targets on the two status cards."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
import settings_controls
from compact_bubble import CompactBubble
from surface_morph import pixel_size, raster_offset

APP=QApplication.instance() or QApplication([])


class SlotTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('settings_controls._system_motion_enabled',return_value=True))
        self.enterContext(patch('public_status.QNetworkAccessManager'))
        self.addCleanup(settings_controls.set_motion_mode,settings_controls._motion_mode)
        settings_controls.set_motion_mode('performance')
        self.b=CompactBubble()
        self.b.show()
        self.settle()

    def settle(self):
        APP.processEvents()
        self.b.size_transition.complete()
        self.b.size_transition.release_landing()
        APP.processEvents()

    def tearDown(self):
        self.b.size_transition.complete()
        self.b.close()
        self.b.deleteLater()
        APP.sendPostedEvents(None,QEvent.Type.DeferredDelete)

    def observe(self,sid,state,**kw):
        b=self.b
        item=dict(session=sid,state=state,title='会话'+sid,**kw)
        b.roster.observe(item)
        b.status_indicator.observe(item)
        b.refresh_status()

    def test_title_is_interruptible_and_an_ordinary_refresh_keeps_its_clock(self):
        b=self.b
        self.observe('a','thinking',active=1)
        settings_controls.set_motion_mode('quality')
        title=b._status_title
        position=title.mapTo(b,QPoint())
        animation=title.roll.animation
        original=title.roll.snapshot(title._draw).toImage()
        self.observe('a','waiting',waiting_reason='approval',active=1,waiting=1)
        self.assertEqual(title.roll.previous.toImage(),original)
        animation.setCurrentTime(80)
        mid=title.roll.snapshot(title._draw).toImage()
        self.assertNotEqual(mid,original)
        b.redraw()
        self.assertEqual(animation.currentTime(),80)
        self.assertEqual(title.roll.snapshot(title._draw).toImage(),mid)
        self.observe('a','responding',active=1)
        self.assertEqual(title.roll.direction,-1)
        self.assertEqual(title.roll.previous.toImage(),mid)
        self.assertEqual(position,title.mapTo(b,QPoint()))
        animation.setCurrentTime(animation.duration())
        self.assertEqual(title.roll.snapshot(title._draw).toImage(),original)
        self.assertIsNone(title.roll.previous)

    def test_unread_enter_roll_exit_and_reentry(self):
        b=self.b
        mark=b._completion_badge
        icon=b.status_indicator
        settings_controls.set_motion_mode('quality')
        def refresh():
            b._update_header()
            b._header.layout().activate()
        icon.notify_complete(dict(session='a',turn='1'))
        refresh()
        mark.visibility.setCurrentTime(55)
        self.assertTrue(0<mark.reveal<1)
        mark.visibility.setCurrentTime(mark.visibility.duration())
        icon.notify_complete(dict(session='b',turn='2'))
        refresh()
        self.assertIsNotNone(mark.roll.previous)
        self.assertEqual(mark.roll.direction,1)
        icon.acknowledge_keys([('a','1')])
        refresh()
        self.assertEqual(mark.roll.direction,-1)
        mark.click()
        refresh()
        self.assertFalse(mark.isEnabled())
        mark.visibility.setCurrentTime(45)
        fraction=mark.reveal
        self.assertTrue(0<fraction<1)
        icon.notify_complete(dict(session='c',turn='3'))
        refresh()
        self.assertAlmostEqual(mark.reveal,fraction)
        self.assertTrue(mark.isEnabled())
        mark.visibility.setCurrentTime(mark.visibility.duration())
        self.assertEqual(mark.reveal,1)
        self.assertTrue(mark.isVisible())
        self.assertEqual(icon.unread,[('c','3')])

    def test_page_turns_preserve_slots_and_pick_up_the_actual_middle_frame(self):
        b=self.b
        for sid in 'ABC':
            self.observe(sid,'working',active=3,display='正在执行'+sid)
        for full in (False,True):
            settings_controls.set_motion_mode('performance')
            b.show_status(full)
            self.settle()
            view=b.status_view
            settings_controls.set_motion_mode('quality')
            initial=tuple(view.rows)
            slots=[row.y() for row in view.rows.values()]
            def frames():
                return [row.slot.snapshot(row._draw_row).toImage() for row in view.rows.values()]
            before=frames()
            for i in range(3):
                view.overflow.click()
                self.assertEqual([row.y() for row in view.rows.values()],slots)
                self.assertEqual([row.slot.previous.toImage() for row in view.rows.values()],before)
                for row in view.rows.values():
                    a=row.slot.animation
                    a.setCurrentTime(a.duration()//2)
                self.assertNotEqual(before,frames())
                before=frames()
            self.assertEqual(tuple(view.rows),initial)
            opened=[]
            row=next(iter(view.rows.values()))
            row.conversationRequested.connect(opened.append)
            row.expand.connect(lambda:opened.append('expand'))
            QTest.mousePress(row,Qt.MouseButton.LeftButton,pos=QPoint(8,8))
            row.slot.animation.setCurrentTime(row.slot.animation.duration())
            QTest.mouseRelease(row,Qt.MouseButton.LeftButton,pos=QPoint(8,8))
            self.assertFalse(opened)
            QTest.mouseClick(row,Qt.MouseButton.LeftButton,pos=QPoint(8,8))
            self.assertEqual(opened,[initial[0]])
            for row in view.rows.values():row.slot.finish()

    def test_idle_slot_hides_cleanly_and_performance_mode_has_no_roll(self):
        b=self.b
        settings_controls.set_motion_mode('quality')
        self.observe('a','thinking',active=1)
        self.assertIsNotNone(b.status_view.rows['a'].slot.previous)
        self.observe('a','idle',active=0)
        self.assertIsNotNone(b.status_view.slot.previous)
        b.hide()
        self.assertIsNone(b.status_view.slot.previous)
        settings_controls.set_motion_mode('performance')
        b.show()
        self.observe('b','waiting',active=1,waiting=1,waiting_reason='input')
        self.assertIsNone(b._status_title.roll.previous)
        self.assertIsNone(b.status_view.rows['b'].slot.previous)

    def test_first_session_leaves_without_pasting_survivor_twice(self):
        b=self.b
        self.observe('first','working',active=2)
        self.observe('second','thinking',active=2)
        self.settle()
        settings_controls.set_motion_mode('quality')
        self.observe('first','idle',active=1)
        t=b.size_transition
        self.assertTrue(t.running)
        m=t.morph
        self.assertTrue(m.status_height_only and m._retain_tail)
        canvas=t.canvas_rect
        ratio=m.end.frame.devicePixelRatioF()
        final=m.end.frame.toImage()
        end=m.end.shared_bounds['conversations']
        y1=pixel_size(end.top(),ratio)
        y2=pixel_size(end.bottom(),ratio)
        for f in (.08,.18,.32,.58):
            frame=QPixmap(pixel_size(canvas.width(),ratio),pixel_size(canvas.height(),ratio))
            frame.setDevicePixelRatio(ratio)
            frame.fill(Qt.GlobalColor.transparent)
            p=QPainter(frame)
            m.paint(p,f,canvas)
            p.end()
            rect=m.geometry(f)
            origin=raster_offset(rect.topLeft(),canvas.topLeft(),ratio,m.end.screen_origin)
            bottom=pixel_size(rect.height()-(m.end.rect.height()-end.bottom()),ratio)
            left=pixel_size(end.left(),ratio)
            width=pixel_size(end.width(),ratio)-2
            x=pixel_size(origin.x(),ratio)+left
            y=pixel_size(origin.y(),ratio)+bottom-y2+y1
            self.assertEqual(frame.toImage().copy(x,y,width,y2-y1),final.copy(left,y1,width,y2-y1))

    def test_height_change_keeps_chart_and_footer_motion(self):
        from datetime import date
        b=self.b
        day=date.today().isoformat()
        b.windows=[dict(name='一周',remaining=68,resetsAt=None)]
        b.token_snapshot=dict(month=day[:7],days={day:90520000})
        b.live_output_rate=dict(rate=44.2)
        self.observe('a','working',active=1)
        b.redraw()
        self.settle()
        plot=b.status_hover_plot()
        q=b.quota_summary_card
        self.assertTrue(q.values)
        settled=dict(q.values)
        settings_controls.set_motion_mode('quality')
        today,live=b.today_tokens_card,b.live_rate_card
        b.token_snapshot=dict(month=day[:7],days={day:90580000})
        today.set_data(b.token_snapshot)
        b.live_output_rate=dict(rate=31.7)
        live.set_data(b.live_output_rate)
        for card in (live,today):card.roll.animation.setCurrentTime(40)
        self.observe('b','working',active=2)
        t=b.size_transition
        self.assertTrue(t.running)
        self.assertEqual(plot.reveal.progress,1.)
        self.assertEqual(q.values,settled)
        before=t.morph.end.frame.toImage()
        for card in (live,today):
            self.assertTrue(card.roll.on_surface)
            card.roll.animation.setCurrentTime(150)
        t.animation.setCurrentTime(110)
        after=t.morph.end.frame.toImage()
        for key in ('today_tokens','live_rate'):
            bounds=t.morph.end.shared_bounds[key]
            rect=bounds.toRect()
            ratio=before.devicePixelRatio()
            rect.setRect(*(round(v*ratio) for v in rect.getRect()))
            self.assertNotEqual(after.copy(rect),before.copy(rect))
        t.complete()
        self.assertEqual(plot.reveal.progress,1.)
        for card in (live,today):
            self.assertFalse(card.roll.on_surface)
            self.assertEqual(card.roll.animation.currentTime(),150)
            self.assertEqual(card.roll.animation.state(),card.roll.animation.State.Running)
        plot.begin_reveal();plot.start_reveal()
        plot.reveal.animation.setCurrentTime(143)
        self.observe('b','idle',active=1)
        self.assertTrue(t.running)
        t.complete();t.release_landing()
        self.assertEqual(plot.reveal.animation.currentTime(),143)
        self.assertEqual(plot.reveal.animation.state(),plot.reveal.animation.State.Running)
        self.observe('b','working',active=2)
        b.hide()
        self.assertFalse(t._layout_rolls or t._layout_reveals)
        for card in (live,today):
            self.assertFalse(card.roll.on_surface)
            self.assertEqual(card.roll.animation.state(),card.roll.animation.State.Stopped)

    def test_completion_before_roster_update_keeps_the_surviving_activity(self):
        self.observe('a','thinking',active=1)
        self.observe('b','working',active=2,display='正在等待其他聊天')
        self.b.status_indicator.notify_complete(dict(session='b',turn='t'))
        self.assertEqual(self.b.status_indicator.glyph_key(),'think')
