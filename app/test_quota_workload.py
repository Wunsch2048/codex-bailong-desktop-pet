import copy,io,json,sqlite3,unittest
from types import SimpleNamespace
from pathlib import Path
from datetime import datetime,timezone
from token_analytics import migrate,scan_file
import quota_workload as w
from quota_history import WEEK,store,summarize_cycles,anomaly,snapshot,visible_anomaly


class MemoryLog:
    stem='quota-workload'
    def __init__(self):self.raw=b''
    def append(self,o):self.raw+=json.dumps(o).encode()+b'\n'
    def stat(self):return SimpleNamespace(st_size=len(self.raw))
    def resolve(self):return Path('quota-workload.jsonl').absolute()
    def open(self,*args):return io.BytesIO(self.raw)


class WorkloadTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.db.execute('CREATE TABLE files(path TEXT PRIMARY KEY,offset INTEGER,highwater INTEGER)')
        self.db.execute('CREATE TABLE usage(fingerprint TEXT PRIMARY KEY,stamp REAL,tokens INTEGER)')
        migrate(self.db);__import__('quota_history').migrate(self.db)
        self.log=MemoryLog();self.index=SimpleNamespace(format_known={});self.start=1800000000
    def tearDown(self):self.db.close()
    def event(self,t,a,b,c):
        return dict(timestamp=datetime.fromtimestamp(self.start+t,timezone.utc).isoformat(),type='event_msg',payload=dict(type='token_count',info=dict(total_token_usage=dict(input_tokens=a,output_tokens=b,cached_input_tokens=c,total_tokens=a+b))))
    def context(self,speed='standard',effort='medium',model='sol'):
        self.log.append(dict(type='turn_context',payload=dict(model=model,service_tier=speed,effort=effort)))
    def scan(self):scan_file(self.index,self.db,self.log,lambda:False)
    def profile(self):return w.profile(self.db,self.start,self.start+1000)
    def cycle(self,start,sol,astra,drop,cache=0,speed='standard'):
        for t,r in [(1,100),(100,100-drop/2),(200,100-drop)]:store(self.db,start+t,start+WEEK,r,plan='pro')
        for model,n in [('sol',sol),('astra',astra)]:
            if not n:continue
            key=str(start)+model;a=int(n*.8);b=n-a
            self.db.execute('INSERT INTO usage VALUES(?,?,?,?,?,?,?,?)',(key,start+50,n,'session',model,a,b,1))
            w.store(self.db,key,model,n,round(a*cache),dict(speed=speed,effort='medium'))
    def test_existing_scanner_collects_context_cache_and_restores_after_restart(self):
        self.context();self.log.append(self.event(10,80,20,40));self.scan()
        self.index=SimpleNamespace(format_known={});self.log.append(self.event(20,160,40,80));self.scan()
        p=self.profile();self.assertTrue(p['complete']);self.assertEqual(p['models']['sol']['cached'],80);self.assertEqual(p['tokens'],200)
        self.scan();self.assertEqual(self.profile(),p)
    def test_old_cursor_first_cache_delta_unknown_then_recovers_without_reread(self):
        self.context();self.log.append(self.event(10,80,20,40));self.scan()
        self.db.execute('DELETE FROM quota_workload_files');self.db.execute('DELETE FROM quota_workload_events')
        before=self.db.execute('SELECT offset FROM files').fetchone()[0]
        self.context();self.log.append(self.event(20,160,40,80));self.scan()
        self.assertIsNone(self.db.execute('SELECT cached FROM quota_workload_events').fetchone()[0])
        self.log.append(self.event(30,240,60,120));self.scan()
        recent=w.profile(self.db,self.start+20,self.start+30)
        self.assertTrue(recent['complete']);self.assertEqual(recent['models']['sol']['cached'],40)
        self.assertGreater(self.db.execute('SELECT offset FROM files').fetchone()[0],before)
    def test_missing_speed_stays_unknown_and_does_not_inherit_last_turn(self):
        self.context('priority');self.log.append(self.event(10,80,20,40))
        self.log.append(dict(type='turn_context',payload=dict(model='sol',effort='medium')))
        self.log.append(self.event(20,160,40,80));self.scan()
        self.assertFalse(self.profile()['complete'])
        self.assertEqual(self.db.execute('SELECT speed FROM quota_workload_events ORDER BY rowid DESC').fetchone()[0],'')
    def test_cache_rollback_or_missing_never_becomes_zero(self):
        self.context();self.log.append(self.event(10,80,20,40));self.log.append(self.event(20,160,40,10));self.scan()
        self.assertFalse(self.profile()['complete']);self.assertIsNone(self.db.execute('SELECT cached FROM quota_workload_events ORDER BY rowid DESC').fetchone()[0])
    def test_conflicting_duplicate_is_not_silently_relabelled(self):
        w.store(self.db,'a','sol',100,40,dict(speed='standard',effort='medium'))
        w.store(self.db,'a','sol',100,40,dict(speed='priority',effort='medium'))
        w.store(self.db,'a','sol',100,40,dict(speed='standard',effort='medium'))
        self.assertEqual(self.db.execute('SELECT tokens FROM quota_workload_events').fetchone()[0],-1)
    def test_constant_capacity_model_mix_counterexample_no_longer_warns(self):
        self.cycle(self.start,950,50,30);self.cycle(self.start+WEEK,850,150,40)
        now=self.start+WEEK+201;rows=summarize_cycles(self.db,now)
        self.assertIsNotNone(rows[0]['estimated_total']);self.assertIsNone(rows[0]['change'])
        self.assertIn('模型使用结构',rows[0]['comparison_block']);self.assertIsNone(anomaly(rows,now))
        self.assertEqual(rows[0]['reference_change'],-25)
    def test_missing_speed_allows_reference_but_never_strict_change_or_alert(self):
        self.cycle(self.start,1000,0,40);self.cycle(self.start+WEEK,500,0,40)
        self.db.execute("UPDATE quota_workload_events SET speed=''")
        now=self.start+WEEK+201;rows=summarize_cycles(self.db,now)
        self.assertEqual(rows[0]['reference_change'],-50)
        self.assertIsNone(rows[0]['change']);self.assertIsNone(anomaly(rows,now))
        self.assertIn('速度档位',rows[0]['comparison_block'])
        self.assertFalse(rows[0]['workload']['complete'])
    def test_identical_conditions_can_still_warn_both_directions(self):
        for amounts,expected in [((1000,500),-50),((500,1000),100)]:
            self.db.execute('DELETE FROM usage');self.db.execute('DELETE FROM quota_observations');self.db.execute('DELETE FROM quota_workload_events')
            self.cycle(self.start,amounts[0],0,40);self.cycle(self.start+WEEK,amounts[1],0,40)
            now=self.start+WEEK+201;rows=summarize_cycles(self.db,now)
            self.assertEqual(anomaly(rows,now)['change'],expected)
    def test_cache_speed_effort_and_minor_expensive_model_changes_are_gated(self):
        self.cycle(self.start,1000,0,40);self.cycle(self.start+WEEK,500,0,40)
        rows=summarize_cycles(self.db,self.start+WEEK+201);a,b=rows
        for change,expected in [('cache','缓存'),('speed','档位'),('effort','档位'),('newmodel','模型')]:
            p=copy.deepcopy(a);v=p['workload']
            if change=='cache':v['models']['sol']['cached']=v['models']['sol']['input']*.5
            elif change=='newmodel':
                v['models']['sol']['tokens']-=1;v['models']['sol']['input']-=1
                v['models']['astra']=dict(tokens=1,input=1,output=0,cached=0)
                key=next(iter(v['settings']));v['settings'][key]-=1
                v['settings'][json.dumps(['astra','standard','medium'],separators=(',',':'))]=1
            else:
                key=next(iter(v['settings']));parts=json.loads(key);parts[1 if change=='speed' else 2]='priority' if change=='speed' else 'high'
                v['settings']={json.dumps(parts,separators=(',',':')):v['settings'][key]}
            self.assertIn(expected,w.mismatch(p,b))
    def test_missing_historical_metadata_keeps_facts_and_blocks_cached_alert(self):
        self.cycle(self.start,1000,0,40);self.cycle(self.start+WEEK,500,0,40)
        now=self.start+WEEK+201;rows=summarize_cycles(self.db,now);old=rows[1]
        self.db.execute('DELETE FROM quota_workload_events WHERE fingerprint LIKE ?',(str(self.start)+'%',))
        old.pop('workload');old['change']=-25
        self.db.execute('INSERT INTO quota_cycle_snapshots VALUES(?,?)',(old['id'],json.dumps(old)))
        result=snapshot(self.db,None,now,False,dict(pending=False,errors=1))
        self.assertEqual(result['cycles'][1]['estimated_total'],old['estimated_total'])
        self.assertIsNone(result['cycles'][0]['change']);self.assertIsNone(result['anomaly'])
        fresh=summarize_cycles(self.db,now)
        self.assertIn('条件记录不完整',fresh[0]['comparison_block'])
        legacy=dict(change=-25,through=now)
        self.assertIsNone(visible_anomaly(dict(quota_history=dict(anomaly=legacy)),[],now))
    def test_schema_upgrade_does_not_reset_original_cursors(self):
        self.context();self.log.append(self.event(10,80,20,40));self.scan()
        before=self.db.execute('SELECT * FROM files').fetchall();values=self.db.execute('SELECT * FROM usage').fetchall()
        migrate(self.db);self.assertEqual(before,self.db.execute('SELECT * FROM files').fetchall());self.assertEqual(values,self.db.execute('SELECT * FROM usage').fetchall())
    def test_malformed_cached_workload_blocks_instead_of_crashing_or_warning(self):
        self.cycle(self.start,1000,0,40);self.cycle(self.start+WEEK,500,0,40)
        rows=summarize_cycles(self.db,self.start+WEEK+201)
        for invalid in [None,['corrupt'],dict(version=1,complete=True,tokens=100),dict(version=1,complete=True,tokens=float('nan'),models={},settings={})]:
            changed=copy.deepcopy(rows);changed[0]['workload']=invalid
            self.assertTrue(w.mismatch(*changed));self.assertIsNone(anomaly(changed,self.start+WEEK+201))
    def test_model_override_cannot_keep_the_previous_models_speed_or_effort(self):
        self.context('priority','high');event=self.event(10,80,20,40);event['payload']['model']='astra'
        self.log.append(event);self.scan();p=self.profile()
        self.assertFalse(p['complete']);self.assertEqual(set(p['models']),{'astra'})
    def test_explicit_event_tier_can_supply_missing_turn_context_metadata(self):
        self.context(None,None);event=self.event(10,80,20,40)
        event['payload']['info'].update(service_tier='priority',reasoning_effort='high')
        self.log.append(event);self.scan();self.assertTrue(self.profile()['complete'])
    def test_unsupported_or_swapped_context_labels_remain_unknown(self):
        self.context('high','priority');self.log.append(self.event(10,80,20,40));self.scan()
        self.assertFalse(self.profile()['complete'])
        self.assertEqual(self.db.execute('SELECT speed,effort FROM quota_workload_events').fetchone(),('',''))

    def test_explicit_persistent_effort_and_turn_without_context(self):
        self.log.append(dict(type='event_msg',timestamp=self.event(1,0,0,0)['timestamp'],
                             payload=dict(type='task_started',turn_id='first')))
        self.context('standard','persistent')
        self.log.append(self.event(10,80,20,40));self.scan()
        self.assertTrue(self.profile()['complete'])
        self.assertEqual(self.profile()['settings'],{'["sol","standard","persistent"]':100})
        self.log.append(dict(type='event_msg',timestamp=self.event(11,0,0,0)['timestamp'],
                             payload=dict(type='task_started',turn_id='second')))
        self.log.append(self.event(20,160,40,80));self.scan()
        self.assertFalse(self.profile()['complete'])
        self.assertEqual(self.profile()['missing'],['推理档位','速度档位'])

    def test_persistent_must_not_match_another_effort(self):
        self.context('standard','persistent');self.log.append(self.event(10,80,20,40));self.scan()
        profile=self.profile()
        self.assertFalse(w.mismatch(dict(workload=profile),dict(workload=profile)))
        other=dict(profile,settings={'["sol","standard","high"]':100})
        self.assertIn('档位',w.mismatch(dict(workload=profile),dict(workload=other)))

    def segmented_cycle(self,start,rows):
        store(self.db,start+1,start+WEEK,100,plan='pro')
        for i,(model,tokens) in enumerate(rows,1):
            stamp=start+i*100
            store(self.db,stamp,start+WEEK,100-i*10,plan='pro')
            key=f'{start}:{i}'
            inputs=tokens*4//5
            self.db.execute('INSERT INTO usage VALUES(?,?,?,?,?,?,?,?)',
                (key,stamp-2,tokens,'fixture',model,inputs,tokens-inputs,1))
            w.store(self.db,key,model,tokens,inputs//2,dict(speed='standard',effort='medium'))

    def test_segment_matching_can_compare_weeks_with_different_overall_model_mix(self):
        from quota_history import visible_quota_change
        old=[('sol',1000)]*3+[('astra',1000)]*2
        current=[('sol',600)]*3+[('terra',1000)]*2
        self.segmented_cycle(self.start,old)
        self.segmented_cycle(self.start+WEEK,current)
        now=self.start+WEEK+501
        self.assertIsNone(anomaly(summarize_cycles(self.db,now),now))
        result=snapshot(self.db,None,now,True,dict(pending=False,errors=0))
        a,b=result['cycles']
        self.assertEqual(a['segment_comparison']['pairs'],3)
        self.assertEqual(result['anomaly']['change'],-40)
        week=dict(name='一周',plan='pro',remaining=50,resetsAt=a['reset_at'])
        hint=visible_quota_change(dict(quota_history=result),[week],now)
        self.assertIn('3 对相近片段',hint['hover_note'])
        self.assertIn('本轮估算',hint['hover_note'])
        self.assertEqual(hint['comparison_version'],2)

    def test_segment_comparison_does_not_alert_on_conflicting_directions(self):
        from quota_history import visible_quota_change
        self.segmented_cycle(self.start,[('sol',1000)]*4)
        self.segmented_cycle(self.start+WEEK,[('sol',600)]*3+[('sol',1500)])
        early=self.start+WEEK+301
        self.assertEqual(anomaly(summarize_cycles(self.db,early,segmented=True),early)['change'],-40)
        now=self.start+WEEK+401
        result=snapshot(self.db,None,now,True,dict(pending=False,errors=0))
        current=result['cycles'][0]
        self.assertEqual(current['segment_comparison']['pairs'],4)
        self.assertIsNone(result['anomaly'])
        week=dict(name='一周',plan='pro',remaining=60,resetsAt=current['reset_at'])
        hint=visible_quota_change(dict(quota_history=result),[week],now)
        self.assertEqual(hint['kind'],'reference')
        self.assertIn('方向不一致',hint['hover_note'])

    def test_large_observation_gap_cannot_supply_a_segment(self):
        from quota_history import quota_segments
        self.segmented_cycle(self.start,[('sol',1000)]*3)
        samples=[(self.start+1,0,100),(self.start+100,0,90),(self.start+100+7*3600,0,70)]
        segments=quota_segments(self.db,dict(samples=samples))
        self.assertEqual(len(segments),1)
        self.assertEqual(segments[0]['drop'],10)

    def test_one_point_rebounds_do_not_recount_drop_or_exclude_usage(self):
        self.segmented_cycle(self.start,[('sol',1000)]*3)
        deadline=self.start+WEEK
        for offset,remaining in ((110,91),(120,90),(210,81),(220,80)):
            store(self.db,self.start+offset,deadline,remaining,plan='pro')
        self.db.execute('INSERT INTO usage VALUES(?,?,?,?,?,?,?,?)',
                        ('before-rebound',self.start+105,100,'fixture','sol',80,20,1))

        current=summarize_cycles(self.db,self.start+301,segmented=True)[0]
        self.assertEqual([s['drop'] for s in current['segments']],[10,10,10])
        self.assertEqual([s['start']-self.start for s in current['segments']],[1,100,200])
        self.assertEqual(current['segment_drop'],30)
        self.assertEqual(current['estimated_total'],10000)
        self.assertEqual(sum(s['tokens'] for s in current['segments']),current['used'])

        # Existing closed-cycle snapshots are replaced when the index is ready.
        store(self.db,deadline+1,deadline+WEEK,100,plan='pro')
        stale=dict(current,estimated_total=9091,segment_drop=32)
        self.db.execute('INSERT INTO quota_cycle_snapshots VALUES(?,?)',(current['id'],json.dumps(stale)))
        final=snapshot(self.db,None,deadline+2,True,dict(pending=False,errors=0))['cycles'][1]
        saved=json.loads(self.db.execute('SELECT record FROM quota_cycle_snapshots WHERE id=?',(current['id'],)).fetchone()[0])
        self.assertEqual((final['estimated_total'],saved['segment_drop'],saved['used']),(10000,30,3100))

    def test_gap_restarts_sampling_without_reclaiming_one_point(self):
        from quota_history import quota_segments
        self.segmented_cycle(self.start,[('sol',1000)]*2)
        resumed=self.start+7*3600
        self.db.execute('INSERT INTO usage VALUES(?,?,?,?,?,?,?,?)',
                        ('after-gap',resumed+10,500,'fixture','sol',400,100,1))
        samples=[(self.start+1,0,100),(self.start+100,0,90),(resumed,0,91),(resumed+20,0,85)]
        first,second=quota_segments(self.db,dict(samples=samples))
        self.assertEqual(first['drop'],10)
        self.assertEqual((second['start'],second['drop'],second['tokens']),(resumed,5,500))

    def test_stable_segment_totals_keep_yellow_reference_when_speed_is_unknown(self):
        from quota_history import visible_quota_change
        self.segmented_cycle(self.start,[('sol',1000)]*3)
        self.segmented_cycle(self.start+WEEK,[('sol',800)]*3)
        self.db.execute("UPDATE quota_workload_events SET speed=''")
        now=self.start+WEEK+301
        result=snapshot(self.db,None,now,True,dict(pending=False,errors=0))
        current=result['cycles'][0]
        week=dict(name='一周',plan='pro',remaining=70,resetsAt=current['reset_at'])
        hint=visible_quota_change(dict(quota_history=result),[week],now)
        self.assertEqual((hint['kind'],hint['change']),('reference',-20))
        self.assertIn('档位记录',hint['hover_note'])
        self.assertIn('各自用法',hint['hover_note'])
        self.assertIsNone(result['anomaly'])

    def test_first_account_period_is_not_a_permanent_sampling_wait(self):
        from quota_history import visible_quota_change
        self.segmented_cycle(self.start,[('sol',1000)]*4)
        self.db.execute("UPDATE quota_workload_events SET speed=''")
        now=self.start+401
        result=snapshot(self.db,None,now,True,dict(pending=False,errors=0))
        current=result['cycles'][0]
        result.update(active=1,recovered=[dict(recovered=True,closed=True,plan='pro')])
        week=dict(name='一周',plan='pro',remaining=60,resetsAt=current['reset_at'])
        hint=visible_quota_change(dict(quota_history=result),[week],now)
        self.assertEqual(hint['status'],'待对照')
        self.assertIn('当前账号',hint['hover_note'])
        self.assertIn('缺少速度档位记录',hint['hover_note'])
        self.assertNotIn('0/3',hint['hover_note'])
        self.assertIsNone(result['anomaly'])

    def test_both_strict_directions_require_consistent_complete_evidence(self):
        self.segmented_cycle(self.start,[('sol',1000)]*4)
        self.segmented_cycle(self.start+WEEK,[('sol',1300)]*4)
        now=self.start+WEEK+401
        self.db.execute("UPDATE quota_workload_events SET effort='persistent'")
        self.assertEqual(anomaly(summarize_cycles(self.db,now,segmented=True),now)['change'],30)
        self.db.execute("UPDATE quota_workload_events SET effort='high' WHERE fingerprint IN (SELECT fingerprint FROM usage WHERE stamp<?)",(self.start+WEEK,))
        self.assertIsNone(anomaly(summarize_cycles(self.db,now,segmented=True),now))


if __name__=='__main__':unittest.main()
