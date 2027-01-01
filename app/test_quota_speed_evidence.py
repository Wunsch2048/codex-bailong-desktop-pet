import io
import json
import sqlite3
import unittest
from datetime import datetime,timezone
from unittest.mock import Mock

from quota_speed_evidence import distinct_sampling_matches,rollout_tokens,sampling_record
from quota_workload import migrate,profile,store

THREAD='11111111-1111-1111-1111-111111111111'
TURN='22222222-2222-2222-2222-222222222222'
OTHER='33333333-3333-3333-3333-333333333333'


def row(stamp,kind,payload):
    return (json.dumps(dict(timestamp=datetime.fromtimestamp(stamp,timezone.utc).isoformat(),
                            type=kind,payload=payload))+'\n').encode()


class SpeedEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.db.execute('CREATE TABLE usage(fingerprint TEXT, stamp REAL, session TEXT, model TEXT, '
                        'tokens INTEGER,input_tokens INTEGER,output_tokens INTEGER,known INTEGER)')
        migrate(self.db)

    def tearDown(self):self.db.close()

    def test_only_explicit_tier_from_the_correct_thread_and_turn(self):
        prefix=f'run{{thread_id={THREAD}}}:inference{{turn_id={TURN}}}: model="sol" auth_mode=Some(Chatgpt) tags_json='
        self.assertEqual(sampling_record(THREAD,prefix+'{"service_tier":"default"}'),(TURN,'sol','standard'))
        self.assertEqual(sampling_record(THREAD,prefix+'{"service_tier":null}'),(TURN,'sol',''))
        self.assertEqual(sampling_record(THREAD,prefix+'{}'),(TURN,'sol',''))
        self.assertEqual(sampling_record(THREAD,prefix.replace('Chatgpt','ApiKey')+'{"service_tier":"fast"}'),(TURN,'sol',''))
        self.assertIsNone(sampling_record(OTHER,prefix+'{"service_tier":"fast"}'))

    def test_rollout_requires_both_exact_boundaries_and_preceding_sample(self):
        stamp=1800000000
        header=row(stamp,'session_meta',dict(id=THREAD))
        start=row(stamp+1,'event_msg',dict(type='task_started',turn_id=TURN))
        earlier=row(stamp+2,'event_msg',dict(type='token_count',info=dict(total_token_usage=dict(total_tokens=10))))
        token=row(stamp+4,'event_msg',dict(type='token_count',info=dict(total_token_usage=dict(total_tokens=20))))
        finish=row(stamp+5,'event_msg',dict(type='task_complete',turn_id=TURN))
        raw=header+start+earlier+token+finish
        file=Mock();file.open.side_effect=lambda *_:io.BytesIO(raw)
        result=rollout_tokens(file,THREAD,TURN,len(header),len(raw),stamp+3)
        self.assertEqual(len(result),1);self.assertEqual(result[0][1],stamp+4)
        self.assertIsNone(rollout_tokens(file,THREAD,OTHER,len(header),len(raw),stamp+3))
        self.assertIsNone(rollout_tokens(file,THREAD,TURN,len(header),len(raw)-len(finish),stamp+3))

    def test_ambiguous_sampling_interval_is_not_backfilled(self):
        self.db.executemany('INSERT INTO usage VALUES (?,?,?,?,?,?,?,?)',
            [(k,t,s,'sol',10,8,2,1) for k,t,s in [('a',21,THREAD),('b',22,THREAD),('c',31,THREAD),('d',32,OTHER)]])
        self.assertEqual(distinct_sampling_matches(self.db,THREAD,[(20,'sol','fast'),(30,'sol','fast')],
            dict(a=21,b=22,c=31,d=32,unindexed=33)),['c'])

    def test_replay_cannot_use_later_evidence_and_direct_speed_takes_precedence(self):
        self.db.execute('INSERT INTO usage VALUES (?,?,?,?,?,?,?,?)',('a',20,THREAD,'sol',100,80,20,1))
        store(self.db,'a','sol',100,10,dict(effort='medium'))
        self.db.execute('INSERT INTO quota_speed_evidence VALUES (?,?,?)',('a','standard',35))
        self.assertFalse(profile(self.db,0,30,34)['complete'])
        self.assertEqual(profile(self.db,0,30,35)['settings'],{'["sol","standard","medium"]':100})
        store(self.db,'a','sol',100,10,dict(effort='medium',speed='fast'))
        self.assertEqual(profile(self.db,0,30,35)['settings'],{'["sol","fast","medium"]':100})


    def _live(self,large=False):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from quota_speed_evidence import backfill
        from token_analytics import usage_fingerprint
        tmp=TemporaryDirectory();self.addCleanup(tmp.cleanup)
        home=Path(tmp.name)
        path=home/'test.jsonl'
        stamp=1800000000
        header=row(stamp,'session_meta',dict(id=THREAD))
        begin=row(stamp+1,'event_msg',dict(type='task_started',turn_id=TURN))
        context=row(stamp+1,'turn_context',dict(model='sol',effort='persistent',turn_id=TURN))
        middle=(b'{"timestamp":"example","ordinal":123,"type":"compacted","payload":{"data":"'+b'a'*16000+b'"}}\n') if large else b''
        tokens=[];keys=[]
        for i in [3,5]:
            usage=dict(total_tokens=i*100)
            token=row(stamp+i,'event_msg',dict(type='token_count',info=dict(total_token_usage=usage)))
            key=usage_fingerprint(json.loads(token),usage['total_tokens'],usage)
            self.db.execute('INSERT INTO usage VALUES (?,?,?,?,?,?,?,?)',(key,stamp+i,THREAD,'sol',100,80,20,1))
            store(self.db,key,'sol',100,40,{})
            tokens.append(token);keys.append(key)
        raw=header+begin+context+tokens[0]+middle+tokens[1]
        path.write_bytes(raw)
        self.db.execute("CREATE TABLE files(session TEXT,path TEXT,offset INTEGER,turn TEXT)")
        self.db.execute("INSERT INTO files VALUES (?,?,?,?)",(THREAD,str(path),len(raw),TURN))
        logs=sqlite3.connect(home/'logs_2.sqlite');self.addCleanup(logs.close)
        hist=sqlite3.connect(home/'thread_history_1.sqlite');self.addCleanup(hist.close)
        logs.execute('CREATE TABLE logs (id INTEGER PRIMARY KEY,target,module_path,thread_id,ts,ts_nanos,feedback_log_body)')
        hist.execute('CREATE TABLE thread_turns (thread_id,turn_id,started_at,completed_at,status,rollout_byte_offset,rollout_end_byte_offset)')
        hist.execute("INSERT INTO thread_turns VALUES (?,?,?,NULL,'inProgress',?,NULL)",(THREAD,TURN,stamp+1,len(header)));hist.commit()
        prefix=f'run{{thread_id={THREAD}}}:inference{{turn_id={TURN}}}: model="sol" auth_mode=Some(Chatgpt) tags_json='
        def submit(t,tier='standard'):
            logs.execute("INSERT INTO logs VALUES(NULL,'feedback_tags','codex_core::session::turn',?,?,0,?)",
                         (THREAD,stamp+t,prefix+json.dumps(dict(service_tier=tier))))
            logs.commit()
        submit(2);submit(4)
        cache={}
        run=lambda:backfill(self.db,home,stamp+12,verified=cache)
        return run,keys,stamp,path,hist,submit

    def test_long_turn_uses_only_closed_intervals_and_resumes_past_compaction(self):
        from unittest.mock import patch
        run,keys,stamp,path,hist,submit=self._live(large=True)
        with patch('quota_speed_evidence._RANGE_LIMIT',2048),patch('quota_speed_evidence._PASS_LIMIT',8192):
            self.assertEqual(run()['newEvidence'],0)
            for _ in range(3):run()
        self.assertEqual(self.db.execute("SELECT fingerprint,tier,known_at FROM quota_speed_evidence").fetchall(),
                         [(keys[0],'standard',stamp+4)])
        self.assertFalse(profile(self.db,stamp,stamp+3,stamp+3)['complete'])
        self.assertTrue(profile(self.db,stamp,stamp+3,stamp+4)['complete'])
        self.assertFalse(profile(self.db,stamp,stamp+6,stamp+6)['complete'])
        self.assertEqual(run()['rolloutBytes'],0)
        submit(6)
        self.assertEqual(run()['newEvidence'],1)
        self.assertTrue(profile(self.db,stamp,stamp+6,stamp+6)['complete'])
        self.assertEqual(run()['newEvidence'],0)
        self.assertEqual(self.db.execute("SELECT SUM(tokens) FROM usage").fetchone()[0],200)

    def test_wrong_live_turn_and_late_conflict_never_supply_speed(self):
        run,keys,stamp,path,hist,submit=self._live()
        self.db.execute('UPDATE files SET turn=?',(OTHER,))
        self.assertEqual(run()['newEvidence'],0)
        self.db.execute('UPDATE files SET turn=?',(TURN,))
        self.assertEqual(run()['newEvidence'],1)
        submit(6,'priority')
        run()
        self.assertFalse(profile(self.db,stamp,stamp+3,stamp+7)['complete'])
        self.assertFalse(self.db.execute("SELECT 1 FROM quota_speed_evidence WHERE tier<>''").fetchone())

    def test_closed_turn_speed_accepts_completion_alias_and_rejects_status_conflicts(self):
        run,keys,stamp,path,hist,submit=self._live()
        original=path.read_bytes()
        for kind,status in [('task_complete','failed'),('turn_completed','aborted'),
                            ('task_cancelled','completed'),('task_completed','completed')]:
            with self.subTest(kind=kind,status=status):
                tail=row(stamp+6,'event_msg',dict(type=kind,turn_id=TURN,status=status))
                path.write_bytes(original+tail)
                end=path.stat().st_size
                hist.execute("UPDATE thread_turns SET status='completed',completed_at=?,rollout_end_byte_offset=?",
                             (stamp+6,end));hist.commit()
                self.db.execute('UPDATE files SET offset=?',(end,))
                self.assertEqual(run()['newEvidence'],2 if kind=='task_completed' else 0)
                self.assertEqual(self.db.execute("SELECT SUM(tokens) FROM usage").fetchone()[0],200)
        self.assertEqual(run()['newEvidence'],0)

    def test_last_sample_waits_for_verified_turn_end(self):
        run,keys,stamp,path,hist,submit=self._live()
        self.assertEqual(run()['newEvidence'],1)
        hist.execute("UPDATE thread_turns SET status='completed',completed_at=?,rollout_end_byte_offset=?",
                     (stamp+6,path.stat().st_size));hist.commit()
        self.assertEqual(run()['newEvidence'],0)
        with path.open('ab') as stream:stream.write(row(stamp+6,'event_msg',dict(type='task_complete',turn_id=TURN)))
        hist.execute("UPDATE thread_turns SET rollout_end_byte_offset=?",(path.stat().st_size,));hist.commit()
        self.db.execute("UPDATE files SET offset=?",(path.stat().st_size,))
        self.assertEqual(run()['newEvidence'],1)
        self.assertEqual(self.db.execute("SELECT known_at FROM quota_speed_evidence WHERE fingerprint=?",(keys[1],)).fetchone()[0],stamp+7)


if __name__=='__main__':unittest.main()
