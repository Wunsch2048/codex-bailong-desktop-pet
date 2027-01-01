"""Only synthetic metadata, on a private Codex home. No credentials or live CLI."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from codex_connection import source_identity
from quota_archive import recover, WEEK
from quota_history import store, visible_quota_change
from quota_identity import account_key, bind_response
from quota_ledger import account_snapshot
from test_quota_accounts import START, READY, anchor, event
from token_calendar import TokenUsageIndex


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.home/'sessions').mkdir()
        self.index=TokenUsageIndex(self.home/'usage.sqlite3', self.home)
        self.db=self.enterContext(closing(self.index.connect()))
        self.native=self.enterContext(closing(sqlite3.connect(self.home/'state_5.sqlite')))
        self.native.execute('CREATE TABLE threads(id TEXT PRIMARY KEY,creator_account_id,creator_user_id,created_at,created_at_ms,model_provider,source)')
        self.turns=self.enterContext(closing(sqlite3.connect(self.home/'thread_history_1.sqlite')))
        self.turns.execute('CREATE TABLE thread_turns(thread_id,rollout_ordinal,started_at,completed_at)')
        self.addr='owner-private'
        self.key=account_key(self.addr,source_identity(self.home),self.home)
        self.end=START+WEEK-1000
        self.now=START+4*WEEK
        self.cycle=anchor(self.now+WEEK-900,74,self.now-START-20,plan='prolite')
        self.history=account_snapshot(self.db,self.key,self.cycle,self.now,True,READY,{})[0]
        self.db.commit()
        self.cache={}

    def fresh(self,thread='first',owner='owner-private',source='vscode',started=START,delay=3,user='member'):
        self.native.execute("insert into threads values(?,?,?,?,?,'openai',?)",
            (thread,owner,user,started,started*1000,source))
        self.native.commit()
        self.turns.execute('insert into thread_turns values(?,?,?,?)',(thread,0,started+delay,started+125))
        self.turns.commit()

    def usage(self,at,tokens,end=None,balance=78,plan='pro',thread='first',linked=False):
        fp=thread+'-'+str(at)
        self.db.execute('INSERT INTO usage VALUES(?,?,?,?,?,?,?,?)',(fp,at,tokens,thread,'m',tokens-1,1,1))
        store(self.db,at,end or self.end,balance,'log',plan)
        if linked:self.db.execute('INSERT INTO quota_event_links VALUES(?,?,?,?)',(fp,at,end or self.end,plan))

    def pair(self):
        self.fresh()
        store(self.db,START-34,self.end,79,'live','pro')
        self.usage(START+7,120)
        store(self.db,START+22,self.end+3,78,'live','pro')
        self.usage(START+60,350,balance=76,linked=True)

    def run_archive(self,history=None,cache=None,stop=lambda:False):
        return recover(self.db,self.home,self.home,self.history if history is None else history,
                       self.now,self.cache if cache is None else cache,stop)

    def test_account_continues_across_edit_without_reading_login_or_persisting_evidence(self):
        self.pair()
        for address,plan in [('early@example.net','pro'),('later@example.org','prolite')]:
            identity=bind_response(dict(accountId=self.addr,rateLimits=dict(planType=plan)),self.home,self.home,
                lambda:dict(account=dict(type='chatgpt',planType=plan,email=address)))
            self.assertEqual(identity['_quota_key'],self.key)
        before=self.db.total_changes
        archives=self.run_archive()
        self.assertEqual([r['used'] for r in archives],[470])
        self.assertEqual(archives[0]['through'],START+60)
        self.assertFalse(archives[0]['complete'])
        self.assertIsNone(archives[0]['estimated_total'])
        self.assertNotIn(self.key,json.dumps(archives))
        self.assertNotIn(self.addr,json.dumps(archives))
        self.assertNotIn('example',json.dumps(archives))
        self.assertEqual(before,self.db.total_changes)
        with patch('quota_archive._confirmed',side_effect=AssertionError):
            self.assertEqual(self.run_archive(),archives)
        self.assertEqual(self.run_archive(cache={}),archives)
        self.assertEqual(self.db.execute('select count(*) from quota_account_samples').fetchone()[0],1)

    def test_mixed_deadlines_and_reused_thread_never_follow_creator(self):
        self.pair()
        self.usage(START+600,5000,self.end+7200,74,'pro','first')
        self.usage(START+700,2300,self.end+10800,70,'plus','first')
        self.assertEqual([r['used'] for r in self.run_archive()],[470])
        self.assertEqual(self.db.execute('select sum(tokens) from usage').fetchone()[0],7770)

    def test_disjoint_plan_keeps_its_own_tokens_interleaving_blocks_recovery(self):
        self.pair()
        self.usage(START+3000,8900,self.end+5,35,'plus','other')
        self.assertEqual([r['used'] for r in self.run_archive()],[470])
        self.usage(START+41,5600,self.end,72,'plus','other')
        self.assertEqual(self.run_archive(cache={}),[])

    def test_no_owner_user_or_live_bracket_is_insufficient(self):
        self.pair()
        self.assertEqual(len(self.run_archive()),1)
        for column,value in [('creator_account_id','alt'),('creator_user_id',None),
                             ('source','subagent'),('model_provider','other')]:
            self.native.execute('UPDATE threads SET '+column+'=?',(value,))
            self.native.commit()
            self.assertEqual(self.run_archive(cache={}),[],column)
            self.native.execute("UPDATE threads SET creator_account_id=?,creator_user_id='member',source='vscode',model_provider='openai'",(self.addr,))
            self.native.commit()
        self.turns.execute('UPDATE thread_turns SET started_at=?',(START-500,))
        self.turns.commit()
        self.assertEqual(self.run_archive(cache={}),[])
        self.turns.execute('UPDATE thread_turns SET started_at=?',(START+2,))
        self.turns.commit()
        self.db.execute("DELETE FROM quota_observations WHERE stamp<?",(START,))
        self.assertEqual(self.run_archive(cache={}),[])

    def test_competing_verified_accounts_revoke_the_window(self):
        self.pair()
        self.fresh('second','other-private',started=START+3,user='another')
        self.usage(START+8,9999,thread='second')
        self.assertEqual(self.run_archive(),[])

    def test_new_unverified_or_ambiguous_owner_cannot_reuse_cache(self):
        self.pair()
        self.assertTrue(self.run_archive())
        for fields in (dict(active=None),dict(conflict=True),dict(accounts=[]),dict(cycles=[])):
            self.assertEqual(self.run_archive(dict(self.history,**fields)),[])
        self.assertEqual(self.run_archive(stop=lambda:True),[])
        other=account_key('separate',source_identity(self.home),self.home)
        alt=account_snapshot(self.db,other,dict(self.cycle,reset_at=self.cycle['reset_at']+1800),
                             self.now,True,READY,{})[0]
        self.assertEqual(self.run_archive(alt),[])
        with patch('quota_archive._confirmed',side_effect=AssertionError('unexpected rescan')):
            self.assertEqual([r['used'] for r in self.run_archive()],[470])
            self.assertEqual(self.run_archive(alt),[])

    def test_late_backfill_invalidates_all_recovered_windows(self):
        from quota_ledger import watch_prefix
        self.pair()
        self.assertTrue(self.run_archive())
        watch_prefix(self.db,self.now-86400)
        self.usage(START+31,150,self.end,77,'plus','other')
        next_history=account_snapshot(self.db,self.key,self.cycle,self.now,True,READY,{},
                                     cache=self.cache,midnight=self.now-86400)[0]
        self.assertNotIn('archive',self.cache)
        self.assertFalse(self.run_archive(next_history))

    def test_shared_login_cannot_recover_from_personal_metadata_or_vice_versa(self):
        self.pair()
        self.history['accounts'][0]['plan']='team'
        self.assertEqual(self.run_archive(),[])
        self.history['accounts'][0]['plan']='plus'
        self.db.execute("UPDATE quota_observations SET plan='team'")
        self.assertEqual(self.run_archive(),[])

    def test_unknown_fingerprint_conflict_and_exact_time_collisions_are_not_counted(self):
        self.pair()
        self.db.execute("UPDATE quota_event_links SET deadline=NULL")
        self.usage(START+500,7777,thread='ambiguous1')
        self.usage(START+500,3000,thread='ambiguous2')
        self.usage(START+660,33,thread='linked',linked=True)
        self.usage(START+660,1800,end=self.end+500,thread='elsewhere',linked=True)
        self.assertEqual([r['used'] for r in self.run_archive()],[153])

    def test_missing_secret_damaged_metadata_and_interrupted_read_are_nonfatal(self):
        self.pair()
        with patch('quota_archive._reader',side_effect=sqlite3.OperationalError('busy')):
            self.assertEqual(self.run_archive(),[])
        self.assertFalse(self.cache)
        bad=self.home/'quota-identity.key'
        bad.write_bytes(b'bad-key')
        self.assertEqual(self.run_archive(),[])
        self.assertEqual(bad.read_bytes(),b'bad-key')

    def test_reset_requires_matching_personal_account_and_two_correlated_readings(self):
        data=dict(accountId=self.addr,conversationId='first',turnId='a',occurredAtMs=START*1000)
        with closing(sqlite3.connect(self.home/'.codex-global-state.sqlite')) as settings:
            settings.execute('create table settings(key,value)')
            settings.execute("insert into settings values('codex-rate-limit-reset-history',?)",(json.dumps([data]),))
            settings.commit()
            last=START+2*86400
            store(self.db,START-52,last,0,'live','pro')
            self.usage(START-31,875,last,0)
            self.usage(START+20,146,START+WEEK,100)
            self.assertEqual(self.run_archive(),[])
            store(self.db,START+61,START+WEEK,100,'live','pro')
            self.assertEqual([r['used'] for r in self.run_archive(cache={})],[146,875])
            for bad in [dict(data,accountId='someone'),dict(data,conversationId='other'),
                        dict(data,occurredAtMs=None),{},[],dict(data,turnId='')]:
                settings.execute('update settings set value=?',(json.dumps([bad]),))
                settings.commit()
                self.assertEqual(self.run_archive(cache={}),[])

    def test_restarts_do_not_duplicate_history_or_feed_a_comparison(self):
        self.pair()
        self.db.commit()
        path=self.home/'sessions'/'rollout-current.jsonl'
        path.write_text(json.dumps(event(4*WEEK-30,130,self.cycle['reset_at'],74,'prolite'))+chr(10),'utf-8')
        for idx in (self.index,TokenUsageIndex(self.home/'usage.sqlite3',self.home)):
            result=idx.poll(now=self.now,account=self.key,cycle=self.cycle)
            hist=result['quota_history']
            self.assertNotIn('recovered',hist)
            recovered=idx.archive_step(hist,now=self.now)
            self.assertEqual([a['used'] for a in recovered],[470])
            self.assertNotIn('recovered',hist)  # No mutation of the delivered snapshot.
            self.assertEqual([a['used'] for a in hist['cycles']],[130])
            self.assertEqual(result['all_total'],600)
            self.assertEqual(result['week_cycle']['used'],130)
            self.assertFalse(hist['anomaly'])
            self.assertIsNone(visible_quota_change(result,[],self.now))
            with patch('quota_archive._reader',side_effect=AssertionError):
                again=idx.poll(now=self.now+10,account=self.key,cycle=self.cycle)['quota_history']
                self.assertEqual(again['recovered'],recovered)
                self.assertFalse(idx.archive_step(again,now=self.now+10))

    def test_queued_refresh_or_replaced_index_cannot_install_a_stale_archive(self):
        self.pair()
        self.db.commit()
        self.assertEqual(self.index.archive_step(self.history,lambda:True,now=self.now),[])
        self.assertNotIn('archive',self.index._quota_prefix)
        self.db.execute('UPDATE quota_accounts SET digest=?',('d'*64,))
        self.db.commit()
        self.assertEqual(self.index.archive_step(self.history,now=self.now),[])
        self.assertNotIn('archive',self.index._quota_prefix)

    def warm(self,expected=(470,)):
        self.pair()
        self.db.commit()
        path=self.home/'sessions'/'rollout-current.jsonl'
        path.write_text(json.dumps(event(4*WEEK-30,130,self.cycle['reset_at'],74,'prolite'))+chr(10),'utf-8')
        hist=self.poll()
        self.assertNotIn('recovered',hist)
        periods=self.index.archive_step(hist,now=self.now)
        self.assertEqual([x['used'] for x in periods],list(expected))
        return periods

    def poll(self,dt=0,**options):
        return self.index.poll(now=self.now+dt,account=self.key,cycle=self.cycle,**options)['quota_history']

    def test_rate_and_cost_continuations_never_evict_confirmed_bars(self):
        periods=self.warm()
        with patch('quota_archive._reader',side_effect=AssertionError('unexpected rescan')):
            for i in range(3):
                self.index.rate_step()
                self.assertEqual(self.poll(10+i*20).get('recovered'),periods)
                def advance_cost(db,*args,**kwargs):
                    db.execute("INSERT OR REPLACE INTO cost_cursor VALUES('test',?)",(i,))
                with patch('project_cost.update',side_effect=advance_cost):
                    self.index.project_step()
                self.assertEqual(self.poll(20+i*20).get('recovered'),periods)

    def test_two_recent_six_recovered_never_shrink_during_aba_or_rate_updates(self):
        for i in range(1,6):
            stamp=START-i*WEEK
            thread='old'+str(i)
            end=stamp+WEEK-200
            self.fresh(thread,started=stamp)
            store(self.db,stamp-25,end,52,'live','pro')
            self.usage(stamp+10,100+i,end,50,'pro',thread)
            store(self.db,stamp+30,end,50,'live','pro')
        first=anchor(self.cycle['reset_at']-WEEK,30,3*WEEK-15,'prolite')
        account_snapshot(self.db,self.key,first,self.now,True,READY,{})
        saved=self.warm((470,101,102,103,104,105))
        self.assertEqual(len(saved),6)
        def verify(hist):
            self.assertEqual(len(hist['cycles']),2)
            self.assertEqual(hist.get('recovered'),saved)
        verify(self.poll(10))
        other=account_key('other',source_identity(self.home),self.home)
        inactive=self.index.poll(now=self.now+15,account=other,
                    cycle=anchor(self.cycle['reset_at']-7200,44,4*WEEK+12,'plus'))['quota_history']
        self.assertNotIn('recovered',inactive)
        self.assertEqual(len(inactive['cycles']),1)
        self.index.rate_step()
        verify(self.poll(20))
        verify(self.poll(30,scan_seconds=0))
        verify(self.poll(40))
        verify(self.poll(86400))

    def test_verified_history_stays_complete_on_rollover_and_partial_tail(self):
        periods=self.warm()
        partial=self.poll(10,scan_seconds=0)
        self.assertTrue(partial['partial'])
        self.assertEqual(partial.get('recovered'),periods)
        self.assertEqual(self.poll(86400,scan_seconds=0).get('recovered'),periods)
        self.assertEqual(self.poll(86400).get('recovered'),periods)

    def test_rollover_lock_keeps_only_an_unchanged_verified_chart_then_rechecks(self):
        periods=self.warm()
        self.native.execute('BEGIN EXCLUSIVE')
        try:
            self.assertEqual(self.poll(86400).get('recovered'),periods)
        finally:
            self.native.rollback()
        self.native.execute("UPDATE threads SET creator_account_id='other'")
        self.native.commit()
        self.assertFalse(self.poll(86410).get('recovered'))

    def test_ledger_edit_during_auxiliary_work_is_not_hidden_by_its_own_commit(self):
        self.warm()
        def external(db,*args,**kwargs):
            self.usage(START+43,80,thread='other')
            self.db.commit()
            db.execute("INSERT OR REPLACE INTO cost_cursor VALUES('test','advance')")
        with patch('project_cost.update',side_effect=external):
            self.index.project_step()
        self.assertEqual([x['used'] for x in self.poll(20).get('recovered',())],[550])

    def test_interrupted_poll_does_not_destroy_committed_history(self):
        periods=self.warm()
        with patch('project_cost.update',side_effect=RuntimeError('test')):
            with self.assertRaises(RuntimeError):self.poll(20)
        self.assertEqual(self.poll(30).get('recovered'),periods)

    def test_optional_archive_failure_cannot_fail_warm_token_scan_or_prevent_retry(self):
        periods=self.warm()
        with patch.object(self.index,'archive_step',side_effect=RuntimeError('optional metadata')):
            result=self.index.poll(now=self.now+86400,account=self.key,cycle=self.cycle)
        self.assertEqual(result['all_total'],600)
        self.assertEqual(result['week_cycle']['used'],130)
        history=result['quota_history']
        self.assertFalse(history.get('recovered'))
        self.assertEqual(self.index.archive_step(history,now=self.now+86400),periods)
        self.assertEqual(self.poll(86410).get('recovered'),periods)

    def test_external_backfill_before_rate_update_rechecks_history_in_one_delivery(self):
        periods=self.warm()
        self.usage(START+43,80,thread='other')
        self.db.commit()
        self.index.rate_step()
        refreshed=self.poll(15)
        self.assertEqual([x['used'] for x in refreshed.get('recovered',())],[550])
        self.assertEqual([x['used'] for x in periods],[470])
        self.usage(START+41,600,self.end,51,'plus','other')
        self.db.commit()
        self.index.rate_step()
        self.assertFalse(self.poll(25).get('recovered'))

    def upgrade(self):
        # A long-lived account upgraded on a locked weekly clock before the
        # first signed reading. Another Plus account was used in the gap.
        self.fresh()
        end=self.cycle['reset_at']
        t=self.now-800
        store(self.db,t,end,52,'live','plus')
        self.usage(t+4,100,end,51,'plus')
        store(self.db,t+10,end,51,'live','plus')
        self.usage(t+60,9000,end+300,55,'plus','other')
        store(self.db,t+100,end,95,'live','prolite')
        self.usage(t+104,200,end,94,'prolite')
        store(self.db,t+108,end+1,94,'live','prolite')
        store(self.db,t+110,end,94,'live','prolite')
        self.db.commit()
        return account_snapshot(self.db,self.key,self.cycle,self.now,True,READY,{})[0]

    def test_change_before_first_signed_sample_is_display_only_and_reversible(self):
        hist=self.upgrade()
        before=json.dumps(hist)
        old=self.run_archive(hist)
        self.assertEqual([(c['plan'],c['used']) for c in old],[('plus',100)])
        self.assertEqual(old[0]['precedes'],hist['cycles'][-1]['id'])
        self.assertLess(old[0]['end'],hist['cycles'][-1]['first_observed'])
        self.assertEqual(json.dumps(hist),before)
        self.assertFalse(old[0]['eligible'])
        self.assertEqual(hist['cycles'][0]['used'],200)
        self.assertEqual(self.db.execute('select sum(tokens) from usage').fetchone()[0],9300)
        other=account_key('competing',source_identity(self.home),self.home)
        shared,_=account_snapshot(self.db,self.key,self.cycle,self.now,True,READY,{},
                      [(other,dict(self.cycle,plan='plus'))])
        self.assertFalse(shared['conflict'])  # Live plans remain distinguishable.
        self.assertFalse(self.run_archive(shared))

    def test_upgrade_vetoes_proximity_alone_or_inconsistent_evidence(self):
        hist=self.upgrade()
        for sql in (
            "UPDATE quota_observations SET deadline=deadline+1 WHERE plan='plus'",
            "DELETE FROM quota_observations WHERE source='live' AND plan='plus'",
            "DELETE FROM quota_observations WHERE source='live' AND plan='prolite'",
            "UPDATE quota_observations SET remaining=98 WHERE plan='plus'",
            "UPDATE quota_observations SET plan='team' WHERE plan='plus'",
            "UPDATE usage SET tokens=0 WHERE tokens=100",
            "UPDATE usage SET tokens=0 WHERE tokens=200",
            "UPDATE usage SET session='disjoint' WHERE tokens=200",
        ):
            with self.subTest(sql=sql):
                self.db.execute('SAVEPOINT evidence')
                self.db.execute(sql)
                self.assertFalse(self.run_archive(hist,{}))
                self.db.execute('ROLLBACK TO evidence')
                self.db.execute('RELEASE evidence')
        self.usage(self.now-200,222,self.cycle['reset_at'],48,'plus','late')
        self.assertFalse(self.run_archive(hist,{}))

    def test_later_log_on_the_same_clock_does_not_erase_or_duplicate_the_prior_upgrade(self):
        hist=self.upgrade()
        expected=self.run_archive(hist)
        self.assertTrue(expected)
        self.usage(self.now-10,230,self.cycle['reset_at'],41,'plus')
        # A late log alone is not a new account reading. Reopening the app
        # must show the same prior stage as the previously checked cache.
        pending=account_snapshot(self.db,self.key,self.cycle,self.now,True,READY,{})[0]
        self.assertEqual(self.run_archive(pending,{}),expected)
        new=account_snapshot(self.db,self.key,dict(self.cycle,plan='plus',through=self.now-5,
                            remaining=41),self.now,True,READY,{})[0]
        # Once the same user has signed both plans, the main ledger can
        # account for both sides. Never also show a recovered Plus bar.
        self.assertEqual([(c['plan'],c['used']) for c in new['cycles']],
                         [('plus',230),('prolite',200),('plus',100)])
        self.assertEqual(self.run_archive(new,{}),[])

    def test_upgrade_cannot_borrow_corroboration_from_after_the_first_ledger_reading(self):
        hist=self.upgrade()
        self.assertTrue(self.run_archive(hist,{}))
        other=account_key('competing',source_identity(self.home),self.home)
        account_snapshot(self.db,other,dict(self.cycle,through=self.now-698,plan='plus',
                         reset_at=self.cycle['reset_at']+300),self.now,True,READY,{})
        self.assertFalse(self.run_archive(hist,{}))

    def test_early_refill_can_close_a_verified_window_before_its_due_date(self):
        # The old window originally had two days left. The replacement is
        # already signed, so the former deadline need not have elapsed.
        before=self.history['cycles'][-1]['start']
        start=before-3600
        end=before+2*86400
        self.fresh(started=start)
        store(self.db,start-20,end,19,'live','plus')
        self.usage(start+8,430,end,18,'plus')
        store(self.db,start+25,end,18,'live','plus')
        self.assertEqual([x['used'] for x in self.run_archive()],[430])
        self.usage(before+60,70,end,17,'plus')
        self.assertFalse(self.run_archive(cache={}))

    def test_other_creator_on_same_clock_blocks_the_legacy_plan(self):
        hist=self.upgrade()
        self.fresh(thread='competing',owner='another',started=self.now-799)
        self.usage(self.now-795,100,self.cycle['reset_at'],51,'plus','competing')
        self.assertFalse(self.run_archive(hist,{}))

    def test_inherited_or_wrong_conversation_is_not_a_bridge_between_plans(self):
        hist=self.upgrade()
        self.native.execute("UPDATE threads SET creator_account_id='other'")
        self.native.commit()
        self.assertFalse(self.run_archive(hist,{}))
        self.native.execute("UPDATE threads SET creator_account_id=?,source='subagent'",(self.addr,))
        self.native.commit()
        self.assertFalse(self.run_archive(hist,{}))

    def test_new_owner_between_commit_and_recovery_blocks_old_plan(self):
        hist=self.upgrade()
        other=account_key('competing',source_identity(self.home),self.home)
        account_snapshot(self.db,other,dict(self.cycle,plan='plus'),self.now,True,READY,{})
        self.assertFalse(self.run_archive(hist,{}))

    def test_recovered_early_rise_is_not_inferred_from_a_plan_change(self):
        self.pair()
        start=START+3600
        self.fresh('second',started=start)
        end=start+WEEK
        store(self.db,start-20,end,100,'live','pro')
        self.usage(start+8,430,end,99,'pro','second')
        store(self.db,start+25,end,98,'live','pro')
        early=self.run_archive()
        self.assertEqual([c['early_rise'] for c in early],[True,False])
        self.db.execute("UPDATE quota_observations SET plan='plus' WHERE deadline=?",(end,))
        self.assertEqual([c['early_rise'] for c in self.run_archive(cache={})],[False,False])
