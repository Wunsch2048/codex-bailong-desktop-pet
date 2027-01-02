"""Scoped quota accounting with synthetic identities, without a live CLI or user files."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

import quota
from quota_history import WEEK, migrate, record_line, store, visible_quota_change
from quota_identity import account_key, bind_response, matches_window
from quota_ledger import account_snapshot
from token_analytics import migrate as analytics_migrate, usage_fingerprint
from token_calendar import TokenUsageIndex
from week_cycle import context


A='a'*64
B='b'*64
C='c'*64
START=1_800_000_000
EA=START+WEEK-500
EB=EA-3600
EC=EA-900
READY=dict(errors=0,pending=False)


def anchor(end,remaining,dt=0,plan='plus'):
    return context([dict(name='一周',remaining=remaining,resetsAt=end,plan=plan)],{},
                   START+dt,'live')


def event(dt,total,end=EA,remaining=80,plan='plus'):
    usage=dict(total_tokens=total,input_tokens=total-10,output_tokens=10,cached_input_tokens=0)
    payload=dict(type='token_count',info=dict(total_token_usage=usage))
    if end:
        payload['rate_limits']=dict(secondary=dict(used_percent=100-remaining,
            window_minutes=10080,resets_at=end),plan_type=plan)
    return dict(timestamp=datetime.fromtimestamp(START+dt,timezone.utc).isoformat(),
                type='event_msg',payload=payload)


class IdentityTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.sample=dict(accountId='synthetic-key',rateLimits=dict(planType='plus',
            secondary=dict(windowDurationMins=10080,resetsAt=EA,usedPercent=28)))

    def test_api_identity_not_plan_and_no_plaintext_in_display(self):
        member=Mock(return_value=None)
        data=bind_response(self.sample,self.root,self.root,member)
        windows=quota.quota_windows(data)
        self.assertEqual(len(windows.account),64)
        self.assertNotIn('synthetic-key',str(data))
        self.assertNotIn(windows.account,json.dumps(windows))
        self.assertNotIn('accountId',data)
        second=dict(self.sample,rateLimits=dict(self.sample['rateLimits'],planType='pro'))
        self.assertEqual(quota.quota_windows(bind_response(second,self.root,self.root,member)).account,windows.account)
        self.assertNotEqual(quota.quota_windows(bind_response(second,self.root/'b',self.root,member)).account,windows.account)
        self.assertNotEqual(account_key('other','local',self.root),windows.account)
        self.assertEqual(account_key('', 'local',self.root),'')
        self.assertEqual(quota.quota_windows(dict(data,_quota_key='../a')).account,'')

    def test_shared_workspace_members_are_separate_and_unconfirmed_is_unknown(self):
        self.sample['rateLimits']['planType']='team'
        def read(email):
            data=bind_response(self.sample,self.root,self.root,lambda:dict(
                account=dict(type='chatgpt',planType='team',email=email)))
            if email:self.assertNotIn(email,str(data))
            return quota.quota_windows(data).account
        self.assertNotEqual(read('a@example.invalid'),read('b@example.invalid'))
        self.assertEqual(read('A@example.invalid'),read('a@example.invalid'))
        self.assertEqual(read(None),'')
        self.assertEqual(bind_response(self.sample,self.root,self.root,lambda:None)['_quota_key'],'')
        self.assertFalse(any(b'example.invalid' in f.read_bytes() for f in self.root.iterdir()))

    def test_key_corruption_does_not_replace_identity_or_return_raw_id(self):
        path=self.root/'quota-identity.key'
        path.write_bytes(b'broken')
        self.assertEqual(account_key('test','source',self.root),'')
        self.assertEqual(path.read_bytes(),b'broken')

    def test_changing_login_during_cli_read_rejects_late_reply(self):
        import io
        process=Mock()
        process.stdin=io.StringIO()
        process.poll.return_value=0
        process.stdout=io.StringIO(json.dumps(dict(id=1,result={}))+'\n'+json.dumps(dict(id=2,result=self.sample))+'\n')
        with patch('quota.find_codex',return_value='dummy'),patch('quota.data_dir',return_value=self.root), \
                patch('codex_connection.data_home',return_value=self.root),patch('quota.subprocess.Popen',return_value=process), \
                patch('quota_identity.login_stamp',side_effect=[1,2]),patch('codex_connection.cli_command',return_value=['dummy']):
            with self.assertRaises(quota.QuotaFailure) as caught:quota._read_quota_once(timeout=2)
        self.assertEqual(caught.exception.code,'account_changed')
        self.assertTrue(caught.exception.retryable)

    def test_session_needs_compatible_week_and_plan(self):
        w=dict(name='一周',resetsAt=EA,plan='plus')
        self.assertTrue(matches_window([dict(w,resetsAt=EA+5)],[w]))
        self.assertFalse(matches_window([dict(w,resetsAt=EB)],[w]))
        self.assertFalse(matches_window([dict(w,plan='team')],[w]))
        self.assertFalse(matches_window([dict(w,name='5小时')],[w]))

    def test_equal_week_does_not_override_a_conflicting_five_hour_window(self):
        week=dict(name='一周',resetsAt=EA,plan='plus')
        short=dict(name='5小时',resetsAt=START+600,plan='plus')
        live=[short,week]
        self.assertTrue(matches_window([week,dict(short,resetsAt=START+603)],live))
        self.assertFalse(matches_window([week,dict(short,resetsAt=START+7200)],live))
        self.assertTrue(matches_window([short],[short]))


class LedgerTests(unittest.TestCase):
    def setUp(self):
        db=self.db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE files (path TEXT PRIMARY KEY,offset INTEGER,highwater INTEGER)')
        db.execute('CREATE TABLE usage (fingerprint TEXT PRIMARY KEY,stamp REAL,tokens INTEGER)')
        db.execute('CREATE INDEX usage_stamp ON usage(stamp)')
        analytics_migrate(db)
        migrate(db)
        self.total=0

    def add(self,dt,tokens,end=EA,remaining=80,plan='plus',*,legacy=False,model='m'):
        self.total+=tokens
        obj=event(dt,self.total,end,remaining,plan)
        u=obj['payload']['info']['total_token_usage']
        fp=usage_fingerprint(obj,self.total,u)
        self.db.execute('INSERT INTO usage VALUES(?,?,?,?,?,?,?,?)',
            (fp,START+dt,tokens,'same thread',model,tokens-10,10,1))
        self.db.execute('INSERT INTO quota_workload_events VALUES(?,?,?,?,?,?)',(fp,model,tokens,0,'standard','high'))
        if legacy:
            if end:store(self.db,START+dt,end,remaining,plan=plan)
        else:
            record_line(self.db,json.dumps(obj).encode())
        return fp

    def snapshot(self,pairs,now=100,key=None):
        current=key if key is not None else pairs[-1][0]
        cycle=pairs[-1][1] if pairs and current==pairs[-1][0] else None
        sums=dict(self.db.execute("SELECT date(stamp,'unixepoch','localtime'),sum(tokens) FROM usage GROUP BY 1"))
        history,week=account_snapshot(self.db,current,cycle,START+now,True,READY,sums,pairs)
        self.assertEqual(self.db.execute('SELECT COALESCE(SUM(tokens),0) FROM usage').fetchone()[0],self.total)
        return history,week

    def test_sample_without_an_identity_keeps_a_numeric_label_and_cannot_be_renamed(self):
        self.add(10,100,EA,53)
        history,_=self.snapshot([(A,anchor(EA,60))])
        self.assertEqual(history['accounts'][0].identity,A)
        self.db.execute('UPDATE quota_accounts SET id=id+10')
        history,_=self.snapshot([],key=A)
        self.assertEqual(history['accounts'][0].identity,'')
        self.assertEqual(history['accounts'][0]['cycles'][0]['used'],100)

    def test_same_plan_aba_with_earlier_return_and_one_thread(self):
        self.add(10,100,EB,85,model='A')
        self.add(20,200,EA,53,model='B')
        self.add(30,300,EB,80,model='A')
        pairs=[(A,anchor(EB,90)),(B,anchor(EA,60,15)),(A,anchor(EB,80,35))]
        h,w=self.snapshot(pairs)
        self.assertEqual([len(a['cycles']) for a in h['accounts']],[1,1])
        self.assertEqual(h['cycles'][0]['used'],400)
        self.assertEqual(w['used'],400)
        self.assertEqual(h['cycles'][0]['model'],'A')
        self.assertEqual(h['cycles'][0]['drop'],10)
        self.assertEqual([s['tokens'] for s in h['cycles'][0]['segments']],[100,300])
        self.assertEqual(h['accounts'][1]['cycles'][0]['used'],200)
        self.assertEqual(h['unassigned'],{})
        h2,_=self.snapshot(pairs)
        self.assertEqual(h2,h)
        self.assertEqual(self.db.execute('SELECT count(*) FROM quota_account_samples').fetchone()[0],3)

    def test_interleaved_accounts_get_opposite_comparisons_against_their_own_baselines(self):
        readings=[]
        for offset in (-WEEK,0):
            readings.extend([(A,anchor(EA+offset,100,offset)),(B,anchor(EB+offset,100,offset+1))])
            for step in range(1,4):
                dt=offset+20*step
                self.add(dt,10000 if offset else 20000,EA+offset,100-10*step)
                self.add(dt+1,20000 if offset else 10000,EB+offset,100-10*step)
        readings.append((A,anchor(EA,70,70)))
        up,_=self.snapshot(readings)
        self.assertEqual(up['anomaly']['change'],100)
        self.assertEqual(up['anomaly']['baseline_cycle_id'],up['cycles'][1]['id'])
        self.assertEqual([x['used'] for x in up['cycles']],[60000,30000])
        down,_=self.snapshot([(B,anchor(EB,70,75))])
        self.assertEqual(down['anomaly']['change'],-50)
        self.assertEqual(down['anomaly']['baseline_cycle_id'],down['cycles'][1]['id'])
        self.assertEqual([x['used'] for x in down['cycles']],[30000,60000])
        self.assertNotEqual(up['anomaly']['baseline_cycle_id'],down['anomaly']['baseline_cycle_id'])
        self.assertEqual(up['unassigned'],{})
        self.assertEqual(down['unassigned'],{})

    def verified_history(self):
        readings=[]
        for offset in (-WEEK,0):
            readings.append((A,anchor(EA+offset,100,offset)))
            for step in (1,2,3):
                self.add(offset+20*step,10000 if offset else 20000,EA+offset,100-10*step)
        cache={}

        def replay(at, pairs=(), *, key=A, pending=False, errors=0, complete=True):
            return account_snapshot(self.db,key,None,START+at,complete,dict(pending=pending,errors=errors),
                                    {},pairs,cache=cache)[0]
        self.assertEqual(replay(100,readings)['anomaly']['change'],100)
        return replay

    def test_partial_scan_keeps_only_last_verified_estimates_while_usage_advances(self):
        replay=self.verified_history()
        self.add(120,60000,EA,60)
        for state in (dict(pending=True),dict(errors=1),dict(complete=False)):
            history=replay(150,**state)
            c,old=history['cycles']
            self.assertEqual([x['estimated_total'] for x in (c,old)],[200000,100000])
            self.assertEqual((c['estimate_as_of'],c['used'],c['remaining']),(START+100,120000,60))
            self.assertFalse(c['complete'] or c['eligible'] or c['segments'])
            self.assertIsNone(c['change']);self.assertIsNone(history['anomaly'])
            self.assertIsNone(visible_quota_change(dict(quota_history=history),
                [dict(name='一周',plan='plus',resetsAt=EA,remaining=60)],now=START+150))
        normal=replay(170)
        self.assertNotIn('estimate_as_of',normal['cycles'][0])
        self.assertEqual(normal['anomaly']['change'],100)

    def test_changed_evidence_drops_only_affected_estimate_and_logout_clears_all(self):
        replay=self.verified_history()
        self.db.execute("""UPDATE quota_workload_events SET speed=''
            WHERE fingerprint IN (SELECT fingerprint FROM usage WHERE stamp>?)""",(START,))
        c,old=replay(110,errors=1)['cycles']
        self.assertIsNone(c['estimated_total'])
        self.assertEqual(old['estimate_as_of'],START+100)
        self.assertEqual(replay(120,key='',pending=True)['cycles'],[])
        for item in replay(140,pending=True)['cycles']:
            self.assertIsNone(item['estimated_total'])
            self.assertNotIn('estimate_as_of',item)

    def test_held_estimates_do_not_follow_account_or_cycle_changes(self):
        replay=self.verified_history()
        replay(120,[(B,anchor(EB,90,110))],key=B,pending=True)
        self.assertFalse(any(c.get('estimate_as_of') for c in replay(125,pending=True)['cycles']))
        replay(130)
        c=replay(150,[(A,anchor(EA,99,140))],pending=True)['cycles'][0]
        self.assertTrue(c['rise_pending'])
        self.assertIsNone(c['estimated_total'])

    def test_held_live_estimate_expires_but_verified_closed_cycle_does_not(self):
        replay=self.verified_history()
        self.add(995,1000,EA,69)
        c,old=replay(1010,pending=True)['cycles']
        self.assertTrue(c['fresh'])
        self.assertIsNone(c['estimated_total'])
        self.assertEqual(old['estimate_as_of'],START+100)

    def test_unknown_live_snapshot_same_window_cannot_change_known_balance(self):
        self.add(5,1000,EA,60)
        self.snapshot([(A,anchor(EA,70))])
        h,_=self.snapshot([('',anchor(EA,100,12)),(A,anchor(EA,59,25))])
        self.assertEqual(h['cycles'][0]['drop'],11)
        self.assertFalse(h['cycles'][0]['corrected'])
        self.assertEqual(len(h['cycles']),1)

    def test_legacy_recovery_is_reversible_and_never_uses_old_mixed_cache(self):
        self.db.execute("INSERT INTO quota_cycle_snapshots VALUES('old','{}')")
        for ix,end in enumerate((EA,EB,EC,EA)):
            self.add(10+ix*10,(ix+1)*100,end,90-ix*5,legacy=True)
        a=(A,anchor(EA+5,75,60))
        before=list(self.db.execute('SELECT * FROM quota_observations'))
        h,w=self.snapshot([a])
        self.assertEqual(w['used'],500)
        self.assertEqual(sum(h['unassigned'].values()),500)
        h,_=self.snapshot([(B,anchor(EB,85,65)),(C,anchor(EC,80,70)),a])
        self.assertEqual(sorted(r['cycles'][0]['used'] for r in h['accounts']),[200,300,500])
        self.assertEqual(h['unassigned'],{})
        self.assertEqual(before,list(self.db.execute('SELECT * FROM quota_observations')))
        self.assertEqual(list(self.db.execute('SELECT * FROM quota_cycle_snapshots')),[('old','{}')])
        self.assertNotIn(A,json.dumps(h))

    def test_shared_deadline_later_discovered_revokes_attribution(self):
        self.add(10,100,EA,75)
        a=(A,anchor(EA,80))
        h,w=self.snapshot([a])
        self.assertEqual(h['cycles'][0]['used'],100)
        h,w=self.snapshot([a,(B,anchor(EA,30,30))])
        self.assertEqual(sum(h['unassigned'].values()),100)
        self.assertTrue(h['conflict'])
        self.assertTrue(all(v['cycles'][0]['used']==0 for v in h['accounts']))
        self.assertIsNone(h['anomaly'])
        self.assertIsNone(w['estimated_total'])
        self.assertIsNone(visible_quota_change(dict(quota_history=h),[dict(name='一周',remaining=30,plan='plus',resetsAt=EA)],now=START+100))

    def test_exact_timestamp_collision_legacy_is_not_guessed_but_fingerprints_are_safe(self):
        pairs=[(A,anchor(EA,95)),(B,anchor(EB,85,5))]
        self.add(20,150,EA,80,legacy=True)
        self.add(20,250,EB,70,legacy=True)
        h,_=self.snapshot(pairs)
        self.assertEqual(sum(h['unassigned'].values()),400)
        self.add(40,350,EA,70)
        self.add(40,450,EB,60)
        h,_=self.snapshot(pairs)
        self.assertEqual(sum(h['unassigned'].values()),400)
        self.assertEqual(sorted(a['cycles'][0]['used'] for a in h['accounts']),[350,450])

    def test_different_plans_can_disambiguate_and_return_without_reset(self):
        pairs=[(A,anchor(EA,96,0,'team')),(B,anchor(EA,80,20)),(A,anchor(EA,96,50,'team'))]
        self.add(10,100,EA,96,'team')
        self.add(40,200,EA,75)
        h,w=self.snapshot(pairs)
        self.assertEqual(len(h['cycles']),1)
        self.assertEqual(w['used'],100)
        self.assertNotEqual(h['cycles'][0]['kind'],'changed')
        self.assertFalse(h['conflict'])
        self.assertEqual(h['accounts'][1]['cycles'][0]['used'],200)

    def test_same_time_and_deadline_with_incompatible_plans_cannot_duplicate_legacy_tokens(self):
        self.add(15,1000,EA,75,'team',legacy=True)
        store(self.db,START+15,EA,65,plan='plus')
        h,_=self.snapshot([(A,anchor(EA,85,0,'team')),(B,anchor(EA,75,1,'plus'))])
        self.assertEqual(sum(r['cycles'][0]['used'] for r in h['accounts']),0)
        self.assertEqual(sum(h['unassigned'].values()),1000)

    def test_unidentified_does_not_borrow_active_or_compare(self):
        self.add(10,100,EA,70)
        h,w=self.snapshot([],key='')
        self.assertIsNone(h['active'])
        self.assertEqual(h['cycles'],[])
        self.assertIsNone(w)
        self.assertEqual(sum(h['unassigned'].values()),100)
        self.snapshot([(A,anchor(EA,60,30))])
        h,w=self.snapshot([],key='')
        self.assertEqual(h['cycles'],[])
        self.assertEqual(len(h['accounts']),1)
        self.assertIsNone(h['anomaly'])

    def test_missing_window_not_counted_and_blocks_estimate(self):
        self.add(10,50,None)
        self.add(30,200,EA,70)
        h,w=self.snapshot([(A,anchor(EA,85)),(A,anchor(EA,70,35))])
        c=h['cycles'][0]
        self.assertTrue(c['unassigned'])
        self.assertFalse(c['complete'])
        self.assertEqual(c['used'],200)
        self.assertEqual(sum(h['unassigned'].values()),50)
        self.assertIsNone(c['estimated_total'])
        self.assertIsNone(w['estimated_total'])

    def test_capacity_skips_only_affected_span_without_assigning_or_comparing(self):
        self.add(10,100,EA,95)
        self.add(15,931,None)
        self.add(20,800,EA,90)
        self.add(30,200,EA,85)
        self.add(40,150,EA,80)
        pairs=[(A,anchor(EA,100)),(A,anchor(EA,80,45))]
        h,w=self.snapshot(pairs)
        c=h['cycles'][0]
        self.assertEqual((c['used'],sum(h['unassigned'].values())),(1250,931))
        self.assertEqual([s['tokens'] for s in c['segments']],[100,200,150])
        self.assertEqual((c['estimated_total'],c['estimate_low'],c['estimate_high']),(3000,2500,3750))
        self.assertEqual(c['segment_drop'],15)
        self.assertTrue(c['unassigned'])
        self.assertFalse(c['complete'] or c['eligible'] or c['recent_reference_totals'])
        self.assertIsNone(c['reference_total'])
        self.assertIsNone(c['change'])
        self.assertIsNone(c['reference_change'])
        self.assertIsNone(w['estimated_total'])
        self.assertIsNone(h['anomaly'])
        windows=[dict(name='一周',plan='plus',resetsAt=EA,remaining=80)]
        self.assertIsNone(visible_quota_change(dict(quota_history=h),windows,START+100))

    def test_uncertain_endpoint_is_never_reused_and_global_blocks_still_apply(self):
        from quota_history import partition, summarize_cycles
        for i in range(1,5):self.add(i*10,i*100,EA,100-i*5)
        self.snapshot([(A,anchor(EA,100)),(A,anchor(EA,80,45))])
        samples=[(START+i*10,EA,100-i*5,'live','plus',None,'') for i in range(5)]
        period=partition(samples)[0]
        def replay(gap,now=100,complete=True,pending=False,**flags):
            return summarize_cycles(self.db,START+now,complete,pending,segmented=True,
                periods=[dict(period,**flags)],gaps=[START+gap],owner=1)[0]
        self.assertEqual([s['tokens'] for s in replay(20)['segments']],[100,400])
        self.assertEqual([s['tokens'] for s in replay(45)['segments']],[100,200,300,400])
        for flags in (dict(complete=False),dict(pending=True),dict(corrected=True),
                      dict(rise_candidate=True),dict(now=1000)):
            with self.subTest(flags=flags):
                self.assertIsNone(replay(20,**flags)['estimated_total'])

    def test_upgrade_with_an_intervening_account_and_two_early_refills(self):
        first=START+WEEK+3600
        second=first+3600
        self.add(10,100,EA,47)
        self.add(30,200,EB,67)
        self.add(50,300,EA,95,'prolite')
        self.add(80,400,EA,55,'prolite')
        self.add(3610,500,first,98,'prolite')
        self.add(3800,600,first,50,'prolite')
        self.add(7210,700,second,97,'prolite')
        readings=[(A,anchor(EA,53)),(B,anchor(EB,71,20)),(A,anchor(EA,95,60,'prolite')),
                  (A,anchor(first,100,3600,'prolite')),(A,anchor(second,100,7200,'prolite'))]
        history,week=self.snapshot(readings,now=7250)
        cycles=history['cycles']
        self.assertEqual([(c['kind'],c['used']) for c in cycles],
                         [('extra',700),('extra',1100),('changed',700),('inferred',100)])
        self.assertEqual(cycles[2]['previous_plan'],'plus')
        self.assertEqual(cycles[2]['start'],START+50)
        self.assertEqual(cycles[3]['end'],cycles[2]['start'])
        self.assertEqual(history['accounts'][1]['cycles'][0]['used'],200)
        self.assertFalse(history['unassigned'])
        self.assertFalse(history['anomaly'])
        self.assertEqual(self.snapshot(readings,now=7250)[0],history)

    def test_natural_reset_and_new_period_after_switch(self):
        self.add(10,100,EA,60)
        self.add(30,400,EB,80)
        boundary=EA-START
        self.add(boundary,300,EA+WEEK,98)
        h,_=self.snapshot([(A,anchor(EA,83)),(B,anchor(EB,90,20)),
                            (A,anchor(EA+WEEK,98,boundary+5))],now=boundary+10)
        self.assertEqual([c['used'] for c in h['cycles']],[300,100])
        self.assertEqual(h['cycles'][0]['kind'],'natural')
        self.assertEqual(h['accounts'][1]['cycles'][0]['used'],400)
        self.assertFalse(h['unassigned'])

    def test_incremental_index_restart_preserves_global_totals(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home=Path(tmp.name)
        (home/'sessions').mkdir()
        path=home/'sessions'/'rollout-test.jsonl'
        rows=[event(10,100,EA,85),event(20,300,EB,70),event(30,600,EA,80)]
        path.write_text(''.join(json.dumps(r)+'\n' for r in rows),encoding='utf-8')
        index=TokenUsageIndex(home/'usage.sqlite3',home)
        a0=anchor(EA,90)
        a1=anchor(EA,80,35)
        b0=anchor(EB,90,15)
        first=index.poll(now=START+40,account=A,cycle=a1,quota_readings=[(A,a0),(B,b0)])
        self.assertEqual(first['all_total'],600)
        self.assertEqual(first['report']['all_total'],600)
        self.assertEqual(first['week_cycle']['used'],400)
        self.assertEqual(first['quota_history']['cycles'][0]['used'],400)
        with path.open('a',encoding='utf-8') as f:f.write(json.dumps(event(50,1000,EB,45))+'\n')
        restart=TokenUsageIndex(home/'usage.sqlite3',home)
        second=restart.poll(now=START+70,account=B,cycle=anchor(EB,45,65))
        self.assertEqual(second['all_total'],1000)
        self.assertEqual(second['week_cycle']['used'],600)
        self.assertEqual(second['quota_history']['cycles'][0]['used'],600)
        self.assertEqual(second['quota_history']['accounts'][1]['cycles'][0]['used'],400)
        self.assertFalse(second['quota_history']['unassigned'])
        unknown=restart.poll(now=START+80)
        self.assertEqual(unknown['quota_history']['cycles'],[])
        self.assertEqual(unknown['all_total'],1000)

    def test_closed_prefix_reused_and_invalidated_by_late_windows_and_usage(self):
        from quota_ledger import watch_prefix
        now=START+4*WEEK
        self.add(15,100,EA,80)
        self.add(30,200,EA,70)
        late=self.add(33,300,None)
        pairs=[(A,anchor(EA,90)),(A,anchor(EA,70,50))]
        cache={}
        def replay():
            day=datetime.fromtimestamp(START).date().isoformat()
            return account_snapshot(self.db,A,None,now,True,READY,{day:self.total},
                                    cache=cache,midnight=now-3600)[0]
        self.snapshot(pairs)
        before=replay()
        self.assertTrue(cache)
        watch_prefix(self.db,now-3600)
        with patch('quota_history.token_span',side_effect=AssertionError):
            self.assertEqual(replay(),before)
        self.assertEqual(sum(before['unassigned'].values()),300)
        record_line(self.db,json.dumps(event(33,600,EA,70)).encode())
        self.assertEqual(self.db.execute('select changed from quota_prefix_dirty').fetchone()[0],1)
        new=replay()
        self.assertEqual(new['cycles'][0]['used'],600)
        self.assertNotIn('unassigned',new['cycles'][0])
        self.assertFalse(new['unassigned'])
        self.db.execute('UPDATE quota_prefix_dirty SET changed=0')
        self.db.execute("UPDATE quota_workload_events SET effort='low' WHERE fingerprint=?",(late,))
        self.assertEqual(self.db.execute('select changed from quota_prefix_dirty').fetchone()[0],1)

    def test_new_account_cannot_inherit_older_red_or_reference_badge(self):
        from quota_history import visible_anomaly
        warning=dict(comparison_version=1,change=20,plan='plus',reset_at=EA,through=START+10,remaining=50)
        w=[dict(name='一周',remaining=50,resetsAt=EA,plan='plus')]
        for tags in (dict(active=None),dict(active=1,conflict=True)):
            snapshot=dict(quota_history=dict(anomaly=warning,**tags))
            self.assertIsNone(visible_anomaly(snapshot,w,now=START+50))
            self.assertIsNone(visible_quota_change(snapshot,w,now=START+50))

    def test_extra_reset_is_retained_and_not_treated_as_an_account_switch(self):
        self.add(12,150,EA,20)
        self.add(23,300,EB,70)
        replacement=START+WEEK+40
        new=anchor(replacement,100,40)
        new.update(start=START+40,start_source='detected',reset_kind='extra')
        self.add(50,350,replacement,93)
        h,_=self.snapshot([(A,anchor(EA,40)),(B,anchor(EB,90,20)),(A,new),(A,anchor(replacement,93,55))])
        self.assertEqual([r['used'] for r in h['cycles']],[350,150])
        self.assertEqual(h['cycles'][0]['kind'],'extra')
        self.assertEqual(h['accounts'][1]['cycles'][0]['used'],300)


if __name__=='__main__':unittest.main()
