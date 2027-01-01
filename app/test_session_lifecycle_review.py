"""Regression coverage for conversation lifetimes, local launch and quota selection."""
import io
import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM']='offscreen'
from PySide6.QtWidgets import QApplication
from activity_targets import ActivityTargets
from compaction_hook import poll
from desktop_services import open_codex
from enhanced_core import ActivityReducer, RolloutTail, Session, windows_from_limits
from live_rate import LiveOutputRate
from quota import quota_windows
from status_indicator import StatusIndicator


def sid(i):
    return f'11111111-1111-4111-8111-{i:012d}'


def event(kind,turn='current',**values):
    return dict(type='event_msg',payload=dict(type=kind,turn_id=turn,**values))


class SessionLifecycleTests(unittest.TestCase):
    def test_untracked_rollout_changes_are_live_without_replaying_existing_turns(self):
        home=Path('synthetic')
        paths=[home/'sessions'/('rollout-'+sid(i)+'.jsonl') for i in range(17)]
        def lines(*items):return b''.join(json.dumps(x).encode()+b'\n' for x in items)
        records={p:lines(dict(type='session_meta',payload=dict(id=sid(i),source='vscode')),
                         event('task_started','old'),event('task_complete','old')) for i,p in enumerate(paths)}
        def stat(path):
            return SimpleNamespace(st_mtime=paths.index(path),st_size=len(records[path]),st_ctime=0)
        with patch('codex_connection.data_home',return_value=home),patch('session_read_state.attached_conversations',return_value={}),\
             patch.object(Path,'stat',stat),patch.object(Path,'open',lambda p,*a,**kw:io.BytesIO(records[p])):
            tail=RolloutTail(home);tail.catalog.discover=lambda:set(records)
            events=tail.poll()
            self.assertNotIn(paths[0],tail.files)
            with patch.object(Path,'open',side_effect=AssertionError('opened unchanged file')):tail.poll()
            for p in paths[:2]:records[p]+=lines(event('task_started'),event('task_complete'))
            for _ in range(3):
                tail.catalog.revision+=1
                events.extend(tail.poll())
            self.assertCountEqual([(e['session'],e['turn']) for e in events if e['kind']=='complete'],
                                  [(p.stem,'current') for p in paths[:2]])

    @patch('live_rate.time.time',return_value=1000)
    def test_turn_end_aliases_and_late_events_share_one_lifecycle(self,_):
        def usage(n):return event('token_count',info=dict(total_token_usage=dict(output_tokens=n)))
        for kind,status,expected in [('turn_failed',None,'interrupted'),('task_failed',None,'interrupted'),
                                      ('task_complete','failed','interrupted'),('task_canceled',None,'interrupted'),
                                      ('turn_cancelled',None,'interrupted'),('task_completed','interrupted','interrupted'),
                                      ('turn_completed',None,'complete'),('task_complete',None,'complete')]:
            with self.subTest(kind=kind,status=status):
                r=ActivityReducer();rate=LiveOutputRate()
                rate.ingest('a',usage(100)['payload'],920,historical=True,now=0)
                for obj,now in [(event('task_started'),2),(usage(1660),80),(event('task_complete','old'),80)]:
                    rate.ingest('a',obj['payload'],920+now,now=now)
                    r.apply('a',obj)
                self.assertEqual(rate.snapshot(80)['rate'],20)
                self.assertFalse(r.sessions['a'].done)
                obj=event(kind,status=status)
                rate.ingest('a',obj['payload'],1000,now=80)
                r.apply('a',obj)
                self.assertTrue(r.sessions['a'].done)
                self.assertEqual(r.sessions['a'].state,expected)
                self.assertEqual(rate.snapshot(80)['recent'],expected=='complete')
                self.assertEqual(rate.snapshot(140)['details'],[])
                rate.ingest('a',usage(1700)['payload'],1001,now=81)
                self.assertEqual(rate.snapshot(682)['details'],[])

    @patch('live_rate.time.time',return_value=1000)
    def test_matching_ipc_terminal_retires_live_rate_without_log(self,_):
        rate=LiveOutputRate()
        rate.ingest('a',dict(type='task_started',turn_id='current'),998,now=1)
        for value in (0,1):
            rate.ingest('a',dict(type='token_count',info=dict(total_token_usage=dict(output_tokens=value*20))),999+value,now=2+value)
        rate.finish('a','old','failed')
        self.assertEqual(rate.snapshot(3)['rate'],20)
        rate.finish('a','current','failed')
        self.assertEqual(rate.snapshot(3)['details'],[])

    def test_manual_ipc_compaction_preserves_unread_until_a_real_next_turn(self):
        app=QApplication.instance() or QApplication([])
        r=ActivityReducer();indicator=StatusIndicator()
        for kind in ('task_started','task_complete'):
            for item in r.apply(sid(1),event(kind)):
                if item['kind']=='complete':indicator.notify_complete(item)
                else:indicator.observe(item)
        for value in (True,False):
            change,=r.set_compacting(sid(1),value,'manual')
            indicator.observe(change)
            self.assertEqual(indicator.unread,[(sid(1),'current')])
            self.assertEqual(change['turn'],'current')
            self.assertEqual(change['compacting'],value)
        indicator.observe(r.apply(sid(1),event('task_started','next'))[0])
        self.assertEqual(indicator.unread,[])
        indicator.deleteLater();app.processEvents()

    def test_rotation_is_not_an_end_or_ipc_takeover(self):
        reducer=ActivityReducer()
        reducer.sessions={sid(i):Session(turn=sid(i+20),done=False,state='working') for i in range(5)}
        clock=[1];targets=ActivityTargets(lambda:clock[0]);target=sid(3)
        stamps={'start':1000}
        def read(path,*args,**kwargs):
            part=path.name.split('.')[1]
            if not path.name.startswith(target) or part not in stamps:raise FileNotFoundError
            return io.BytesIO(json.dumps(dict(turn=sid(23),stamp=stamps[part])).encode())
        def sample(t,ready):
            clock[0]=t;targets.sync(reducer.sessions)
            ids=targets.ipc_targets()
            events,_=poll(Path('synthetic'),{s:s for s in ids},reducer,
                          dict(code='ipc_ready' if ready else 'ipc_disconnected'),1000+t,ready_sessions=ready)
            return [event['compacting'] for event in events]
        with patch.object(Path,'is_dir',return_value=True),patch('compaction_hook.plain',side_effect=lambda p:p),\
             patch('compaction_hook.reparse',return_value=False),patch.object(Path,'open',read):
            self.assertEqual(sample(1,{}),[True])
            self.assertEqual(sample(9,{sid(1):1009}),[])
            self.assertNotIn(target,targets.lease)
            self.assertEqual(sample(17,{}),[])
            stamps['end']=1024
            self.assertEqual(sample(25,{}),[False])
            stamps['start']=1032
            self.assertEqual(sample(33,{}),[True])
            self.assertEqual(sample(34,{target:1034}),[False])
            self.assertEqual(sample(49,{}),[])


class SourceSelectionTests(unittest.TestCase):
    def test_foreign_quota_does_not_replace_or_alert(self):
        r=ActivityReducer()
        def sample(scope,used):
            return r.apply('a',event('token_count',rate_limits=dict(limit_id=scope,
                           secondary=dict(used_percent=used,window_minutes=10080))))
        self.assertEqual(sample('codex',25)[0]['windows'][0]['remaining'],75)
        self.assertEqual(sample('other',95),[])
        self.assertEqual(r.last_quota['windows'][0]['remaining'],75)

    def test_api_and_log_agree_on_bucket_and_invalid_percentages(self):
        valid=dict(primary=dict(usedPercent=25,windowDurationMins=300))
        for value in (valid,dict(rateLimits=valid),dict(rateLimitsByLimitId=dict(codex=valid))):
            self.assertEqual(windows_from_limits(value),quota_windows(value))
            self.assertEqual(quota_windows(value)[0]['remaining'],75)
        for data in (dict(rateLimitsByLimitId=dict(other=valid),rateLimits=valid),
                     dict(rateLimits=dict(valid,limitId='other')),dict(valid,limit_id='other')):
            self.assertEqual(windows_from_limits(data),[])
            with self.assertRaises(RuntimeError):quota_windows(data)
        for x in (104,-30,True,'5',float('nan'),float('inf')):
            with self.subTest(value=x):
                bad=dict(usedPercent=x,windowDurationMins=10080)
                data=dict(valid,secondary=bad)
                self.assertEqual(windows_from_limits(data),[])  # ambiguous log clocks
                with self.assertRaises(RuntimeError):quota_windows(dict(secondary=bad))
                direct=quota_windows(data)
                self.assertTrue(direct.partial)
                self.assertEqual(direct,quota_windows(valid))
                self.assertEqual([w['remaining'] for w in direct],[75])

    def test_missing_store_entry_accepts_only_standalone_gui_with_electron_resources(self):
        base=Path.cwd()
        gui=base/'Codex'/'Codex.exe';cli=gui.parent/'resources'/'codex.exe'
        lone=base/'other'/'Codex.exe'
        paths={gui,cli,lone,gui.parent/'resources'/'app.asar'}
        with patch('codex_connection.is_wsl_source',return_value=False),patch('desktop_services.codex_app_id',side_effect=OSError),\
             patch('desktop_services.os.startfile',create=True) as launch,patch.object(Path,'is_file',lambda p:p in paths),\
             patch('desktop_services._standalone_candidates',return_value=[cli,lone,gui]):
            open_codex()
            launch.assert_called_once_with(str(gui))
            paths.remove(gui.parent/'resources'/'app.asar')
            with self.assertRaises(OSError):open_codex()
            self.assertEqual(launch.call_count,1)

    def test_broken_store_registration_uses_verified_gui_only_on_generic_launch(self):
        binary=Path.cwd()/'Codex'/'Codex.exe'
        with patch('codex_connection.is_wsl_source',return_value=False),patch('desktop_services.codex_app_id',return_value='OpenAI.Codex_abc!App'),\
             patch('desktop_services.os.startfile',side_effect=[OSError(),None],create=True) as launch,\
             patch('desktop_services.standalone_codex',return_value=binary):
            open_codex()
        self.assertEqual([item.args[0] for item in launch.call_args_list],['shell:AppsFolder\\OpenAI.Codex_abc!App',str(binary)])


if __name__=='__main__':unittest.main()
