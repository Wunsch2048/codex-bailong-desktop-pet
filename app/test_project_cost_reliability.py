"""Cost invariants using isolated fixtures; no production data or subprocesses."""
import json,os,sqlite3,tempfile,time,unittest
from pathlib import Path
from datetime import datetime
from contextlib import closing
from project_cost import migrate,update,snapshot,scan

class ReliabilityTests(unittest.TestCase):
    def sliced_audits(self,limit=16384):
        import project_cost_store as store
        from unittest.mock import patch
        self.enterContext(patch.dict(store._AUDITS,clear=True))
        self.enterContext(patch.object(store,'AUDIT_SLICE_BYTES',limit))
        self.enterContext(patch.object(store,'AUDIT_BATCH_BYTES',3*limit))
        return store

    def test_idle_audit_obeys_one_shared_budget_without_triggering_a_drain(self):
        store=self.sliced_audits()
        paths=[self.write(self.lines(2000,pad=82000),str(i)+'.jsonl') for i in range(7)]
        self.load(paths)
        self.db.execute('UPDATE cost_source_active SET checked=0')
        result=update(self.db,paths,budget=2)
        self.assertFalse(result['pending'] or result['errors'])
        self.assertLessEqual(sum(v[1][0] for v in store._AUDITS.values()),store.AUDIT_BATCH_BYTES)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM cost_source_active WHERE checked=0').fetchone()[0],len(paths))
        for i in range(24):
            self.assertFalse(update(self.db,paths,budget=2)['pending'])
        self.assertFalse(store._AUDITS)
        self.assertGreater(self.db.execute('SELECT MIN(checked) FROM cost_source_active').fetchone()[0],0)

    def test_due_again_prefix_cannot_starve_later_files(self):
        from unittest.mock import patch
        store=self.sliced_audits()
        # 40 one-slice files exceed the 30 slots in a full five-minute cycle.
        # A queue of only interrupted hashes would forget all ten waiting files.
        paths=[self.write(self.lines(2000,pad=15500),f'{i:02}.jsonl') for i in range(40)]
        self.load(paths)
        self.db.execute('UPDATE cost_source_active SET checked=0')
        for i in range(25):
            with patch.object(store.time,'time',return_value=self.now+i*30):
                result=update(self.db,paths,budget=2)
            self.assertFalse(result['pending'] or result['errors'])
            if not self.db.execute('SELECT 1 FROM cost_source_active WHERE checked=0').fetchone():break
        self.assertGreater(self.db.execute('SELECT min(checked) FROM cost_source_active').fetchone()[0],0)

    def test_audit_does_not_postpone_warm_appends_or_restart_from_zero(self):
        store=self.sliced_audits()
        p=self.write(self.lines(2000,pad=82000))
        self.load([p])
        self.db.execute('UPDATE cost_source_active SET checked=0')
        for i in range(1,8):
            with p.open('a',encoding='utf8') as f:f.write(self.event(2000+1000*i))
            result=self.load([p])
            self.assertFalse(result['pending'] or result['errors'])
            self.assertEqual(self.total(result),2000+1000*i)
            if i<6:self.assertEqual(store._AUDITS[str(p)][1][0],i*16384)
        self.assertFalse(store._AUDITS)
        self.assertGreater(self.db.execute('SELECT checked FROM cost_source_active').fetchone()[0],0)

    def test_hidden_middle_rewrite_eventually_rebuilds_and_visible_rewrite_preempts(self):
        store=self.sliced_audits()
        def middle(n):
            head,event=self.lines(n).split('\n',1)
            return head+'\n'+' '*34000+'\n'+event+' '*34000+'\n'
        p=self.write(middle(2000));self.load([p]);s=p.stat()
        self.db.execute('UPDATE cost_source_active SET checked=0')
        self.write(middle(3000));os.utime(p,ns=(s.st_atime_ns,s.st_mtime_ns))
        self.assertEqual(self.total(self.load([p])),2000)
        for i in range(5):result=self.load([p])
        self.assertEqual(self.total(result),3000)
        self.db.execute('UPDATE cost_source_active SET checked=0')
        self.load([p]);self.assertTrue(store._AUDITS)
        self.write(middle(4000));os.utime(p,ns=(s.st_atime_ns,s.st_mtime_ns+2_000_000_000))
        self.assertEqual(self.total(self.load([p])),4000)
        self.assertFalse(store._AUDITS)

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.home=Path(self.tmp.name);self.now=time.time();self.stamp=datetime.fromtimestamp(self.now-1).astimezone().isoformat()
        self.db=sqlite3.connect(self.home/'cost.sqlite');migrate(self.db)
    def tearDown(self):self.db.close();self.tmp.cleanup()
    def lines(self,total=2000,parent=False,fork=False,pad=0):
        meta=dict(id='s',cwd='D:/old',model='gpt-6.1-sol')
        if parent:meta['parent_thread_id']='parent'
        if fork:meta['forked_from_id']='parent'
        event=self.event(total)
        return json.dumps(dict(type='session_meta',timestamp=self.stamp,payload=meta))+'\n'+event+(' '*pad+'\n' if pad else '')
    def event(self,total):
        return json.dumps(dict(type='event_msg',timestamp=self.stamp,payload=dict(type='token_count',info=dict(total_token_usage=dict(total_tokens=total,input_tokens=total*8//10,cached_input_tokens=total*6//10,output_tokens=total*2//10)))))+'\n'
    def write(self,text,name='s.jsonl'):
        p=self.home/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text,encoding='utf-8');return p
    def load(self,files):
        progress=update(self.db,files,budget=3);return snapshot(self.db,self.now,progress,files,self.home)
    def total(self,data):return sum(p['tokens'] for p in data['ranges']['all'])
    def membership(self,value,name='A'):
        self.write(json.dumps({'local-projects':{'a':{'name':name,'rootPaths':['D:/old']},'b':{'name':'B','rootPaths':['D:/new','D:/old']}},'thread-project-assignments':value}),'.codex-global-state.json')
    def test_sqlite_projects_missing_from_legacy_map_stay_selected_on_repeated_reads(self):
        self.membership({})
        with closing(sqlite3.connect(self.home/'state_5.sqlite')) as meta,meta:
            meta.execute('CREATE TABLE threads(id TEXT,cwd TEXT,project_id TEXT)')
            meta.execute("INSERT INTO threads VALUES ('s','D:/old','new')")
            meta.execute('CREATE TABLE projects(id TEXT,name TEXT)')
            meta.execute("INSERT INTO projects VALUES('new','桌面项目')")
            meta.execute('CREATE TABLE project_roots(project_id TEXT,path TEXT,position INTEGER)')
            meta.executemany("INSERT INTO project_roots VALUES('new',?,?)",[('D:/other',1),('D:/shared',0)])
        p=self.write(self.lines())
        for _ in range(5):
            row,=self.load([p])['ranges']['all']
            self.assertEqual((row['id'],row['name'],row['path'],row['tokens']),('project:new','桌面项目','d:/shared',2000))
        self.membership({'s':{'projectId':None}})
        self.assertEqual(self.load([p])['ranges']['all'][0]['id'],'unassigned:')
        self.membership({'s':{'projectId':'a'}})
        self.assertEqual(self.load([p])['ranges']['all'][0]['id'],'project:a')
        self.membership({})
        self.assertEqual(self.load([p])['ranges']['all'][0]['id'],'project:new')
        with closing(sqlite3.connect(self.home/'state_5.sqlite')) as meta,meta:
            meta.execute('UPDATE threads SET project_id=NULL')
        self.assertEqual(self.load([p])['ranges']['all'][0]['id'],'d:/old')

    def test_review_uses_unique_root_turn_never_directory_or_ambiguous_evidence(self):
        self.membership({'s':{'projectId':'a'},'other':{'projectId':'b'}})
        reviews=('linked','missing','ambiguous','orphan','mixed','partial')
        with closing(sqlite3.connect(self.home/'state_5.sqlite')) as meta,meta:
            meta.execute('CREATE TABLE threads(id TEXT,cwd TEXT,source TEXT,thread_source TEXT)')
            meta.executemany("INSERT INTO threads VALUES(?,'D:/old','vscode','user')",[('s',),('other',)])
            meta.executemany("INSERT INTO threads VALUES(?,'D:/old','subagent','guardian_review')",[(s,) for s in reviews])
        with closing(sqlite3.connect(self.home/'thread_history_1.sqlite')) as history,history:
            history.execute('CREATE TABLE thread_turns(thread_id TEXT,turn_id TEXT,root_turn_id TEXT)')
            history.executemany('INSERT INTO thread_turns VALUES(?,?,?)',[
                ('s','one','one'),('s','two','two'),('other','three','three'),('s','dup','dup'),('other','dup','dup'),
                ('gone','deleted','deleted'),('linked','c1','one'),('linked','c2','two'),('ambiguous','c3','dup'),
                ('orphan','c4','deleted'),('mixed','c5','one'),('mixed','c6','three'),('partial','c7','one'),('partial','c8',None)])
        for sid in reviews:
            self.db.execute("INSERT INTO cost_events VALUES(?,?,?,'d:/old','codex-auto-review',100,80,40,20,1)",(sid,self.now-1,sid))
        p=self.write(self.lines())
        for _ in range(3):
            rows={p['id']:p for p in self.load([p])['ranges']['all']}
            self.assertEqual(set(rows),{'project:a','unassigned:'})
            self.assertEqual((rows['project:a']['sessions'],rows['project:a']['tokens'],rows['project:a']['pending_tokens']),(1,2100,100))
            self.assertEqual(rows['unassigned:']['tokens'],500)
            self.assertEqual(dict(self.db.execute('select * from cost_parent')),{'linked':'s'})
        self.membership({'s':{'projectId':'b'}})
        self.assertEqual(self.load([p])['ranges']['all'][0]['id'],'project:b')

    def test_paginated_cost_upgrade_keeps_parent_and_removes_inherited_tokens(self):
        from unittest.mock import patch
        parent=self.write(self.lines(1000),'rollout-old-s.jsonl')
        created=datetime.fromtimestamp(self.now-.5).astimezone().isoformat()
        header=dict(type='session_meta',timestamp=created,payload=dict(id='s',cwd='D:/old',model='gpt-6.1-sol',
                    history_base=dict(thread_id='s',end_byte_offset=parent.stat().st_size)))
        event=json.loads(self.event(1100));event['timestamp']=created
        event['payload']['info']['last_token_usage']=dict(total_tokens=100,input_tokens=80,output_tokens=20,cached_input_tokens=60)
        child=self.write(json.dumps(header)+'\n'+json.dumps(event)+'\n','rollout-new-s_page.jsonl')
        with patch('token_analytics.initial_delta',return_value=(1100,880,220,660)):
            self.load([parent,child])
        self.db.execute("UPDATE cost_source_active SET state=json_remove(json_set(state,'$.parser_revision',3),'$.history_base') WHERE path=?",(str(child.resolve()),))
        self.assertEqual(self.total(snapshot(self.db,self.now,{},[parent,child],self.home)),1100)
        for _ in range(2):
            self.assertEqual(self.total(self.load([parent,child])),1100)
            from project_cost_store import active_events
            rows,conflicts=active_events(self.db)
            self.assertEqual(sorted(row[5] for row in rows),[100,1000]);self.assertEqual(conflicts,0)

    def test_moves_detach_rename_and_restart_conserve_totals(self):
        p=self.write(self.lines());self.membership({'s':{'projectId':'a'}})
        with closing(sqlite3.connect(self.home/'state_5.sqlite')) as db,db:
            db.execute('CREATE TABLE threads(id TEXT,cwd TEXT,archived INTEGER)');db.execute("INSERT INTO threads VALUES('s','D:/new',0)")
        for value,expected in [({'s':{'projectId':'a'}},'project:a'),({'s':{'projectId':'b'}},'project:b'),({'s':{'projectId':None}},'unassigned:'),({'s':{'projectId':'a'}},'project:a'),({},'d:/new')]:
            self.membership(value);r=self.load([p]);self.assertEqual(self.total(r),2000);self.assertEqual(r['ranges']['all'][0]['id'],expected)
            self.db.commit();self.db.close();self.db=sqlite3.connect(self.home/'cost.sqlite')
        self.membership({'s':{'projectId':'a'}},name='改名');r=self.load([p]);self.assertEqual(r['ranges']['all'][0]['name'],'改名');self.assertEqual(self.total(r),2000)
    def test_rewrite_is_atomic_across_interruption_and_restart(self):
        p=self.write(self.lines(1000));self.assertEqual(self.total(self.load([p])),1000)
        p.write_text(self.lines(2000)+self.event(3000),encoding='utf-8');calls=[0]
        def stop():calls[0]+=1;return calls[0]>2
        self.assertTrue(scan(self.db,p,stop,time.monotonic()+3));self.assertEqual(self.total(snapshot(self.db,self.now,{'pending':True,'errors':0},[p],self.home)),1000)
        self.db.commit();self.db.close();self.db=sqlite3.connect(self.home/'cost.sqlite')
        self.assertEqual(self.total(self.load([p])),3000)
        self.assertGreater(self.db.execute('SELECT COUNT(*) FROM cost_revision_events').fetchone()[0],1)  # old revision retained, not counted
    def test_append_matches_cold_replay_without_duplicate_usage(self):
        p=self.write(self.lines(2000));self.load([p])
        with p.open('a',encoding='utf-8') as f:f.write(self.event(3000))
        current=self.load([p]);again=self.load([p]);self.assertEqual(self.total(current),3000);self.assertEqual(self.total(again),3000)
        with closing(sqlite3.connect(':memory:')) as cold:
            migrate(cold);progress=update(cold,[p],budget=3);data=snapshot(cold,self.now,progress,[p],self.home)
            self.assertEqual(current['ranges'],data['ranges'])
    def test_many_appends_grow_only_by_new_events_and_keep_confirmed_revision(self):
        p=self.write(self.lines(2000));self.load([p]);revision=self.db.execute('SELECT revision FROM cost_source_active').fetchone()[0]
        for total in range(3000,53000,1000):
            with p.open('a',encoding='utf-8') as f:f.write(self.event(total))
            self.load([p])
        self.assertEqual(self.db.execute('SELECT revision FROM cost_source_active').fetchone()[0],revision)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM cost_source_events').fetchone()[0],51)
        self.assertEqual(self.total(self.load([p])),52000)
    def test_interrupted_append_does_not_publish_delta_early_and_resumes(self):
        p=self.write(self.lines(2000));self.load([p]);revision=self.db.execute('SELECT revision FROM cost_source_active').fetchone()[0]
        with p.open('a',encoding='utf-8') as f:f.write(self.event(3000)+self.event(4000))
        calls=[0]
        def stop():calls[0]+=1;return calls[0]>1
        self.assertTrue(scan(self.db,p,stop,time.monotonic()+3))
        self.assertEqual(self.total(snapshot(self.db,self.now,{'pending':True,'errors':0},[p],self.home)),2000)
        self.db.commit();self.db.close();self.db=sqlite3.connect(self.home/'cost.sqlite')
        self.assertEqual(self.total(self.load([p])),4000)
        self.assertEqual(self.db.execute('SELECT revision FROM cost_source_active').fetchone()[0],revision)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM cost_source_events').fetchone()[0],3)
    def test_warm_append_reads_only_new_records_and_restart_verifies_prefix_once(self):
        import project_cost_store as store
        from unittest.mock import patch
        p=self.write(self.lines(2000,pad=12000));self.load([p])
        with p.open('a',encoding='utf-8') as f:f.write(self.event(3000))
        with patch.object(store,'digest',side_effect=AssertionError('warm append reread whole log')):
            self.assertEqual(self.total(self.load([p])),3000)
        store._STATES.clear();store._HASHES.clear()
        with p.open('a',encoding='utf-8') as f:f.write(self.event(4000))
        with patch.object(store,'digest',wraps=store.digest) as digest:
            self.assertEqual(self.total(self.load([p])),4000);self.assertEqual(digest.call_count,1)
        self.assertLessEqual(len(store._STATES),8)
    def test_complete_prefix_can_publish_while_writer_keeps_appending(self):
        import project_cost_store as store
        from unittest.mock import patch
        p=self.write(self.lines(2000));self.load([p])
        with p.open('a',encoding='utf-8') as f:f.write(self.event(3000))
        size=p.stat().st_size;original=store.remember;appended=[]
        def remember(*args):
            original(*args)
            if not appended:
                with p.open('a',encoding='utf-8') as f:f.write(self.event(4000))
                appended.append(True)
        with patch.object(store,'remember',side_effect=remember):data=self.load([p])
        self.assertEqual(self.total(data),3000);self.assertTrue(data['pending']);self.assertTrue(data['syncing']);self.assertFalse(data['initial_pending'])
        self.assertEqual(self.db.execute('SELECT offset FROM cost_source_active').fetchone()[0],size)
        self.assertEqual(self.total(self.load([p])),4000)

    def test_append_before_postread_fingerprint_is_not_mistaken_for_scanned_bytes(self):
        import project_cost_store as store
        from unittest.mock import patch
        p=self.write(self.lines(2000))
        original=store.fingerprint
        appended=[]
        def append_before_fingerprint(path,offset=None):
            if offset and not appended:
                with p.open('a',encoding='utf-8') as f:f.write(self.event(3000))
                appended.append(True)
            return original(path,offset)
        with patch.object(store,'fingerprint',append_before_fingerprint):first=self.load([p])
        self.assertTrue(first['pending'])
        self.assertEqual(self.total(first),2000)
        again=self.load([p])
        self.assertEqual(self.total(again),3000)
        self.assertFalse(again['pending'])

    def test_unchanged_unfinished_line_waits_without_reparsing_until_append(self):
        from unittest.mock import patch
        p=self.write(self.lines(2000)+self.event(3000).rstrip())
        first=self.load([p])
        self.assertTrue(first['waiting_tail'])
        with patch('project_cost_store.seed',side_effect=AssertionError('unchanged partial line')):
            again=self.load([p])
        self.assertTrue(again['waiting_tail'])
        self.assertEqual(self.total(again),2000)
        with p.open('a',encoding='utf-8') as f:f.write('\n')
        data=self.load([p])
        self.assertEqual(self.total(data),3000)
        self.assertFalse(data['pending'])

    def test_periodic_audit_catches_middle_rewrite_even_with_a_growing_tail(self):
        text=self.lines(2000);header,event=text.split('\n',1)
        p=self.write(header+'\n'+' '*6000+'\n'+event+' '*6000+'\n');self.load([p])
        changed=event.replace('"total_tokens": 2000','"total_tokens": 3000').replace('"input_tokens": 1600','"input_tokens": 2400').replace('"cached_input_tokens": 1200','"cached_input_tokens": 1800').replace('"output_tokens": 400','"output_tokens": 600')
        text=header+'\n'+' '*6000+'\n'+changed+' '*6000+'\n'
        p.write_text(text+' \n',encoding='utf-8')
        # Boundary sampling cannot prove arbitrary middle bytes unchanged.
        # Retain a timed full audit; do not move its deadline on every append.
        old_checked=self.db.execute('SELECT checked FROM cost_source_active').fetchone()[0]
        self.load([p]);self.assertEqual(self.db.execute('SELECT checked FROM cost_source_active').fetchone()[0],old_checked)
        self.db.execute('UPDATE cost_source_active SET checked=0')
        self.assertEqual(self.total(self.load([p])),3000)
    def test_interrupted_work_checks_its_exact_prefix_after_cache_loss(self):
        import project_cost_store as store
        header,event=self.lines(2000).split('\n',1)
        text=header+'\n'+' '*9000+'\n'+event+' '*9000+'\n'+' '*100+'\n'
        p=self.write(text);calls=[0]
        def stop():calls[0]+=1;return calls[0]>4
        self.assertTrue(scan(self.db,p,stop,time.monotonic()+3));self.db.commit()
        changed=event.replace('"total_tokens": 2000','"total_tokens": 3000')
        p.write_text(header+'\n'+' '*9000+'\n'+changed+' '*9000+'\n'+' '*100+'\n \n',encoding='utf-8')
        store._STATES.clear();store._HASHES.clear()
        self.assertEqual(self.total(self.load([p])),3000)
    def test_same_length_rewrite_and_shorter_revision_replace_totals(self):
        p=self.write(self.lines(2000));self.load([p]);size=p.stat().st_size;p.write_text(self.lines(3000),encoding='utf-8');self.assertEqual(p.stat().st_size,size)
        self.assertEqual(self.total(self.load([p])),3000)
        p.write_text(self.lines(1000,pad=1000),encoding='utf-8');self.load([p]);p.write_text(self.lines(2000),encoding='utf-8');self.assertEqual(self.total(self.load([p])),2000)
    def test_periodic_full_verification_catches_preserved_metadata_middle_edit(self):
        text=self.lines(2000);head,event=text.split('\n',1);p=self.write(head+'\n'+' '*6000+'\n'+event+' '*6000+'\n');self.load([p]);st=p.stat()
        p.write_text(p.read_text(encoding='utf-8').replace('2000','3000').replace('1600','2400').replace('1200','1800').replace('400','600'),encoding='utf-8');os.utime(p,ns=(st.st_atime_ns,st.st_mtime_ns))
        self.db.execute('UPDATE cost_source_active SET checked=0');self.assertEqual(self.total(self.load([p])),3000)
    def test_parent_only_is_not_a_history_fork(self):
        p=self.write(self.lines(2000,parent=True));r=self.load([p]);self.assertEqual(self.total(r),2000);self.assertFalse(r['limited'])
    def test_unresolved_fork_and_last_only_are_visible_not_confirmed_zero(self):
        p=self.write(self.lines(2000,fork=True));r=self.load([p]);self.assertTrue(r['limited']);self.assertEqual(r['unresolved_events'],1)
        p.write_text(json.dumps(dict(type='session_meta',timestamp=self.stamp,payload=dict(id='s',cwd='D:/old')))+'\n'+json.dumps(dict(type='event_msg',timestamp=self.stamp,payload=dict(type='token_count',info=dict(last_token_usage=dict(total_tokens=200)))))+'\n',encoding='utf-8')
        r=self.load([p]);self.assertEqual(self.total(r),0);self.assertTrue(r['limited']);self.assertEqual(r['unresolved_events'],1)
    def test_copy_archive_and_restore_do_not_change_total(self):
        p=self.write(self.lines());q=self.write(p.read_text(encoding='utf-8'),'copy.jsonl');self.assertEqual(self.total(self.load([p,q])),2000)
        archived=self.home/'archived_sessions/s.jsonl';archived.parent.mkdir();p.rename(archived)
        self.assertEqual(self.total(self.load([archived,q])),2000)
        archived.rename(p);self.assertEqual(self.total(self.load([p,q])),2000)
    def test_missing_source_retains_last_complete_snapshot_and_marks_error(self):
        p=self.write(self.lines());self.load([p]);r=self.load([self.home/'missing.jsonl']);self.assertEqual(self.total(r),2000);self.assertEqual(r['errors'],1)
    def test_empty_replacement_does_not_erase_the_last_confirmed_history(self):
        p=self.write(self.lines());self.load([p]);p.write_text('',encoding='utf-8')
        r=self.load([p]);self.assertEqual(self.total(r),2000);self.assertTrue(r['limited'])
    def test_parent_cycle_does_not_silently_merge_unrelated_sessions(self):
        p=self.write(self.lines());self.load([p]);self.db.execute("INSERT INTO cost_parent VALUES('s','other')");self.db.execute("INSERT INTO cost_parent VALUES('other','s')")
        r=self.load([p]);self.assertEqual(self.total(r),2000);self.assertTrue(r['limited']);self.assertGreater(r['parent_conflicts'],0)
    def test_legacy_cost_tables_are_retained_for_previous_program_rollback(self):
        self.db.execute("INSERT INTO cost_events VALUES('legacy',?,'s','d:/old','gpt-6.1-sol',2000,1600,1200,400,1)",(self.now-1,))
        self.db.execute("INSERT INTO cost_files VALUES('legacy-path',1,?,0)",(json.dumps({'session':'s','project':'d:/old'}),))
        before=[list(self.db.execute('SELECT * FROM '+table)) for table in ('cost_events','cost_files')]
        p=self.write(self.lines(3000));r=self.load([p]);self.assertEqual(self.total(r),3000)
        after=[list(self.db.execute('SELECT * FROM '+table)) for table in ('cost_events','cost_files')];self.assertEqual(before,after)
    def test_read_error_does_not_revoke_confirmed_membership(self):
        p=self.write(self.lines());self.membership({'s':{'projectId':'b'}});self.load([p]);self.write('{not complete','.codex-global-state.json');r=self.load([p]);self.assertEqual(r['ranges']['all'][0]['id'],'project:b')

if __name__=='__main__':unittest.main()
