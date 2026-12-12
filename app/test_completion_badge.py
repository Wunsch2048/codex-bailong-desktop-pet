"""Projection of real sessions onto the status, read action and capsule."""
import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import Qt, QPoint, QEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from compact_bubble import CompactBubble
from completion_badge import CompletionBadge
from enhanced_core import ActivityReducer
from settings_controls import set_motion_mode
from unittest.mock import patch

APP = QApplication.instance() or QApplication([])


class CompletionTests(unittest.TestCase):
    def setUp(self):
        self.motion = patch('settings_controls.motion_enabled', return_value=False)
        self.motion.start()
        self.addCleanup(self.motion.stop)
        self.b = CompactBubble()
        self.b.show()
        self.icon = self.b.status_indicator
        self.finish()

    def tearDown(self):
        self.b.close()
        self.b.deleteLater()
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def finish(self):
        for _ in range(2):
            APP.processEvents()
            self.b.size_transition.complete()

    def send(self, **kw):
        self.b.roster.observe(kw)
        if kw.get('kind') == 'complete':
            self.icon.notify_complete(kw)
        else:
            self.icon.observe(kw)
        self.b.refresh_status()
        self.finish()

    def test_only_the_check_acknowledges_the_snapshot_on_press(self):
        b = self.b
        self.send(kind='complete', session='old', turn='1', title='素材整理')
        self.assertEqual(b._status_title.text(), '待查看')
        opened = []
        b.codexRequested.connect(lambda:opened.append(True))
        QTest.mouseClick(self.icon, Qt.MouseButton.LeftButton)
        QTest.mouseClick(b._status_title, Qt.MouseButton.LeftButton)
        self.assertEqual(opened, [True])
        self.assertEqual(self.icon.unread, [('old', '1')])
        check = b._completion_badge
        self.assertTrue(check.isVisible())
        QTest.mousePress(check, Qt.MouseButton.LeftButton)
        self.send(kind='complete', session='new', turn='2', title='新任务')
        QTest.mouseRelease(check, Qt.MouseButton.LeftButton)
        self.finish()
        self.assertEqual(self.icon.unread, [('new','2')])
        self.assertEqual(b._completion_badge.text(), '1')
        QTest.keyClick(b._completion_badge, Qt.Key.Key_Return)
        self.finish()
        self.assertFalse(self.icon.unread)
        self.assertFalse(b._completion_badge.isVisible())
        self.assertEqual(self.icon.motion.state, 'idle')
        self.assertEqual(b._status_title.text(), 'Codex')

    def test_mixed_priority_stable_position_keyboard_and_navigation(self):
        b=self.b
        self.send(kind='complete', session='a', turn='1', title='素材整理')
        for expanded in (False, True):
            b.show_status(expanded)
            self.finish()
            check = b._completion_badge
            landing = check.mapTo(b, QPoint()).x()
            for state,reason,key,title in [
                    ('waiting','approval','ask','待你确认'),('waiting','input','ask','待你输入'),
                    ('responding','','reply','Codex'),('thinking','','think','Codex')]:
                self.send(session='b', state=state, active=1, waiting=int(bool(reason)),
                          waiting_reason=reason, title='界面改进')
                self.assertEqual(self.icon.motion.state,key)
                self.assertEqual(b._status_title.text(),title)
                self.assertEqual(list(b.status_view.rows), ['b','a'])
                self.assertEqual(landing,check.mapTo(b,QPoint()).x())
                self.assertTrue(check.isVisible())
                self.assertLessEqual(landing+check.width(), b.refresh_button.mapTo(b,QPoint()).x())
        b.show_page('settings',QWidget())
        self.finish()
        self.assertEqual([w for w in b.findChildren(CompletionBadge) if w.isVisible()], [b._completion_badge])
        self.send(session='b',state='waiting',waiting_reason='approval',waiting=1,active=1)
        QTest.keyClick(b._completion_badge,Qt.Key.Key_Space)
        self.finish()
        self.assertFalse(self.icon.unread)
        self.assertFalse(b._completion_badge.isVisible())
        self.assertEqual(self.icon.motion.state,'ask')
        self.assertEqual(self.icon.waiting,1)
        self.assertEqual(b.roster.items['b']['waiting_reason'],'approval')

    def test_collaboration_is_distinct_from_a_completed_wait(self):
        r = ActivityReducer()
        for item,expected in [
                (dict(type='event_msg',payload=dict(type='task_started',turn_id='1')), 'think'),
                (dict(type='response_item',payload=dict(type='function_call',name='wait_agent',call_id='1')), 'other'),
                (dict(type='response_item',payload=dict(type='function_call_output',call_id='1',output='{"status":"completed"}')), 'work')]:
            self.send(**r.apply('a',item)[-1])
            self.assertEqual(self.icon.motion.state,expected)
            self.assertEqual(self.icon.waiting,0)
            self.assertFalse(self.icon.unread)

    def test_capsule_does_not_clear_or_conceal_wait_and_exact_count_is_accessible(self):
        b=self.b
        self.icon.unread=[('old',str(i)) for i in range(105)]
        self.send(session='b',state='waiting',waiting_reason='approval',waiting=1,active=1)
        self.assertEqual(b._completion_badge.text(),'99+')
        self.assertIn('105',b._completion_badge.accessibleName())
        b.set_mode('mini')
        self.finish()
        self.assertIn('待确认',b.island.text.text())
        self.assertIn('99+',b.island.text.text())
        QTest.mouseClick(b.island, Qt.MouseButton.LeftButton)
        self.finish()
        self.assertEqual(len(self.icon.unread),105)
        self.assertTrue(b._completion_badge.isVisible())
        self.assertFalse(b.is_island())

    def test_surviving_phase_and_aligned_rows(self):
        self.send(session='a',state='responding',active=1,title='聊天')
        self.send(session='b',state='working',active=2,title='界面测试')
        self.assertEqual(self.icon.motion.state,'work')
        self.send(kind='complete',session='b',turn='1',title='界面测试')
        self.assertEqual(self.icon.motion.state,'reply')
        self.send(session='b',state='complete',active=1)
        self.assertEqual(self.icon.motion.state,'reply')
        first,second=self.b.status_view.rows.values()
        self.assertEqual(first.text_left(),second.text_left())
        self.assertEqual(self.icon.unread,[('b','1')])


if __name__ == '__main__':
    unittest.main()
