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


if __name__=='__main__':unittest.main()
