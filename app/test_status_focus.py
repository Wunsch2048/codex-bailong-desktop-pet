"""Real indicator, synthetic thread titles and a controlled foreground probe."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication
from conversation_roster import ConversationRoster
from status_indicator import StatusIndicator
from status_focus import FocusWatch, ForegroundTitle, unique_target

APP = QApplication.instance() or QApplication([])


class TitleLookupTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.home/'state_5.sqlite'

    def test_exact_name_or_fallback_title_requires_a_unique_unarchived_active_thread(self):
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute('CREATE TABLE threads(id TEXT PRIMARY KEY,name TEXT,title TEXT,archived INT)')
            db.executemany('INSERT INTO threads VALUES(?,?,?,?)',[
                ('a',' 研究 ','初始问题',0),('b',None,'研究执行',0),
                ('c','研究','',1),('d','  ','研究执行',0),('e',None,'旁观',0)])
        self.assertEqual(unique_target(self.home,'研究',('a','b')),'a')
        for title in ('初始问题','研究执行','研','旁观',None,'','x'*520):
            self.assertEqual(unique_target(self.home,title,('a','b')),'')
        self.assertEqual(unique_target(self.home,'研究',('b','c')),'')

    def test_no_database_creation_or_guessing_on_an_unsupported_schema(self):
        self.assertEqual(unique_target(self.home,'研究',('a','b')),'')
        self.assertFalse(self.path.exists())
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute('CREATE TABLE threads(id TEXT,title TEXT)')
        self.assertEqual(unique_target(self.home,'研究',('a','b')),'')

    def test_confirms_window_and_title_after_query_and_disallows_non_codex(self):
        probe=ForegroundTitle.__new__(ForegroundTitle)
        probe.foreground=Mock(return_value=None)
        probe.title=Mock(return_value='研究')
        self.assertEqual(probe.resolve(self.home,('a','b')),'')
        probe.title.assert_not_called()
        with patch('status_focus.unique_target',return_value='a'):
            probe.foreground=Mock(return_value=(13,87))
            self.assertEqual(probe.resolve(self.home,('a','b')),'a')
            probe.foreground=Mock(side_effect=[(13,87),(19,87)])
            self.assertEqual(probe.resolve(self.home,('a','b')),'')
            probe.foreground=Mock(return_value=(13,87))
            probe.title.side_effect=['研究','另一个会话']
            self.assertEqual(probe.resolve(self.home,('a','b')),'')
            probe.title.side_effect=OSError()
            self.assertEqual(probe.resolve(self.home,('a','b')),'')

    def test_worker_discards_a_late_result_and_releases_the_probe_on_hide(self):
        stop,entered,resume,received,closed=[threading.Event() for i in range(5)]
        self.addCleanup(stop.set)
        self.addCleanup(resume.set)
        results=[]
        class Probe:
            def resolve(self,home,targets):
                if targets[0]=='a':
                    entered.set();resume.wait(2)
                return targets[0]
            def close(self):
                closed.set()
        def accept(version,sid):
            results.append((version,sid));received.set()
        worker=FocusWatch(self.home,stop,accept,Probe)
        self.assertFalse(worker.started)
        worker.track(('a','b'))
        self.assertTrue(entered.wait(2))
        version=worker.track(('c','d'))
        self.assertEqual(version,worker.track(('c','d')))
        resume.set()
        self.assertTrue(received.wait(2))
        self.assertEqual(results,[(version,'c')])
        worker.track(())
        self.assertTrue(closed.wait(2))


class ConcurrentIndicatorTests(unittest.TestCase):
    def setUp(self):
        self.now=5.
        self.icon=StatusIndicator(clock=lambda:self.now)
        self.icon.roster=ConversationRoster()
        self.icon.focus_watch=Mock()
        self.icon.focus_watch.track.return_value=6
        self.icon.show()
        APP.processEvents()

    def tearDown(self):
        self.icon.close()
        self.icon.deleteLater()
        APP.sendPostedEvents(None,QEvent.Type.DeferredDelete)

    def event(self,sid,state,active,waiting=0,**more):
        e=dict(session=sid,state=state,active=active,waiting=waiting,**more)
        self.icon.roster.observe(e)
        self.icon.observe(e)
        self.now+=.42

    def roles(self):
        m=self.icon.motion
        return m.state,m.secondary,m.alert

    def test_fallback_is_stable_and_only_competing_phases_start_the_watch(self):
        self.event('a','responding',1)
        self.event('b','responding',2)
        self.assertEqual(self.roles(),('reply','reply',''))
        self.assertEqual(self.icon._targets,())
        self.event('c','working',3,display='正在等待其他聊天')
        self.assertEqual(self.roles(),('reply','other',''))
        self.event('d','working',4)
        self.assertEqual(self.roles(),('work','reply',''))
        self.event('e','thinking',5)
        self.event('b','responding',5)
        self.assertEqual(self.roles(),('think','work',''))
        self.assertEqual(self.icon._targets,('a','b','c','d','e'))
        self.assertEqual(self.icon.waiting,0)
        self.assertNotIn('待你',self.icon.accessibleName())
        self.icon.hide()
        self.assertEqual(self.icon._targets,())
        self.assertFalse(self.icon.timer.isActive())

    def test_verified_foreground_and_stale_answers_do_not_reorder_the_roster(self):
        self.event('a','thinking',1)
        self.event('b','working',2)
        before=self.icon.motion.sample(self.now)
        self.icon._receive_focus(5,'b')
        self.icon._receive_focus(6,'inactive')
        self.assertEqual(self.roles(),('think','work',''))
        self.icon._receive_focus(6,'b')
        self.assertEqual(self.roles(),('work','think',''))
        self.assertEqual(self.icon.motion.sample(self.now),before)
        self.assertEqual(list(self.icon.roster.items),['a','b'])
        self.icon.freeze_motion()
        self.icon._sync()
        self.icon.resume_motion()
        self.assertEqual(self.roles(),('work','think',''))
        self.icon._receive_focus(6,'')
        self.assertEqual(self.roles(),('think','work',''))

    def test_actions_and_unread_remain_independent_of_active_work(self):
        self.event('a','thinking',1)
        self.event('b','working',2)
        self.icon._receive_focus(6,'b')
        self.event('b','waiting',2,1,waiting_reason='approval')
        self.assertEqual(self.roles(),('think','','ask'))
        self.assertEqual(self.icon.glyph_key(),'ask')
        self.assertIn('待你确认',self.icon.accessibleName())
        self.icon.notify_complete(dict(session='a',turn='one'))
        self.assertEqual(self.roles(),('ask','',''))
        self.assertIn('1 条完成提醒',self.icon.accessibleName())
        self.icon.roster.observe(dict(session='a',kind='complete'))
        self.event('b','working',1,display='正在等待其他聊天')
        self.assertEqual(self.roles(),('other','','done'))
        self.assertEqual(self.icon.visual(),'busy')
        self.assertEqual(self.icon.waiting,0)
        self.assertTrue(self.icon.acknowledge('a'))
        self.assertEqual(self.roles(),('other','',''))

    def test_completed_background_or_stale_session_does_not_replace_verified_activity(self):
        self.event('a','thinking',1)
        self.event('b','responding',2)
        self.icon._receive_focus(6,'b')
        self.icon.notify_complete(dict(session='b',turn='reply'))
        self.assertEqual(self.roles(),('think','','done'))
        self.assertEqual(self.icon._targets,())
        self.icon._receive_focus(6,'b')
        self.assertEqual(self.roles(),('think','','done'))
        self.event('c','waiting',2,1,waiting_reason='input')
        self.assertIn('待你输入',self.icon.accessibleName())
        self.assertTrue(self.icon.unread)
        self.assertNotEqual(self.icon.motion.state,'ask')
        self.assertEqual(self.icon.motion.alert,'ask')

    def test_only_real_completions_bounce_and_stale_receipts_cannot_restart_it(self):
        self.icon.notify_complete(dict(session='a',turn='1'))
        kick=self.icon.motion._kick
        self.now+=.31
        old=self.icon.motion.sample(self.now)
        self.icon.notify_complete(dict(session='b',turn='1'))
        self.assertEqual(self.icon.motion.sample(self.now),old)
        self.assertEqual(self.icon.motion._kick,kick)
        self.now+=1.
        self.assertFalse(self.icon.notify_complete(dict(session='a',turn='1')))
        self.assertEqual(self.icon.motion._kick,kick)
        self.event('c','working',1)
        self.event('c','idle',0)
        self.assertEqual(self.roles(),('done','',''))
        self.assertIsNone(self.icon.motion._kick)
