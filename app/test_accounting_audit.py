"""Regression cases for switching plans, shared boundaries and source revisions."""
import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from performance_metrics import Metrics
import project_cost
import quota_history as history
import token_analytics as analytics
import week_cycle
import wsl_codex
from reset_watch import LocalResetEvidence


def item(second,kind,**payload):
    return dict(timestamp=f'2026-12-01T00:00:{second:02d}.000Z',type=kind,payload=payload)


def token(second,n,proven=False):
    counters=dict(total_tokens=n,input_tokens=n-1,output_tokens=1,cached_input_tokens=0)
    info=dict(total_token_usage=counters)
    if proven:info['last_token_usage']=dict(counters)
    return item(second,'event_msg',type='token_count',info=info)


class Log:
    def __init__(self,name,*rows):
        self.stem=name
        self.replace(*rows)

    def replace(self,*rows):
        self.data=b''.join(json.dumps(row).encode()+b'\n' for row in rows)

    def resolve(self):return self.stem
    def stat(self):return SimpleNamespace(st_size=len(self.data))
    def open(self,*args):return io.BytesIO(self.data)


class AccountingAudit(unittest.TestCase):
    s=1796083200
    child=item(10,'session_meta',id='child',forked_from_id='parent',model='m')
    parent=item(1,'session_meta',id='parent',model='m')

    def setUp(self):
        self.db=db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE files(path TEXT PRIMARY KEY,offset INTEGER,highwater INTEGER)')
        db.execute('CREATE TABLE usage(fingerprint TEXT PRIMARY KEY,stamp REAL,tokens INTEGER)')
        db.execute('CREATE INDEX usage_stamp ON usage(stamp)')
        analytics.migrate(db)
        history.migrate(db)
        self.index=SimpleNamespace(format_known={})

    def scan(self,log,stop=lambda:False):
        analytics.scan_file(self.index,self.db,log,stop)
        return self.db.execute('SELECT session,SUM(tokens) FROM usage GROUP BY session ORDER BY session').fetchall()

    def switch(self,back):
        s=self.s
        rows=[(10,s+120000,85,'a'),(100,s+450000,95,'b'),(200,back,80,'a'),(300,back,74,'a')]
        with patch.object(Path,'read_text',side_effect=FileNotFoundError),patch('desktop_core.atomic_json'):
            evidence=LocalResetEvidence('test-file')
            for t,end,r,plan in rows:
                windows=[dict(name='一周',remaining=r,resetsAt=end,plan=plan)]
                evidence.observe(windows,s+t,'live')
                ctx=week_cycle.context(windows,evidence.state,s+t,'live')
                history.store(self.db,s+t,end,r,'live',plan,ctx['start'] if ctx['start_source']=='detected' else None,ctx['reset_kind'])
                self.db.execute('INSERT INTO usage(fingerprint,stamp,tokens) VALUES(?,?,100)',(str(t),s+t))
            self.assertNotIn('reset',evidence.state)
            self.assertEqual((ctx['start'],ctx['reset_kind']),(s+200,'changed'))
            self.assertIsNone(week_cycle.summarize(ctx,200,2,True,s+300)['estimated_total'])
        cycles=history.summarize_cycles(self.db,s+300)
        self.assertEqual([(c['plan'],c['used']) for c in cycles],[('a',200),('b',100),('a',100)])
        self.assertEqual(cycles[0]['remaining'],74)
        return cycles

    def test_earlier_return_deadline_and_late_log(self):
        s=self.s
        self.switch(s+120000)
        history.store(self.db,s+300,s+120000,74,'log','b')
        history.store(self.db,s+310,s+450000,92,'log','b')
        self.assertEqual(history.summarize_cycles(self.db,s+320)[0]['plan'],'a')

    def test_return_with_later_deadline_and_reused_boundary(self):
        s=self.s
        self.switch(s+455000)
        history.store(self.db,s+330,s+465000,73,'live','a',s+200,'changed')
        cycles=history.summarize_cycles(self.db,s+340)
        self.assertEqual(cycles[0]['start'],s+330)
        self.assertEqual(cycles[1]['used'],200)

    def test_five_hour_observation_between_weekly_plans(self):
        s=self.s
        with patch.object(Path,'read_text',side_effect=FileNotFoundError),patch('desktop_core.atomic_json'):
            evidence=LocalResetEvidence('test-file')
            for t,name,plan in [(1,'一周','a'),(50,'5小时','b'),(100,'一周','B')]:
                w=[dict(name=name,remaining=70,resetsAt=s+45000,plan=plan)]
                evidence.observe(w,s+t,'live')
            self.assertEqual(week_cycle.context(w,evidence.state,s+100,'live')['start'],s+50)

    def test_natural_jitter_and_obsolete_snapshot(self):
        d=self.s+history.WEEK
        history.store(self.db,d-1000,d,12,'live','a')
        history.store(self.db,d+10,d+history.WEEK-60,99,'live','a')
        for i,t in enumerate((d-20,d,d+11)):
            self.db.execute('INSERT INTO usage(fingerprint,stamp,tokens) VALUES(?,?,100)',(str(i),t))
        rows=history.summarize_cycles(self.db,d+11)
        self.assertEqual([r['used'] for r in rows],[200,100])
        previous=dict(rows[1],used=999)
        del previous['interval_version']
        self.db.execute('INSERT INTO quota_cycle_snapshots VALUES(?,?)',(previous['id'],json.dumps(previous)))
        partial=history.snapshot(self.db,None,d+11,False,dict(errors=0,pending=True))
        self.assertEqual(partial['cycles'][1]['used'],100)

    def test_native_homes_and_legacy_owner(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);a=root/'custom';b=root/'other'
            first=wsl_codex.state_dir(root,a)
            self.assertNotEqual(first,wsl_codex.state_dir(root,b))
            self.assertEqual(first,wsl_codex.state_dir(root,a))
            old=root/'before';old.mkdir()
            (old/'local-reset-evidence.json').write_text('{}')
            key=hashlib.sha256(wsl_codex.identity(a).encode()).hexdigest()[:16]
            (old/f'token-usage-source-{key}.sqlite3').touch()
            self.assertNotEqual(old,wsl_codex.state_dir(old,Path.home()/'.codex'))
            self.assertEqual(old,wsl_codex.state_dir(old,a))
            unknown=root/'unknown';unknown.mkdir()
            (unknown/'task-notifications.json').write_text('{}')
            self.assertNotEqual(unknown,wsl_codex.state_dir(unknown,a))

    def test_child_matches_cost_with_copied_parent_and_restart(self):
        log=Log('child',self.child,self.parent)
        self.assertEqual(self.scan(log),[])
        self.index=SimpleNamespace(format_known={})
        log.replace(self.child,self.parent,token(11,100,True),token(12,165))
        self.assertEqual(self.scan(log),[('child',165)])
        state={}
        result=[project_cost.parse_line(line,state,log) for line in log.data.splitlines()]
        self.assertEqual([(r[2],r[5]) for r in result if r],[('child',100),('child',65)])

    def test_unproven_and_inherited_counters(self):
        for t in (2,11):
            log=Log('child',self.child,self.parent,token(t,100),token(12,165))
            self.assertEqual(self.scan(log),[('child',65)])
            state={}
            result=[project_cost.parse_line(line,state,log) for line in log.data.splitlines()]
            self.assertEqual([(r[2],r[5]) for r in result if r],[('child',65)])
        incomplete=token(11,100,True)['payload']['info']
        incomplete['last_token_usage']['cached_input_tokens']=1
        self.assertFalse(analytics.proven_fork_start(incomplete,100,99,1,1,2))

    def test_legacy_parent_attribution_is_repaired(self):
        log=Log('child',self.child,self.parent,token(11,123,True))
        self.scan(log)
        self.db.execute('UPDATE usage SET session="parent"')
        self.db.execute('UPDATE files SET session="parent"')
        self.db.execute('DELETE FROM token_members')
        self.db.execute('DELETE FROM token_sources')
        self.assertEqual(self.scan(log),[('child',123)])

    def test_legacy_unverified_fork_is_not_booked_twice(self):
        log=Log('child',self.child,token(11,123,True))
        self.scan(log)
        self.db.execute('DELETE FROM token_members')
        self.db.execute('DELETE FROM token_sources')
        log.replace(self.child,token(11,123),token(12,160))
        self.assertEqual(self.scan(log),[('child',37)])

    def test_source_replace_and_interruption(self):
        log=Log('a',self.parent,token(2,200))
        self.assertEqual(self.scan(log),[('parent',200)])
        floor=self.db.execute('SELECT MAX(rowid) FROM usage').fetchone()[0]
        log.replace(self.parent,token(2,800))
        steps=iter([False,True])
        self.assertEqual(self.scan(log,lambda:next(steps)),[('parent',200)])
        self.index=SimpleNamespace(format_known={})
        self.assertEqual(self.scan(log),[('parent',800)])
        self.assertGreater(self.db.execute('SELECT MAX(rowid) FROM usage').fetchone()[0],floor)
        log.replace(self.parent,token(3,61))
        self.assertEqual(self.scan(log),[('parent',61)])
        self.assertEqual(self.db.execute('SELECT SUM(tokens) FROM quota_workload_events').fetchone()[0],61)

    def test_duplicate_ownership_retains_one_copy(self):
        a=Log('a',self.parent,token(2,200));b=Log('b',self.parent,token(2,200))
        self.scan(a);self.scan(b)
        a.replace(self.parent,token(3,61))
        self.assertEqual(self.scan(a),[('parent',261)])
        b.replace(self.parent,token(3,61))
        self.assertEqual(self.scan(b),[('parent',61)])

    def test_unchanged_fingerprint_can_update_metadata_and_messages(self):
        a=Log('a',self.parent,token(2,200))
        self.scan(a)
        a.replace(item(1,'session_meta',id='second',model='x'),token(2,200))
        self.assertEqual(self.scan(a),[('second',200)])
        b=Log('b',self.parent,item(3,'event_msg',type='agent_message',message='xx'))
        self.scan(b)
        b.replace(self.parent,item(3,'event_msg',type='user_message',message='xy'))
        self.scan(b)
        self.assertEqual(self.db.execute('SELECT role FROM messages').fetchall(),[('user',)])

    def test_previous_cost_index_replays_only_fork_and_reuses_verified_normal(self):
        with tempfile.TemporaryDirectory() as d:
            child=Path(d)/'child.jsonl';normal=Path(d)/'normal.jsonl'
            child.write_bytes(Log('child',self.child,self.parent,token(11,123,True)).data)
            normal.write_bytes(Log('a',self.parent,token(2,200)).data)
            self.scan(normal)
            db=self.db
            project_cost.update(db,[child,normal],budget=3)
            db.execute("UPDATE cost_source_active SET state=json_set(state,'$.parser_revision',4)")
            db.execute('DELETE FROM cost_source_events WHERE path=?',(str(child.resolve()),))
            db.execute('DELETE FROM token_members')
            db.execute('DELETE FROM token_sources')
            self.index=SimpleNamespace(format_known={})
            with patch('token_analytics.usage_fingerprint',side_effect=AssertionError('full rescan')):
                self.scan(normal)
            self.assertEqual(db.execute('SELECT count(*) FROM token_members WHERE kind=0').fetchone()[0],1)
            project_cost.update(db,[child,normal],budget=3)
            self.assertEqual(db.execute('''SELECT SUM(e.tokens) FROM cost_source_active a
                JOIN cost_source_events r ON r.revision=a.revision AND r.path=a.path
                JOIN cost_revision_events e ON e.id=r.event''').fetchone()[0],323)

    def legacy_readers(self,path,cost_ahead=False):
        # Simulate the last installation: separate cursors, no Token owners.
        prefix=Log('prefix',self.parent,item(1,'padding',text='x'*(1024*1024)),token(2,100)).data
        tail=Log('tail',token(3,200)).data
        path.write_bytes(prefix)
        if cost_ahead:self.assertEqual(self.scan(path),[('parent',100)])
        else:project_cost.update(self.db,[path],budget=3)
        with path.open('ab') as stream:stream.write(tail)
        if cost_ahead:project_cost.update(self.db,[path],budget=3)
        else:self.assertEqual(self.scan(path),[('parent',200)])
        self.db.execute('DELETE FROM token_members')
        self.db.execute('DELETE FROM token_sources')
        self.index=SimpleNamespace(format_known={})
        return prefix,tail

    def test_legacy_cost_behind_resumes_only_tail_across_scan_budget(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'lagging.jsonl'
            prefix,tail=self.legacy_readers(path)
            extra=Log('extra',token(4,250)).data
            with path.open('ab') as stream:stream.write(extra)
            with patch('performance_metrics.METRICS',Metrics(True)) as metrics:
                steps=iter((False,True))
                self.assertEqual(self.scan(path,lambda:next(steps)),[('parent',200)])
                self.assertEqual(self.db.execute('SELECT offset FROM files').fetchone()[0],len(prefix)+len(tail))
                self.index=SimpleNamespace(format_known={})
                self.assertEqual(self.scan(path),[('parent',250)])
                self.assertEqual(metrics.snapshot()['token_bytes']['bytes'],len(tail)+len(extra))
            self.assertEqual(self.db.execute('SELECT COUNT(*) FROM token_members WHERE kind=0').fetchone()[0],3)

    def test_legacy_cost_ahead_catches_up_and_replacement_owns_the_prefix(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'ahead.jsonl'
            _,tail=self.legacy_readers(path,cost_ahead=True)
            with patch('performance_metrics.METRICS',Metrics(True)) as metrics:
                self.assertEqual(self.scan(path),[('parent',200)])
                self.assertEqual(metrics.snapshot()['token_bytes']['bytes'],len(tail))
            with path.open('ab') as stream:stream.write(Log('extra',token(4,245)).data)
            self.assertEqual(self.scan(path),[('parent',245)])
            path.write_bytes(Log('replacement',self.parent,token(5,83)).data)
            self.assertEqual(self.scan(path),[('parent',83)])

    def test_legacy_tail_rewrite_requires_unique_source_and_exact_old_counters(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'rewritten.jsonl';db=self.db
            prefix,tail=self.legacy_readers(path)
            replacement=Log('replacement',token(3,400)).data
            self.assertEqual(len(replacement),len(tail))
            path.write_bytes(prefix+replacement)
            for ambiguous in ('other_source','different_counter'):
                with self.subTest(ambiguous):
                    db.execute('SAVEPOINT competing_evidence')
                    if ambiguous=='other_source':
                        db.execute("INSERT INTO files(path,session) VALUES('other','parent')")
                    else:
                        db.execute('UPDATE files SET highwater=201,input_water=200')
                    self.assertEqual(self.scan(path),[('parent',500)])
                    db.execute('ROLLBACK TO competing_evidence')
                    db.execute('RELEASE competing_evidence')
                    self.index=SimpleNamespace(format_known={})
            self.assertEqual(self.scan(path,lambda:True),[('parent',200)])
            self.index=SimpleNamespace(format_known={})
            self.assertEqual(self.scan(path),[('parent',400)])
            self.assertEqual(db.execute('SELECT SUM(tokens) FROM quota_workload_events').fetchone()[0],400)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM token_members WHERE kind=0').fetchone()[0],2)


if __name__=='__main__':unittest.main()
