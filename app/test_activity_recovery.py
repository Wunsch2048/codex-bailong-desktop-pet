"""Reopening history is not proof of an active Codex turn (#38)."""
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch

from activity_targets import ActivityTargets
from enhanced_core import ActivityReducer, RolloutTail
from session_read_state import active_conversations,local_boot_time

BOOT=1_800_000_000
PAST=BOOT-90*86400
NOW=BOOT+1000

def event(kind,stamp,turn='old',**fields):
    return dict(type='event_msg',timestamp=datetime.fromtimestamp(stamp,timezone.utc).isoformat(),
                payload=dict(type=kind,turn_id=turn,**fields))

class RecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        with closing(sqlite3.connect(self.home/'thread_history_1.sqlite')) as db,db:
            db.execute('CREATE TABLE thread_turns(thread_id,turn_id,status,rollout_ordinal,started_at)')
            db.executemany("INSERT INTO thread_turns VALUES(?,?,'inProgress',2,?)",[
                ('old','old',PAST),('old-ms','old',PAST*1000),('current','slow',BOOT),
                ('archived','other',NOW),('unknown','no-time',None)])
        with closing(sqlite3.connect(self.home/'state_5.sqlite')) as db,db:
            db.execute('CREATE TABLE threads(id,name,title,archived,agent_path,has_user_event)')
            db.executemany("INSERT INTO threads VALUES(?,'Test','',?,NULL,1)",
                           [(s,int(s=='archived')) for s in ('old','old-ms','current','archived','unknown')])

    def test_discard_stale_seeds_without_hiding_current_or_unknown_times(self):
        deferred={}
        rows=active_conversations(self.home,boot=BOOT,deferred=deferred)
        self.assertEqual({e['session'] for e in rows},{'current','unknown'})
        self.assertEqual({e['active'] for e in rows},{2})
        self.assertEqual(set(deferred),{'old','old-ms'})
        self.assertEqual(len(active_conversations(self.home,boot=0)),4)
        self.assertEqual(local_boot_time(r'\\wsl$\Ubuntu\home\test'),0)

    def test_settings_only_replay_and_relaunch_do_not_pin_old_tasks_or_emit_reminders(self):
        paths=[]
        for i,sub in enumerate(('sessions','archived_sessions')):
            folder=self.home/sub
            folder.mkdir()
            path=folder/f'rollout-{i}.jsonl'
            rows=[dict(type='session_meta',payload=dict(id=path.stem)),event('task_started',PAST),
                  event('token_count',PAST,rate_limits=dict(secondary=dict(used_percent=41,window_minutes=10080))),
                  event('thread_settings_applied',NOW)]
            path.write_text(''.join(json.dumps(row)+'\n' for row in rows))
            paths.append(path)
        for _ in range(2):
            with patch('enhanced_core.local_boot_time',return_value=BOOT):
                tail=RolloutTail(self.home)
            events=tail.poll()
            self.assertTrue(tail.reducer.last_quota)
            for path in paths:
                self.assertTrue(tail.reducer.sessions[path.stem].provenance_known)
                with path.open('a') as out:out.write(json.dumps(event('thread_settings_applied',NOW))+'\n')
            events+=tail.poll()
            self.assertFalse(any(e.get('active') or e['kind']=='complete' for e in events))
            targets=ActivityTargets()
            targets.sync(tail.reducer.sessions)
            self.assertFalse(targets.pinned())
        with paths[0].open('a') as out:
            out.write(json.dumps(event('task_started',NOW,'real'))+'\n')
            out.write(json.dumps(event('task_complete',NOW+1,'real'))+'\n')
        self.assertEqual([e['turn'] for e in tail.poll() if e['kind']=='complete'],['real'])

    def test_recent_archive_in_either_location_does_not_seed_activity(self):
        sid='11111111-1111-4111-8111-111111111111'
        with closing(sqlite3.connect(self.home/'state_5.sqlite')) as db,db:
            db.execute("INSERT INTO threads VALUES(?,'Test','',1,NULL,1)",(sid,))
        for folder,name in [('sessions',sid),('archived_sessions','moved')]:
            path=self.home/folder/f'rollout-{name}.jsonl'
            path.parent.mkdir()
            path.write_text(json.dumps(event('task_started',NOW))+'\n')
        with patch('enhanced_core.local_boot_time',return_value=BOOT):
            tail=RolloutTail(self.home)
        tail.poll()
        self.assertEqual(len(tail.reducer.sessions),2)
        self.assertTrue(all(s.done for s in tail.reducer.sessions.values()))

    def test_matching_runtime_is_required_for_preboot_recovery_and_terminal_is_final(self):
        r=ActivityReducer(BOOT)
        r.apply('remote',event('task_started',PAST),historical=True)
        self.assertFalse(r.runtime_events('remote',False,'old'))
        self.assertFalse(r.runtime_events('remote',True,'wrong'))
        self.assertFalse(r.restore_active('remote',dict(title='Old',turn='old')))
        self.assertEqual(r.runtime_events('remote',True,'old')[0]['active'],1)
        self.assertEqual(r.terminate('remote','completed','old')[0]['kind'],'complete')
        self.assertFalse(r.runtime_events('remote',True,'old'))
        r.defer_turn('another','old')
        self.assertFalse(r.terminate('another','interrupted','old'))
        r.defer_turn('another','old')
        self.assertFalse(r.runtime_events('another',True,'old'))

    def test_fresh_tool_event_can_confirm_remote_work_but_old_events_cannot_replace_it(self):
        r=ActivityReducer(BOOT)
        r.apply('remote',event('task_started',PAST),historical=True)
        r.apply('remote',event('item_completed',NOW,item={'type':'CommandExecution'}),historical=True)
        self.assertFalse(r.sessions['remote'].done)
        r.apply('remote',event('task_started',PAST,'other'),historical=True)
        self.assertEqual(r.sessions['remote'].turn,'old')
        self.assertEqual([e['kind'] for e in r.terminate('remote','completed','old')],['status'])

    def test_invalid_followups_cannot_reactivate_an_unconfirmed_turn(self):
        r=ActivityReducer(BOOT)
        r.apply('old',event('task_started',PAST),historical=True)
        for row in (event('item_completed',NOW,item=None),event('item_started',NOW,item={}),
                    dict(type='response_item',payload={'type':'reasoning'}),
                    dict(type='response_item',timestamp='invalid',payload={'type':'function_call'})):
            self.assertFalse(r.apply('old',row,historical=True))
            self.assertTrue(r.sessions['old'].done)
        self.assertEqual(r.sessions['old'].unconfirmed_turn,'old')
