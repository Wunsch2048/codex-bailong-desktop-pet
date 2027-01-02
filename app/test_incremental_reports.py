"""Stateful scan tests with synthetic sources and a full projection as oracle."""
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import project_cost as cost
import project_cost_store as store
import token_analytics as analytics
from token_calendar import TokenUsageIndex


MODEL='gpt-6.1-sol'
MID=datetime(2026,12,26).timestamp()
NOW=MID+3600


class RollupTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        cost.migrate(self.db)
        store.migrate(self.db)
        self.cache={}
        self.source()

    def source(self,name='a',rev='r',sid='one',at=NOW,extra=None):
        data=dict(session=sid,last_stamp=at,**(extra or {}))
        self.db.execute('INSERT OR REPLACE INTO cost_source_active VALUES (?,?,?,?,?,?,?,?)',
            (name,rev,sid,10,json.dumps(data),json.dumps(dict(mtime=at,digest=rev)),0,0))

    def event(self,key,stamp=NOW-30,tokens=50,model=MODEL,sid='one',project='d:/a',
              *,source='a',rev='r',legacy=False,known=1):
        table='cost_events' if legacy else 'cost_revision_events'
        self.db.execute(f'INSERT INTO {table} VALUES (?,?,?,?,?,?,?,?,?,?)',
            (key,stamp,sid,project,model,tokens,tokens-10,1,10,known))
        if not legacy:self.link(key,source,rev)

    def link(self,key,source='a',rev='r'):
        self.db.execute('INSERT INTO cost_source_events VALUES (?,?,?)',(source,rev,key))

    def compare(self,now=NOW,bounds=None,*,trace=None):
        args=(self.db,now,dict(pending=False,errors=0),None,None,bounds)
        if trace is not None:self.db.set_trace_callback(trace.append)
        try:
            actual=cost.snapshot(*args,cache=self.cache)
        finally:self.db.set_trace_callback(None)
        self.assertEqual(actual,cost.snapshot(*args))
        return actual

    @staticmethod
    def total(result):
        return sum(p['tokens'] for p in result['ranges']['all'])

    def test_idle_avoids_history_append_only_reads_new_events(self):
        self.event('e')
        first=self.compare()
        lines=[]
        same=self.compare(trace=lines)
        self.assertEqual(first,same)
        self.assertFalse(any('cost_revision_events' in q and q.startswith('SELECT') for q in lines))
        self.event('later',stamp=NOW-1,tokens=70)
        lines.clear()
        with patch.object(store,'revision_events',wraps=store.revision_events) as scan:
            data=cost.snapshot(self.db,NOW,dict(pending=False,errors=0),cache=self.cache)
        self.assertEqual(scan.call_args.args[1],1)
        self.assertEqual(data,self.compare())
        self.assertEqual(self.total(data),120)
        self.assertEqual(self.total(first),50)
        # Published hours cannot be a mutable copy of the running accumulators.
        same['chart_cost']['hours']['0'][MODEL][0]=42
        data['chart_cost']['hours'].clear()
        self.assertEqual(self.total(self.compare()),120)

    def test_older_staged_event_published_after_another_session(self):
        self.event('first',rev='work')
        self.event('second',tokens=90)
        self.assertEqual(self.total(self.compare()),90)
        self.link('first')
        self.db.execute("DELETE FROM cost_source_events WHERE revision='work'")
        self.assertEqual(self.total(self.compare()),140)
        self.assertEqual(self.total(self.compare()),140)

    def test_new_session_uses_tail_but_old_staged_session_rebuilds(self):
        self.event('unpublished',sid='three',source='c')
        self.event('first')
        self.assertEqual(self.total(self.compare()),50)
        self.source('b',sid='two')
        self.event('new',sid='two',source='b')
        with patch.object(store,'revision_events',wraps=store.revision_events) as scan:
            data=cost.snapshot(self.db,NOW,{},cache=self.cache)
        self.assertEqual(scan.call_args.args[1],2)
        self.assertEqual(self.total(data),100)
        self.source('c',sid='three')
        self.assertEqual(self.total(self.compare()),150)

    def test_history_cutoff_changed_without_replacing_event_ids(self):
        self.event('a',source='rollout-one.jsonl')
        self.source('rollout-one.jsonl',at=NOW-30)
        # A continuation is selected above the original candidate.
        self.source('continued',at=NOW+1,extra=dict(
            history_base=dict(thread_id='one',end_byte_offset=1),
            created=datetime.fromtimestamp(NOW-25).astimezone().isoformat()))
        self.event('b',stamp=NOW-5,source='continued',tokens=90)
        self.assertEqual(self.total(self.compare()),140)
        self.source('continued',at=NOW+1,extra=dict(
            history_base=dict(thread_id='one',end_byte_offset=1),
            created=datetime.fromtimestamp(NOW-30).astimezone().isoformat()))
        self.assertEqual(self.total(self.compare()),90)

    def test_duplicate_links_unlimited_beats_several_inheritance_bounds(self):
        self.event('e')
        self.source('b','q','two')
        self.link('e','b','q')
        self.assertEqual(self.total(self.compare()),50)
        store.select_sources(self.db)
        cuts=[(None,NOW-45,1),(NOW-45,None,1),(NOW-45,NOW-30,0),(NOW-42,NOW-10,1)]
        for a,b,n in cuts:
            self.db.execute("UPDATE temp.cost_selected_source SET before=CASE WHEN path='a' THEN ? ELSE ? END",(a,b))
            self.assertEqual(len(list(store.revision_events(self.db))),n)

    def test_rewrite_lower_canonical_copy_and_legacy_order(self):
        self.event('old',tokens=2000)
        self.event('previous',sid='legacy',legacy=True,model='no-rate')
        self.event('suppressed',legacy=True)
        self.assertEqual(self.total(self.compare()),2050)
        self.source('replacement','v',at=NOW+1)
        self.event('new',tokens=100,source='replacement',rev='v')
        changed=self.compare()
        self.assertEqual((self.total(changed),changed['source_conflicts']),(150,1))
        self.event('added',tokens=63,source='replacement',rev='v')
        self.assertEqual(self.total(self.compare()),213)
        self.source('converted','c','legacy',at=NOW+3)
        self.event('converted',sid='legacy',source='converted',rev='c',tokens=66)
        self.assertEqual(self.total(self.compare()),229)

    def test_future_cutoff_clock_rollback_and_date_change(self):
        self.event('yesterday',MID-1)
        self.event('future',NOW+20)
        self.assertEqual(self.total(self.compare()),50)
        self.assertEqual(self.total(self.compare(NOW+19)),50)
        self.assertEqual(self.total(self.compare(NOW+20)),100)
        self.assertEqual(self.total(self.compare(NOW-1)),50)
        tomorrow=self.compare(NOW+86400)
        self.assertEqual(self.total(tomorrow),100)
        self.assertEqual(tomorrow['chart_cost']['hours'],{})
        d=datetime.fromtimestamp(MID-1).date()
        self.assertEqual(self.total(self.compare(NOW+86500,(d,d))),100)

    def test_repricing_and_partial_coverage_do_not_reuse_stale_totals(self):
        self.event('priced')
        self.event('partial',known=0)
        self.event('unknown',model='new-model')
        before=self.compare()
        with patch('cost_preferences.price_history',return_value=dict(
                builtin={MODEL:(0,0,0),'new-model':(3,3,3)},manual={},versions=[])):
            after=self.compare()
        self.assertEqual(before['ranges']['all'][0]['pending_tokens'],100)
        self.assertEqual(after['ranges']['all'][0]['pending_tokens'],50)
        self.assertNotEqual(before['price_revision'],after['price_revision'])
        self.assertEqual(self.compare(),before)

    def test_membership_is_current_and_only_pricing_eligibility_invalidates_hours(self):
        self.event('no-path',project='')
        first=self.compare()
        self.assertFalse(first['chart_cost']['hours'])
        self.db.execute("INSERT INTO cost_session_assignment VALUES('one','d:/b',0)")
        moved=self.compare()
        self.assertTrue(moved['chart_cost']['hours'])
        self.db.execute("UPDATE cost_session_assignment SET project='d:/c',archived=1")
        shown=self.compare()
        self.assertTrue(shown['ranges']['all'][0]['archived'])
        self.assertEqual(shown['ranges']['all'][0]['id'],'d:/c')
        self.db.execute("UPDATE cost_session_assignment SET project=''")
        self.assertFalse(self.compare()['chart_cost']['hours'])

    def test_price_updates_reuse_numeric_groups_and_rebuild_only_for_changed_boundaries(self):
        self.event('zero',NOW-60);self.event('positive',NOW-50);self.event('partial',NOW-40,known=0)
        self.db.execute("UPDATE cost_revision_events SET cached=0 WHERE id='zero'")
        history=dict(manual={},builtin={MODEL:(2,.1,10)},versions=[])
        with patch('cost_preferences.price_history',return_value=history):
            original=self.compare()
            history['manual'][MODEL]=[1,None,5]
            with patch.object(store,'revision_events',side_effect=AssertionError('unexpected full read')):
                edited=cost.snapshot(self.db,NOW,{},cache=self.cache)
            self.assertEqual(edited,cost.snapshot(self.db,NOW,{}))
            self.assertEqual(edited['ranges']['all'][0]['pending_tokens'],100)
            self.assertEqual(edited['chart_cost']['hours']['0'][MODEL][1],50)
            history['manual'].clear()
            history['versions'].append(dict(observed_at=NOW+1,rates={MODEL:dict(rates=[4,.2,20])}))
            with patch.object(store,'revision_events',side_effect=AssertionError('unexpected full read')):
                after=cost.snapshot(self.db,NOW+2,{},cache=self.cache)
            self.assertEqual(after['ranges'],original['ranges'])
            self.event('new',NOW+2)
            self.compare(NOW+2)
            history['versions'][0]['observed_at']=NOW-55
            with patch.object(store,'revision_events',wraps=store.revision_events) as scan:
                replaced=cost.snapshot(self.db,NOW+3,{},cache=self.cache)
            self.assertIsNone(scan.call_args.args[1])
            self.assertEqual(replaced,cost.snapshot(self.db,NOW+3,{}))

    def test_abandoned_high_rowid_can_be_reused_by_append(self):
        self.event('ok')
        self.event('work',rev='unused')
        self.assertEqual(self.total(self.compare()),50)
        self.db.execute("DELETE FROM cost_source_events WHERE revision='unused'")
        self.event('next')
        self.assertEqual(self.total(self.compare()),100)

    def test_interrupted_stream_does_not_leave_temp_table_or_change_cache_size(self):
        self.event('row')
        store.select_sources(self.db)
        size=self.db.execute('PRAGMA temp.cache_size').fetchone()
        with closing(store.revision_events(self.db)) as rows:next(rows)
        self.assertEqual(self.db.execute('PRAGMA temp.cache_size').fetchone(),size)
        self.assertFalse(self.db.execute("SELECT 1 FROM sqlite_temp_master WHERE name='cost_visible'").fetchone())
        self.assertEqual(self.total(self.compare()),50)


class PrefixTests(unittest.TestCase):
    """Interleaved log updates must not turn a small append into a full reread."""
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.enterContext(patch.dict(store._STATES,clear=True))
        self.enterContext(patch.dict(store._HASHES,clear=True))

    def logs(self,n):
        paths=[]
        for i in range(n):
            p=self.root/f'rollout-{i:02}.jsonl'
            p.write_text(json.dumps(dict(type='session_meta',payload=dict(
                id=f's{i}',model=MODEL,cwd='D:/project')))+'\n'+' '*16384+'\n',encoding='utf8')
            paths.append(p)
        self.scan(paths,100)
        return paths

    def scan(self,paths,total=None):
        if total is not None:
            row=dict(type='event_msg',timestamp=datetime.fromtimestamp(MID+total).astimezone().isoformat(),
                     payload=dict(type='token_count',info=dict(total_token_usage=dict(
                         total_tokens=total,input_tokens=total*9//10,output_tokens=total//10))))
            for path in paths:
                with path.open('a',encoding='utf8') as f:f.write(json.dumps(row)+'\n')
        progress=cost.update(self.db,paths,budget=5)
        self.assertFalse(progress['pending'] or progress['errors'])

    def test_interleaved_appends_do_not_keep_temporary_revisions(self):
        paths=self.logs(8)
        with patch.object(store,'digest',wraps=store.digest) as reads:
            self.scan(paths,200)
            self.scan(paths,300)
        self.assertEqual(reads.call_count,0)
        self.assertLessEqual(len(store._STATES),8)
        rows,_=store.active_events(self.db)
        self.assertEqual(sum(r[5] for r in rows),2400)

    def test_auditing_quiet_logs_preserves_both_active_prefixes(self):
        paths=self.logs(11)
        hot,quiet=paths[-2:],paths[:-2]
        self.scan(hot,200)
        self.db.executemany('UPDATE cost_source_active SET checked=0 WHERE path=?',
                            [(str(p.resolve()),) for p in quiet])
        with patch.object(store,'digest',wraps=store.digest) as reads:
            self.scan(quiet)
            self.assertEqual(reads.call_count,len(quiet))
            self.scan(hot,300)
            self.assertEqual(reads.call_count,len(quiet))
            self.db.execute('UPDATE cost_source_active SET checked=0')
            self.scan(hot,400)
            self.assertEqual(reads.call_count,len(quiet)+len(hot))
        self.assertLessEqual(len(store._STATES),8)
        rows,_=store.active_events(self.db)
        self.assertEqual(sum(r[5] for r in rows),1700)

    def test_rolled_back_prefix_is_verified_before_append(self):
        paths=self.logs(1)
        self.db.commit()
        self.scan(paths,200)
        self.db.rollback()
        with patch.object(store,'digest',wraps=store.digest) as reads:
            self.scan(paths,300)
            self.assertEqual(reads.call_count,1)
        rows,_=store.active_events(self.db)
        self.assertEqual(sum(r[5] for r in rows),300)


class IndexTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        logs=self.root/'sessions'
        logs.mkdir()
        self.file=logs/'rollout-one.jsonl'
        self.index=TokenUsageIndex(self.root/'t.sqlite',self.root)
        self.header=dict(type='session_meta',timestamp=self.iso(MID-86000),
                         payload=dict(id='one',cwd='D:/project',model=MODEL))
        self.write(100,MID-10,reset=True)

    @staticmethod
    def iso(t):
        return datetime.fromtimestamp(t).astimezone().isoformat()

    def write(self,total,at,reset=False):
        item=dict(type='event_msg',timestamp=self.iso(at),
                  payload=dict(type='token_count',info=dict(total_token_usage=dict(
                      total_tokens=total,input_tokens=total*9//10,output_tokens=total//10,
                      cached_input_tokens=total//5))))
        with self.file.open('w' if reset else 'a',encoding='utf8') as f:
            if reset:f.write(json.dumps(self.header)+'\n')
            f.write(json.dumps(item)+'\n')

    def check(self,now=NOW):
        result=self.index.poll(now,scan_seconds=5,account='')
        self.assertFalse(result['partial'])
        data=result['projects']
        with closing(self.index.connect()) as db:
            report=self.index.snapshot(db,now)
            self.assertEqual({k:v for k,v in result['report'].items() if k!='rates'},report['report'])
            self.assertEqual(result['all_total'],report['all_total'])
            metrics={k:data[k] for k in ('pending','errors','initial_pending','waiting_tail','syncing')}
            cold=cost.snapshot(db,now,metrics,[self.file],self.root)
            self.assertEqual(data,cold)
        return result

    def test_distinct_sessions_across_midnight_and_late_backfill(self):
        self.write(130,MID)
        self.write(170,NOW+1)
        first=self.check()
        self.assertEqual((first['report']['sessions'],first['all_total']),(1,130))
        self.assertEqual(self.check(NOW+1)['all_total'],170)
        with patch.object(analytics,'report_metadata',wraps=analytics.report_metadata) as meta:
            self.index.poll(NOW+2)
            self.assertFalse(any(c.args[1] is None for c in meta.call_args_list))
            self.write(200,MID-50)
            self.index.poll(NOW+3)
            self.assertTrue(any(c.args[1] is None for c in meta.call_args_list))
        self.assertEqual(self.check(NOW+4)['all_total'],200)
        self.assertEqual(self.check(NOW+86400)['report']['sessions'],1)

    def test_metadata_nulls_and_missing_fields_match_original_sql(self):
        with closing(self.index.connect()) as db:
            for i,(s,m) in enumerate([(None,None),('s','m'),('s',None),('',None),(None,analytics.UNKNOWN)]):
                db.execute('INSERT INTO usage(fingerprint,stamp,tokens,session,model) VALUES(?,?,?,?,?)',
                           (str(i),MID+i-2,70,s,m))
            for t in (MID-4,MID-2,MID-1,MID,MID+1,MID+10):
                meta=analytics.report_metadata(db,None,min(MID,t))
                rows=analytics.daily_model_rows(db,None,t,include_end=True)
                actual=analytics.report_snapshot(db,t,rows,meta if t>=MID else None)
                count=db.execute("SELECT COUNT(DISTINCT session) FROM usage WHERE stamp<=? AND session!=''",(t,)).fetchone()[0]
                incomplete=bool(db.execute("SELECT 1 FROM usage WHERE stamp<=? AND (session='' OR model=?) LIMIT 1",(t,analytics.UNKNOWN)).fetchone())
                self.assertEqual((actual['sessions'],actual['metadata_incomplete']),(count,incomplete))

    def test_rewrite_temporary_errors_and_rollback_keep_last_committed_snapshot(self):
        first=self.check()
        before=self.index._cost_cache['totals']
        self.write(170,NOW-5)
        with patch('rate_index.update',side_effect=sqlite3.OperationalError('cancel')):
            with self.assertRaises(sqlite3.OperationalError):self.index.poll(NOW)
        self.assertIs(before,self.index._cost_cache['totals'])
        self.assertEqual(RollupTests.total(first['projects']),100)
        self.assertEqual(RollupTests.total(self.check()['projects']),170)
        self.write(50,MID-30,reset=True)
        changed=self.check()
        self.assertEqual((changed['all_total'],RollupTests.total(changed['projects'])),(50,50))

    def test_external_changes_invalidate_even_with_timestamp_restored(self):
        self.check()
        f=self.index.path
        s=f.stat()
        with closing(sqlite3.connect(f)) as db,db:
            db.execute("UPDATE usage SET model=?,session=''",(analytics.UNKNOWN,))
            db.execute("UPDATE cost_revision_events SET tokens=88")
        os.utime(f,ns=(s.st_atime_ns,s.st_mtime_ns))
        changed=self.check()
        self.assertEqual(changed['report']['sessions'],0)
        self.assertTrue(changed['report']['metadata_incomplete'])
        self.assertEqual(RollupTests.total(changed['projects']),88)

    def test_project_and_rate_continuation_does_not_discard_projections(self):
        first=self.check()
        self.write(180,NOW-3)
        progress=self.index.project_step()
        with patch('token_calendar.time.time',return_value=NOW):
            project=self.index.project_snapshot(progress)
            self.index.rate_step()
        self.assertEqual(RollupTests.total(project),180)
        with patch.object(store,'revision_events',wraps=store.revision_events) as events:
            with patch.object(analytics,'report_metadata',wraps=analytics.report_metadata) as meta:
                current=self.index.poll(NOW)
                self.assertFalse(any(c.args[1] is None for c in meta.call_args_list))
                events.assert_not_called()
        self.assertEqual(current['projects']['ranges'],project['ranges'])
        self.assertEqual(first['all_total'],100)
        self.assertEqual(current['all_total'],180)

