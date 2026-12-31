"""Event-driven glyph transitions, rapid reversals and frozen native handoffs."""
import os
os.environ['QT_QPA_PLATFORM']='offscreen'
import math,unittest
from unittest.mock import patch
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication
from status_indicator import StatusIndicator
from status_ribbon import RibbonMotion
from status_ink import _surface

APP=QApplication.instance() or QApplication([])

class MorphTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('settings_controls._system_motion_enabled',return_value=True))
        self.enterContext(patch('settings_controls._motion_mode','quality'))
        self.now=100.
        self.icon=StatusIndicator(clock=lambda:self.now)
        self.icon.show();APP.processEvents()
    def tearDown(self):
        self.icon.close();self.icon.deleteLater();APP.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    def frame(self):return self.icon.motion.sample(self.icon._motion_now())
    def advance(self,seconds):
        self.now+=seconds;self.icon._tick();return self.frame()
    def busy(self):
        self.icon.observe(dict(state='working',active=1))
        self.advance(.8)
    def test_busy_completion_keeps_first_frame_gathers_once_and_breathes(self):
        self.busy();old=self.frame()
        self.icon.notify_complete(dict(session='a',turn='1'))
        self.assertEqual(old,self.frame());self.assertEqual(self.icon.motion.state,'done')
        middle=self.advance(.095);self.assertNotEqual(old,middle)
        self.assertTrue(self.icon.timer.isActive())
        steady=RibbonMotion(100);steady.set_state('done',100,False)
        peak=self.advance(.235)
        self.assertEqual(peak.body.done,1.)
        self.assertGreater(peak.body.radius,steady.sample(self.now).body.radius+.55)
        self.assertEqual(self.advance(.65),steady.sample(self.now))
        self.assertEqual(self.icon.timer.interval(),40)
        self.assertEqual(self.icon.visual(),'attention');self.assertTrue(self.icon.timer.isActive())
        self.assertTrue(self.icon.unread)
    def test_confirm_during_morph_continues_from_current_shape(self):
        self.busy();self.icon.notify_complete(dict(session='a',turn='1'))
        self.advance(.18);old=self.frame();self.icon.acknowledge()
        self.assertEqual(old,self.frame())
        self.assertEqual(self.icon.visual(),'idle')
        self.assertFalse(self.icon.unread)
        self.assertTrue(self.icon.timer.isActive())
        self.assertNotEqual(old,self.advance(.1))
        self.assertEqual(self.advance(.15),RibbonMotion(100).sample(self.now))
        self.assertEqual(self.icon.timer.interval(),40)
    def test_parallel_completion_and_read_do_not_interrupt_another_task(self):
        self.icon.observe(dict(state='working',active=2));self.advance(.8)
        since=self.icon.motion.since;old=self.frame()
        self.icon.notify_complete(dict(session='a',turn='1'))
        self.assertTrue(self.icon.unread)
        self.assertEqual(self.frame(),old)
        self.assertEqual(self.icon.visual(),'busy')
        old=self.advance(.2)
        self.assertTrue(self.icon.acknowledge())
        self.assertEqual(self.frame(),old)
        self.assertEqual(self.icon.motion.since,since)
        self.assertEqual(self.icon.visual(),'busy')
        self.assertEqual(self.icon.glyph_key(),'work')
        self.assertNotEqual(old,self.advance(.5));self.assertTrue(self.icon.timer.isActive())
    def test_wait_count_survives_other_busy_session_and_resumes(self):
        self.busy();old=self.frame()
        self.icon.observe(dict(state='working',active=2,waiting=1))
        self.assertEqual(self.icon.visual(),'waiting');self.assertEqual(old,self.frame())
        self.assertEqual((self.icon.motion.state,self.icon.motion.alert),('work','ask'))
        mark=self.advance(.2)
        self.assertGreater(mark.signals[0],.70)
        self.assertNotEqual(mark,self.advance(.8))
        self.assertTrue(self.icon.timer.isActive())
        old=self.frame();self.icon.observe(dict(state='working',active=2,waiting=0))
        self.assertEqual(old,self.frame());self.assertEqual(self.icon.visual(),'busy')
        self.assertTrue(self.icon.timer.isActive())
    def test_unread_is_preserved_without_masking_wait_pause_or_offline(self):
        self.icon.notify_complete(dict(session='a',turn='1'));self.advance(2.)
        for state,visual,key in (('waiting','waiting','ask'),('interrupted','paused','pause'),
                                 ('offline','warning','offline'),('idle','attention','done')):
            old=self.frame()
            self.icon.observe(dict(state=state,active=0,waiting=int(state=='waiting')))
            self.assertEqual(self.frame(),old)
            self.assertEqual((self.icon.visual(),self.icon.motion.state),(visual,key))
            self.assertEqual(self.icon.unread,[('a','1')])
            self.assertIn('1 条完成提醒',self.icon.accessibleName())
            self.assertNotEqual(self.advance(.3),old)
            self.assertEqual(self.icon.timer.isActive(),key in ('ask','done'))
            if key=='done':self.assertEqual(self.icon.timer.interval(),40)
    def test_interrupted_becomes_static_pause_then_resumes(self):
        self.busy();old=self.frame()
        self.icon.observe(dict(state='interrupted',active=0))
        self.assertEqual(self.icon.visual(),'paused');self.assertEqual(old,self.frame())
        self.advance(.5);parts=self.frame()
        a,b=parts.body.strands
        self.assertGreater(parts.body.error,.7)
        self.assertGreater(math.dist(a.p[-1],b.p[0]),a.w)
        self.assertEqual(a.w,b.w)
        self.assertEqual(parts,self.advance(.9))
        self.assertFalse(self.icon.timer.isActive())
        self.icon.observe(dict(state='working',active=1))
        self.assertEqual(parts,self.frame());self.assertTrue(self.icon.timer.isActive())
    def test_interrupting_one_task_keeps_other_task_running(self):
        self.icon.observe(dict(state='interrupted',active=1))
        self.assertEqual(self.icon.visual(),'busy')
    def test_repeated_semantic_updates_do_not_restart_motion(self):
        self.busy();self.icon.observe(dict(state='working',active=2,waiting=1))
        since=self.icon.motion.since
        for _ in range(12):
            self.advance(.03);self.icon.observe(dict(state='working',active=2,waiting=1))
        self.assertEqual(self.icon.motion.since,since)
        self.assertFalse(self.icon.motion.transitioning(self.icon._motion_now()))
        self.assertTrue(self.icon.timer.isActive())
        self.assertEqual(self.icon.motion.alert,'ask')
    def test_short_hide_show_retains_snapshot_pose(self):
        self.busy()
        self.icon.observe(dict(state='waiting',active=1,waiting=1));self.advance(.12)
        old=self.frame();self.icon.hide();self.now+=.25
        self.assertFalse(self.icon.timer.isActive())
        self.assertEqual(old,self.frame())
        self.icon.show();self.assertEqual(old,self.frame())
        self.assertTrue(self.icon.timer.isActive());self.advance(.2)
        self.assertNotEqual(old,self.frame())
    def test_hidden_new_state_is_settled_and_old_attention_does_not_replay(self):
        self.busy();self.icon.hide()
        self.icon.notify_complete(dict(session='a',turn='1'))
        self.assertFalse(self.icon.timer.isActive())
        self.now+=4;self.icon.show()
        self.assertEqual(self.icon.visual(),'attention')
        self.assertEqual(self.icon.timer.interval(),40);self.assertEqual(self.icon.motion.state,'done')
        self.assertIsNone(self.icon.motion._kick)
        self.assertNotEqual(self.frame(),self.advance(.5))
    def test_rapid_retargeting_is_continuous_and_bounded(self):
        motion=RibbonMotion(0);now=0.
        for state in ('work','other','ask','think','done','idle','pause','reply','offline')*4:
            old=motion.sample(now);motion.set_state(state,now)
            self.assertEqual(old,motion.sample(now))
            for _ in range(5):
                now+=.01
                pose=motion.sample(now);self.assertEqual(len(pose.body.strands),2)
                for part in pose.body.strands:
                    self.assertTrue(1.6<=part.w<=4.)
                    for (x,y),normal in zip(part.p,_surface(part)[1]):
                        self.assertTrue(math.isfinite(x) and math.isfinite(y))
                        self.assertGreater(min(x,y,16-x,16-y)-math.hypot(*normal)*.56,.8)
                    self.assertTrue(all(-1<=v<=1 for v in part.z))
                self.assertTrue(all(0<=v<=1 for v in pose.signals))
    def test_ticks_do_not_emit_semantic_updates_or_change_size(self):
        self.busy();changes=[];self.icon.changed.connect(lambda:changes.append(1))
        geometry=self.icon.geometry()
        for _ in range(60):self.advance(.033);self.icon.grab()
        self.assertEqual(changes,[]);self.assertEqual(self.icon.geometry(),geometry)

if __name__=='__main__':unittest.main()
