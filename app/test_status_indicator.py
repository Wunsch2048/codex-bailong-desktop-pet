import os
os.environ['QT_QPA_PLATFORM']='offscreen'
import unittest,tempfile,json,math
from pathlib import Path
from unittest.mock import patch
from PySide6.QtTest import QTest
from PySide6.QtCore import Qt,QPoint
from PySide6.QtGui import QImage,QPainter,QRegion
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication,QWidget
from status_indicator import StatusIndicator
from status_ribbon import RibbonMotion
from compact_bubble import CompactBubble

app=QApplication.instance() or QApplication([])

class IndicatorTests(unittest.TestCase):
    def test_precise_cadence_and_frames_do_not_repeat_semantic_ui_sync(self):
        self.assertEqual(self.icon.timer.timerType(),Qt.TimerType.PreciseTimer)
        self.assertFalse(self.icon.timer.isActive())
        self.icon.observe(dict(state='working',active=1))
        self.assertEqual(self.icon.timer.interval(),16)
        self.assertTrue(self.icon.timer.isActive())
        with patch.object(self.icon,'_sync',wraps=self.icon._sync) as sync:
            for _ in range(50):self.now+=.016;self.icon._tick()
            sync.assert_not_called()
        self.icon.observe(dict(state='idle',active=0))
        self.assertEqual(self.icon.timer.interval(),16)  # Complete the morph first.
        self.assertTrue(self.icon.timer.isActive())
        self.now+=.6;self.icon._tick();self.assertFalse(self.icon.timer.isActive())
        self.icon.hide();self.assertFalse(self.icon.timer.isActive())
    def setUp(self):
        self.enterContext(patch('settings_controls._system_motion_enabled',return_value=True))
        self.enterContext(patch('settings_controls._motion_mode','quality'))
        self.now=100.
        self.icon=StatusIndicator(clock=lambda:self.now);self.icon.show();app.processEvents()
    def tearDown(self):
        self.icon.close();self.icon.deleteLater();app.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    def test_activity_changes_keep_the_busy_clock_and_retarget_each_symbol(self):
        self.icon.observe(dict(state='thinking',active=1));start=self.icon.busy_since
        self.assertEqual(self.icon.motion.state,'think')
        self.now+=.7
        for state,key in (('working','work'),('responding','reply')):
            before=self.icon.motion.sample(self.now)
            self.icon.observe(dict(state=state,active=1))
            self.assertEqual(self.icon.motion.sample(self.now),before)
            self.assertEqual(self.icon.motion.state,key)
            self.now+=.32
            self.assertNotEqual(self.icon.motion.sample(self.now),before)
        self.assertEqual(self.icon.busy_since,start);self.assertEqual(self.icon.visual(),'busy')
        self.assertTrue(self.icon.timer.isActive())
    def test_ribbon_and_arcs_stay_inside_and_keep_stroke_identity_across_loop_seams(self):
        for state in ('think','work','reply'):
            motion=RibbonMotion(0);motion.set_state(state,0,animate=False)
            for frame in range(1081):
                pose=motion.sample(frame/100)
                self.assertEqual(len(pose),2)
                for part in pose:
                    self.assertGreater(min(min(x,y,16-x,16-y) for x,y in part.p)-part.w/2,.8)
            if state=='think':
                # Slowdown after six seconds postpones the six-beat boundary.
                a,b=6.,12.
                for _ in range(48):
                    m=(a+b)/2;x=m-6
                    if 6+.58*x+.42*(1-math.exp(-x))<8.16:a=m
                    else:b=m
                period=b
            else:period=1.43 if state=='work' else 1.38
            for first,last in zip(motion.sample(0),motion.sample(period)):
                self.assertLess(max(math.dist(u,v) for u,v in zip(first.p,last.p)),1e-8)
                self.assertAlmostEqual(first.w,last.w)
                for ca,cb in zip(first.c,last.c):self.assertLess(math.dist(ca,cb),1e-8)
            for left,right in zip(motion.sample(period-.0001),motion.sample(period+.0001)):
                self.assertLess(max(math.dist(u,v) for u,v in zip(left.p,right.p)),.02)
    def test_busy_render_has_two_visible_arcs_and_no_clipped_edges(self):
        self.icon.observe(dict(state='working',active=1))
        self.icon.motion.settle()
        for island in (False,True):
            self.icon.set_island(island)
            for scale in (1,1.25,1.5,2,4):
                for elapsed in (0,.4,.95,1.6,2.75,4.55,10.799):
                    self.now=100+elapsed
                    side=round(16*scale)
                    image=QImage(side,side,QImage.Format.Format_ARGB32_Premultiplied)
                    image.fill(Qt.GlobalColor.transparent)
                    painter=QPainter(image);painter.scale(scale,scale)
                    self.icon.render(painter,QPoint(),QRegion(),QWidget.RenderFlag.DrawChildren);painter.end()
                    if scale==4:
                        for stroke in self.icon.motion.sample(self.icon._motion_now()):
                            x,y=stroke.p[16]
                            self.assertGreater(image.pixelColor(round(x*scale),round(y*scale)).alpha(),250)
                        self.assertEqual(image.pixelColor(side//2,side//2).alpha(),0)
                    self.assertTrue(any(image.pixelColor(x,y).alpha()>150 for x in range(side) for y in range(side)))
                    border=[(i,0) for i in range(side)]+[(i,side-1) for i in range(side)]+[(0,i) for i in range(side)]+[(side-1,i) for i in range(side)]
                    # Fractional DPR antialiasing must not produce a solid edge.
                    self.assertLess(max(image.pixelColor(x,y).alpha() for x,y in border),128)
    def test_status_glyph_cannot_acknowledge_by_mouse_or_keyboard(self):
        self.icon.observe(dict(state='working',active=1))
        event=dict(session='a',turn='1')
        self.assertTrue(self.icon.notify_complete(event));self.assertEqual(self.icon.visual(),'attention')
        self.icon.observe(dict(state='complete',active=0));self.now+=.5
        self.assertFalse(self.icon.notify_complete(event));self.assertEqual(self.icon.completed_at,100.)
        self.now+=2;self.icon._tick()
        self.assertEqual(self.icon.visual(),'attention');self.assertFalse(self.icon.timer.isActive())
        self.icon.observe(dict(state='idle',active=0));self.assertEqual(self.icon.visual(),'attention')
        QTest.mouseClick(self.icon,Qt.MouseButton.LeftButton)
        QTest.keyClick(self.icon,Qt.Key.Key_Return);QTest.keyClick(self.icon,Qt.Key.Key_Space)
        self.assertEqual(self.icon.focusPolicy(),Qt.FocusPolicy.NoFocus)
        self.assertEqual(self.icon.unread,[('a','1')])
        self.assertEqual(self.icon.visual(),'attention')
        self.assertTrue(self.icon.acknowledge_keys([('a','1')]))
        self.assertEqual(self.icon.visual(),'idle');self.assertFalse(self.icon.unread)
        self.now+=1;self.icon.observe(dict(state='thinking',active=1));self.assertEqual(self.icon.visual(),'busy')
    def test_parallel_activity_cannot_clear_unread_notice(self):
        self.icon.observe(dict(state='working',active=2));self.icon.notify_complete(dict(session='a',turn='1'))
        self.icon.observe(dict(state='complete',active=1));self.assertEqual(self.icon.visual(),'busy')
        self.now+=2;self.icon._tick()
        self.assertEqual(self.icon.motion.state,'work');self.assertTrue(self.icon.timer.isActive())
        self.assertEqual(self.icon.unread,[('a','1')])
        self.assertIn('1 条完成提醒',self.icon.toolTip())
        self.icon.acknowledge();self.assertEqual(self.icon.visual(),'busy')
        self.assertNotIn('完成提醒',self.icon.accessibleName())
        self.now+=1;self.icon._tick();self.assertEqual(self.icon.visual(),'busy');self.assertTrue(self.icon.timer.isActive())
    def test_collaboration_is_a_static_chat_symbol_and_not_a_request(self):
        self.icon.notify_complete(dict(session='a',turn='1'))
        self.icon.observe(dict(state='working',active=1,display='正在等待其他聊天'))
        self.now+=.25;self.icon._tick()
        self.assertEqual((self.icon.motion.state,self.icon.visual(),self.icon.waiting),('other','busy',0))
        self.assertIn('无需你操作',self.icon.accessibleName())
        self.assertFalse(self.icon.timer.isActive())
        self.icon.observe(dict(state='working',active=1,display='已等待聊天'))
        self.assertEqual(self.icon.motion.state,'work')
        self.assertTrue(self.icon.timer.isActive())
        for reason,title in (('input','待你输入'),('approval','待你确认')):
            self.icon.observe(dict(state='waiting',waiting=1,waiting_reason=reason))
            self.assertEqual(self.icon.motion.state,'ask')
            self.assertIn(title,self.icon.accessibleName())
            self.assertEqual(self.icon.unread,[('a','1')])
    def test_reduced_motion_settles_without_losing_semantics_and_can_resume(self):
        self.icon.observe(dict(state='thinking',active=1))
        self.now+=.085
        self.assertTrue(self.icon.motion.transitioning(self.icon._motion_now()))
        with patch('settings_controls._motion_mode','performance'):
            self.icon.motion_policy_changed()
            self.assertFalse(self.icon.timer.isActive())
            self.assertFalse(self.icon.motion.transitioning(self.icon._motion_now()))
            self.icon.observe(dict(state='responding',active=1))
            self.assertEqual(self.icon.motion.state,'reply')
            self.assertFalse(self.icon.timer.isActive())
            frame=self.icon.grab().toImage()
            self.now+=3.
            self.assertEqual(self.icon.grab().toImage(),frame)
        self.icon.motion_policy_changed()
        self.assertTrue(self.icon.timer.isActive())
        self.assertEqual(self.icon.motion.state,'reply')
    def test_read_old_failed_turn_removes_roster_notice_and_never_resurrects(self):
        import sqlite3
        from contextlib import closing
        from session_read_state import ReadAcknowledgements
        from conversation_roster import ConversationRoster
        with tempfile.TemporaryDirectory() as folder:
            home=Path(folder);store=home/'notifications.json';self.icon.set_store(store,home)
            (home/'.codex-global-state.json').write_text(json.dumps({'electron-thread-read-state-v1':dict(version=1,unreadByIdentity={'account':{'local:host':['b']}})}),encoding='utf-8')
            with closing(sqlite3.connect(home/'thread_history_1.sqlite')) as db,db:
                db.execute('CREATE TABLE thread_turns(thread_id TEXT,turn_id TEXT,status TEXT,rollout_ordinal INTEGER)')
                db.executemany('INSERT INTO thread_turns VALUES (?,?,?,?)',[('a','old','failed',1),('a','new','inProgress',2),('b','done','completed',1)])
            roster=ConversationRoster()
            for event in [dict(kind='complete',session='a',turn='old'),dict(kind='complete',session='b',turn='done')]:
                self.icon.notify_complete(event);roster.observe(event)
            running=dict(kind='status',session='a',turn='new',state='working',active=1)
            self.icon.observe(running);roster.observe(running)
            self.assertEqual(self.icon.unread,[('b','done')])
            reader=ReadAcknowledgements();self.assertEqual(reader.poll(home,self.icon.unread,100),[])
            self.now=104;keys=reader.poll(home,self.icon.unread,104)
            self.assertFalse(self.icon.acknowledge_seen(keys));self.assertEqual(self.icon.unread,[('b','done')])
            chosen,_=roster.selection(self.icon.unread)
            self.assertEqual([(v['session'],v['state']) for v in chosen],[('b','complete'),('a','working')])
            restored=StatusIndicator();restored.set_store(store,home)
            self.assertEqual(restored.unread,[('b','done')]);self.assertFalse(restored.notify_complete(dict(session='a',turn='old')))
            restored.deleteLater()
    def test_idle_and_hidden_do_not_tick_but_visible_work_resumes(self):
        self.assertFalse(self.icon.timer.isActive())
        pose=self.icon.motion.sample(self.icon._motion_now())
        self.icon.hide();self.assertFalse(self.icon.timer.isActive())
        self.now+=10;self.assertEqual(pose,self.icon.motion.sample(self.icon._motion_now()))
        self.icon.show();self.assertFalse(self.icon.timer.isActive())
        self.icon.observe(dict(state='working',active=1));start=self.icon.busy_since
        self.icon.hide();self.assertFalse(self.icon.timer.isActive());self.now+=10
        self.icon.show();self.assertTrue(self.icon.timer.isActive());self.assertEqual(self.icon.busy_since,start)
        self.icon.notify_complete(dict(session='visible-task',turn='completed-turn'));self.icon.hide();self.now+=3;self.icon.show()
        self.assertEqual(self.icon.visual(),'attention');self.assertFalse(self.icon.timer.isActive())
    def test_ambiguous_status_keeps_notice_and_actual_reply_acknowledges(self):
        self.icon.notify_complete(dict(session='a',turn='1'))
        self.icon.notify_complete(dict(session='b',turn='1'))
        self.icon.observe(dict(state='thinking',session='a',active=1))
        self.assertEqual(len(self.icon.unread),2)
        self.icon.observe(dict(state='thinking',session='c',user_message=True,active=1))
        self.assertEqual(len(self.icon.unread),2)
        self.icon.observe(dict(state='thinking',session='a',user_message=True,active=1))
        self.assertEqual(self.icon.unread,[('b','1')]);self.assertEqual(self.icon.visual(),'busy')
        self.assertEqual(self.icon.glyph_key(),'think')
        self.icon.observe(dict(state='thinking',session='b',user_message=True,active=2))
        self.assertEqual(self.icon.glyph_key(),'work');self.assertFalse(self.icon.unread)
        self.now+=1;self.icon._tick();self.assertEqual(self.icon.visual(),'busy')

    def test_relay_work_retires_only_resumed_session_and_restores_running_row(self):
        from conversation_roster import ConversationRoster
        roster=ConversationRoster()
        for sid in ('a','b'):
            event=dict(kind='complete',session=sid,turn='one')
            self.icon.notify_complete(event);roster.observe(event)
        for sid,remaining in [('a',[('b','one')]),('b',[])]:
            event=dict(kind='status',session=sid,turn='two',state='thinking',active=2)
            self.icon.observe(event);roster.observe(event)
            self.assertEqual(self.icon.unread,remaining)
            chosen,_=roster.selection(self.icon.unread)
            self.assertEqual(next(v for v in chosen if v['session']==sid)['state'],'thinking')
            self.assertIsNone(self.icon.acknowledged_at)
        self.assertEqual(self.icon.visual(),'busy')
        self.assertIsNone(self.icon.completed_at)
        self.assertFalse(self.icon.notify_complete(dict(session='a',turn='one')))
        self.assertTrue(self.icon.notify_complete(dict(session='a',turn='two')))
        self.assertEqual(self.icon.unread,[('a','two')])

    def test_resumed_work_uses_session_identity_and_each_working_state(self):
        for state in ('thinking','working','responding'):
            with self.subTest(state=state):
                sid='12345678-1234-1234-1234-123456789abc'
                self.icon.notify_complete(dict(session=sid,turn=state+'-old'))
                self.icon.observe(dict(session='local:host:'+sid,turn=state+'-new',state=state,active=1))
                self.assertFalse(self.icon.unread)
                self.assertEqual(self.icon.visual(),'busy')

    def test_unknown_other_session_idle_waiting_and_completed_turn_do_not_retire(self):
        self.icon.notify_complete(dict(session='a',turn='one'))
        self.icon.notify_complete(dict(session='a',turn='two'))
        for event in [dict(state='working',active=1),
                      dict(session='b',turn='three',state='working',active=1),
                      dict(session='a',state='thinking',active=1),
                      dict(session='a',turn='three',state='waiting',active=1),
                      dict(session='a',turn='three',state='idle',active=1),
                      dict(session='a',turn='three',state='offline',active=0),
                      dict(session='a',turn='one',state='working',active=1)]:
            self.icon.observe(event)
            self.assertEqual(self.icon.unread,[('a','one'),('a','two')])
        self.icon.observe(dict(session='a',turn='three',state='working',active=1))
        self.assertFalse(self.icon.unread)

    def test_reducer_auto_continuation_without_user_message_retires_notice(self):
        from enhanced_core import ActivityReducer
        r=ActivityReducer()
        def feed(sid,typ,**fields):
            for event in r.apply(sid,dict(type='event_msg',payload=dict(type=typ,**fields))):
                if event['kind']=='complete':self.icon.notify_complete(event)
                elif event['kind']=='status':self.icon.observe(event)
        feed('a','task_started',turn_id='one');feed('b','task_started',turn_id='one')
        feed('a','task_complete')
        self.assertEqual(self.icon.unread,[('a','one')])
        feed('b','item_completed',item=dict(type='CommandExecution',status='completed'))
        self.assertEqual(self.icon.unread,[('a','one')])
        feed('a','task_started',turn_id='two')
        self.assertFalse(self.icon.unread);self.assertEqual(self.icon.visual(),'busy')
        feed('a','task_complete')
        self.assertEqual(self.icon.unread,[('a','two')])

    def test_resumed_notice_stays_retired_after_restart_and_old_replay(self):
        with tempfile.TemporaryDirectory() as folder:
            home=Path(folder);store=home/'notifications.json';self.icon.set_store(store,home)
            self.icon.notify_complete(dict(session='a',turn='one'))
            self.icon.notify_complete(dict(session='b',turn='one'))
            self.icon.observe(dict(session='a',turn='two',state='working',active=1))
            self.assertEqual(json.loads(store.read_text())['unread'],[['b','one']])
            restored=StatusIndicator(clock=lambda:self.now)
            try:
                restored.set_store(store,home)
                self.assertEqual(restored.unread,[('b','one')])
                restored.seen.clear()  # Durable deduplication also survives the bounded recent list.
                self.assertFalse(restored.notify_complete(dict(session='a',turn='one')))
                self.assertTrue(restored.notify_complete(dict(session='a',turn='two')))
            finally:restored.close();restored.deleteLater()
    def test_unread_survives_restart_as_a_static_envelope(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'notifications.json';self.icon.set_store(path)
            self.icon.notify_complete(dict(session='a',turn='1'))
            restored=StatusIndicator(clock=lambda:self.now);restored.set_store(path);restored.show()
            try:
                self.assertEqual(restored.visual(),'attention');self.assertFalse(restored.timer.isActive())
                self.assertFalse(restored.notify_complete(dict(session='a',turn='1')))
                restored.acknowledge();self.assertFalse(json.loads(path.read_text())['unread'])
                again=StatusIndicator(clock=lambda:self.now);again.set_store(path)
                self.assertFalse(again.unread);again.deleteLater()
            finally:restored.close();restored.deleteLater()
    def test_long_idle_and_errors_do_not_expire_unread(self):
        self.icon.notify_complete(dict(session='a',turn='1'));self.now+=86400
        self.icon.observe(dict(state='offline',active=0));self.icon._tick()
        self.assertEqual(self.icon.visual(),'warning');self.assertEqual(self.icon.unread,[('a','1')])
        self.now+=.2;self.icon._tick();self.assertFalse(self.icon.timer.isActive())
        self.icon.observe(dict(state='idle',active=0));self.now+=.3;self.icon._tick()
        self.assertEqual(self.icon.visual(),'attention');self.assertFalse(self.icon.timer.isActive())

    def test_warning_is_static_and_no_false_completion_from_text(self):
        self.icon.observe(dict(state='working',active=1,text='部分测试已完成，继续工作'))
        self.assertEqual(self.icon.visual(),'busy')
        self.icon.observe(dict(state='offline',active=0));self.assertEqual(self.icon.visual(),'warning')
        self.now+=.5;self.icon._tick()
        self.assertFalse(self.icon.timer.isActive())
    def test_bubble_redraw_and_navigation_preserve_widget_and_clock(self):
        bubble=CompactBubble();bubble.show();app.processEvents()
        try:
            icon=bubble.status_indicator;icon.observe(dict(state='working',active=1));start=icon.busy_since
            for i in range(6):
                bubble.redraw();app.sendPostedEvents(None,QEvent.Type.DeferredDelete)
                self.assertIs(bubble.status_indicator,icon);self.assertTrue(icon.isVisible())
            editor=QWidget();bubble.show_page('settings',editor);bubble.size_transition.complete()
            self.assertTrue(icon.isVisible());self.assertTrue(icon.timer.isActive())
            bubble.show_status(False);bubble.size_transition.complete();app.processEvents()
            self.assertIs(bubble.status_indicator,icon);self.assertEqual(icon.busy_since,start)
            self.assertEqual(len(bubble.findChildren(StatusIndicator)),1)
            app.sendPostedEvents(None,QEvent.Type.DeferredDelete);app.processEvents()
            title=bubble.findChild(__import__('PySide6.QtWidgets',fromlist=['QToolButton']).QToolButton,'open_codex')
            gap=title.mapTo(bubble,title.rect().topLeft()).x()-icon.mapTo(bubble,icon.rect().topRight()).x()-1
            self.assertEqual(gap,4)
        finally:bubble.close();bubble.deleteLater()

if __name__=='__main__':unittest.main()
