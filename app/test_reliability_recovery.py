"""Cross-feature regression cases using synthetic metadata, no real Codex account."""
import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch

import cli_launch_health as health
import quota
from connection_health import quota_health
from enhanced_core import windows_from_limits
from enhanced import EnhancedPet
from session_read_state import read_unread_sessions,ReadAcknowledgements


class RecoveryTests(unittest.TestCase):
    def test_long_gap_resumes_on_first_reliable_pair_and_completion_matches_status(self):
        from token_rate import MetadataCollector
        from live_rate import LiveOutputRate
        def count(n):
            return dict(type='token_count',info={'total_token_usage':dict(input_tokens=n*4,output_tokens=n,reasoning_output_tokens=0)})
        rate=LiveOutputRate()
        results=[]
        for i,t in enumerate([0,1,302,303,304]):
            with patch('live_rate.time.time',return_value=1000+t):
                if not i:rate.ingest('s',dict(type='turn_started',turn_id='t'),1000,now=0)
                rate.ingest('s',count(i*20),1000+t,now=t)
                results.append(rate.snapshot(t)['rate'])
        self.assertEqual(results,[None,20,None,20,20])
        for kind in ('task_complete','task_completed','turn_completed'):
            for status in ('completed','failed','aborted','canceled'):
                store=Mock()
                collector=MetadataCollector(store)
                for t,event in enumerate([count(100),dict(type='turn_started',turn_id='t'),count(125),
                                          dict(type=kind,status=status,turn_id='t',duration_ms=1000)],100):
                    result=collector.ingest('log','s',event,t)
                self.assertEqual(bool(result['recorded']),status=='completed')
                self.assertIsNone(collector.streams['log','s']['turn'])

    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home=Path(folder.name)
        self.exe=self.home/'example'
        self.state=self.home/'state.json'

    def test_partial_live_response_never_lends_log_an_incomplete_clock(self):
        from codex_connection import connection_summary
        week=dict(usedPercent=26,windowDurationMins=10080,resetsAt=2000000000)
        for bad in ('?',{'usedPercent':'?'},{'usedPercent':False},{'usedPercent':-1},
                    {'usedPercent':9,'resetsAt':-1},{'windowDurationMins':0}):
            for fields in (dict(primary=bad,secondary=week),dict(primary=week,secondary=bad)):
                with self.subTest(fields=fields):
                    windows=quota.quota_windows(dict(rateLimits=fields,_quota_key='a'*64))
                    self.assertEqual([w['remaining'] for w in windows],[74])
                    self.assertEqual(quota_health(windows)['code'],'quota_partial')
                    self.assertIn('部分窗口',connection_summary(dict(quota_read=True,quota_windows=windows)))
                    self.assertEqual(windows_from_limits(fields),[])
        with self.assertRaises(quota.QuotaFailure):
            quota.quota_windows(dict(rateLimitsByLimitId={'other':dict(primary=week)}))
        self.assertNotIn('查询成功',connection_summary(dict(quota_read=True,quota_windows=[])))
        self.assertIn('查询成功',connection_summary(dict(quota_read=True,quota_windows=[{'remaining':0}])))

    def test_empty_live_reply_keeps_only_verified_owner_and_never_makes_a_new_sample(self):
        for key in ('a'*64,'b'*64,''):
            pet=NS(closing=False,bubble=Mock(),quota_runs=Mock(),refresh_flow=Mock(),quota_windows=[{}],
                   quota_account='a'*64,_clear_quota_login=Mock(),render_quota=Mock(),update_quota=Mock())
            with self.assertRaises(quota.QuotaFailure) as bad:
                quota.quota_windows(dict(_quota_key=key,rateLimits={'primary':None}))
            EnhancedPet.quota_failed(pet,bad.exception)
            self.assertEqual(pet._clear_quota_login.called,key!=pet.quota_account)
            self.assertEqual(pet.render_quota.called,key==pet.quota_account)
            pet.update_quota.assert_not_called()
            self.assertFalse(pet.refresh_flow.result.call_args.args[-1])

    def test_transient_backoff_survives_reload_and_never_rearms_native_crash(self):
        t=10000
        with patch.object(health.time,'time') as clock:
            for delay in (120,240,480,900,900):
                clock.return_value=t
                health.record(self.exe,'cli_startup_timeout',path=self.state)
                clock.return_value=t+delay-1
                self.assertTrue(health.blocked(self.exe,self.state))
                t+=delay
                clock.return_value=t
                self.assertFalse(health.blocked(self.exe,self.state))
            health.record(self.exe,'cli_native_exit',path=self.state)
            clock.return_value=t+86400*7
            self.assertTrue(health.blocked(self.exe,self.state))

    def test_diagnostic_timeout_does_not_suspend_regular_query(self):
        slow=quota.QuotaFailure('fixture','cli_startup_timeout',executable=self.exe)
        with patch('quota._read_quota_once',side_effect=[slow,{}]) as read:
            with self.assertRaises(quota.QuotaFailure):
                quota.read_quota(10,attempts=1,manual=True,diagnostic=True,health_path=self.state,log_path=False)
            self.assertFalse(health.load(self.state))
            self.assertEqual(quota.read_quota(health_path=self.state,log_path=False),{})
            self.assertEqual(read.call_count,2)

    def test_partial_refresh_only_describes_sources_that_failed(self):
        from compact_bubble import CompactBubble
        for fail in (['quota'],['token'],['reset'],['quota','token'],['reset','token'],['quota','reset','token'],[]):
            view=NS(refresh_button=Mock(),shortcut_button=None,reset_error_details=None,finish_refresh=Mock())
            pet=NS(bubble=view,refresh_flow=NS(batches={}),refresh_timeout=Mock(),
                   _requested_refresh_sources={'quota','token','reset'})
            EnhancedPet._refresh_finished(pet,'bubble',not fail,fail)
            result='partial' if 0<len(fail)<3 else not fail
            view.finish_refresh.assert_called_once_with(result)
            CompactBubble.finish_refresh(view,result)
            if result=='partial':
                tip=view.refresh_button.setToolTip.call_args.args[0]
                for key,label in (('quota','额度'),('token','Token'),('reset','重置公告')):
                    self.assertEqual(label in tip,key in fail)

    def test_display_rechecks_unreadable_process_but_not_known_other_app(self):
        from surface_policy import SurfacePolicy
        from status_focus import ForegroundTitle
        import psutil
        from desktop_services import codex_desktop_process
        with patch('psutil.Process',side_effect=psutil.AccessDenied()):
            self.assertIsNone(codex_desktop_process(314))
        v=NS(api=Mock(),pet=Mock(),foreground_key=None,foreground_codex=False)
        v.api.foreground.return_value=4;v.api.window_pid.return_value=9876543
        with patch('desktop_services.codex_desktop_process',side_effect=[None,True,False]) as match,patch('time.monotonic') as clock:
            for t in (0,.3,1.9,2.1,8):
                clock.return_value=t
                SurfacePolicy.poll_focus(v)
            self.assertEqual(match.call_count,2)
            v.pet.set_focus_hidden.assert_called_with(False)
            v.api.foreground.return_value=5
            SurfacePolicy.poll_focus(v);clock.return_value=20;SurfacePolicy.poll_focus(v)
            v.pet.set_focus_hidden.assert_called_with(True)
            self.assertEqual(match.call_count,3)
        title=NS(api=Mock(),last=None)
        title.api.GetForegroundWindow.return_value=4
        def pid(hwnd,p):
            p._obj.value=314
            return 1
        title.api.GetWindowThreadProcessId.side_effect=pid
        with patch('desktop_services.codex_desktop_process',side_effect=[None,True]) as match,patch('time.monotonic') as clock:
            clock.return_value=1
            self.assertIsNone(ForegroundTitle.foreground(title))
            self.assertIsNone(ForegroundTitle.foreground(title))
            clock.return_value=4
            self.assertEqual(ForegroundTitle.foreground(title),(4,314))

    def test_read_group_uses_renderer_identity_and_resets_stability_on_switch(self):
        def key(*args):
            return hashlib.sha256(json.dumps(args,separators=(',',':')).encode()).hexdigest()
        with closing(sqlite3.connect(self.home/'state_5.sqlite',isolation_level=None)) as db:
            db.execute('CREATE TABLE threads(creator_account_id,creator_user_id)')
            db.executemany('INSERT INTO threads VALUES(?,?)',[('a','1'),('b','2')])
            db.execute('CREATE TABLE thread_read_receipts(thread_id,last_published_turn)')
            db.execute("INSERT INTO thread_read_receipts VALUES('s','t')")
        groups={key('chatgpt','a','1'):{'local:host':[]},key('chatgpt','b','2'):{'local:host':['s']},'invalid':None}
        def select(owner):
            root={'electron-renderer-content-owner':owner,'electron-thread-read-state-v1':dict(version=1,unreadByIdentity=groups)}
            (self.home/'.codex-global-state.json').write_text(json.dumps(root),encoding='utf8')
        pending=[('s','t'),('s','unknown')]
        watch=ReadAcknowledgements()
        select(key('1','a'))
        self.assertEqual(read_unread_sessions(self.home),set())
        self.assertEqual(watch.poll(self.home,pending,0),[])
        select(key('2','b'))
        self.assertEqual(read_unread_sessions(self.home),{'s'})
        groups[key('chatgpt','b','2')]={'local:host':[]}
        select(key('2','b'))
        self.assertEqual(watch.poll(self.home,pending,5),[])
        self.assertEqual(watch.poll(self.home,pending,9),pending[:1])
        for owner in ('signed-out','0'*64):
            select(owner)
            self.assertIsNone(read_unread_sessions(self.home))
            self.assertFalse(watch.poll(self.home,pending,20))
