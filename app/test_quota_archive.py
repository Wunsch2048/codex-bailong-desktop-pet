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
