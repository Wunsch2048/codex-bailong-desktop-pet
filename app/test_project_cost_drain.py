import unittest
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from project_cost_drain import drain

class DrainTests(unittest.TestCase):
    def test_both_price_editors_request_a_cost_refresh_without_a_general_scan(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from desktop_settings import SettingsDialog
        from enhanced import EnhancedPet
        from project_cost_ui import ProjectCosts
        pet=SimpleNamespace(activity=Mock(),closing=False,bubble=SimpleNamespace(token_snapshot={}))
        pet.refresh_prices=EnhancedPet.refresh_prices.__get__(pet)
        settings=SimpleNamespace(tabs=object(),pet=pet)
        project=SimpleNamespace(data={},owner_pet=lambda:pet)
        with patch('pricing_ui.open_editor') as editor:
            SettingsDialog.open_pricing(settings)
            ProjectCosts.show_pricing(project)
            self.assertEqual(editor.call_count,2)
            for call in editor.call_args_list:call.args[2]()
        self.assertEqual(pet.activity.request_reprice.call_count,2)
        pet.activity.request_tokens.assert_not_called()
        pet.closing=True;pet.refresh_prices()
        self.assertEqual(pet.activity.request_reprice.call_count,2)

    def test_reprice_only_wakes_cost_and_survives_range_changes(self):
        import threading
        from types import SimpleNamespace
        from unittest.mock import Mock
        from enhanced import ActivityThread
        events=[]
        worker=SimpleNamespace(context_lock=threading.Lock(),stop=threading.Event(),token_wake=threading.Event(),
            project_range=('old','range'),project_progress={'pending':False},project_wake=threading.Event(),
            token_index=Mock(),event=SimpleNamespace(emit=events.append))
        request=lambda:ActivityThread.request_reprice(worker)
        request();request()
        ActivityThread.set_project_range(worker,None)
        self.assertTrue(worker.project_wake.is_set())
        worker.token_index.project_snapshot.return_value={'price_revision':'new'}
        ActivityThread.read_project_range(worker)
        worker.token_index.project_snapshot.assert_called_once_with({'pending':False},None)
        self.assertEqual(events,[dict(kind='project_cost',projects={'price_revision':'new'})])
        def delayed(*args):
            request()
            return {'price_revision':'outdated'}
        request();worker.token_index.project_snapshot.side_effect=delayed
        ActivityThread.read_project_range(worker)
        self.assertTrue(worker.project_wake.is_set())
        self.assertEqual(len(events),1)
        self.assertFalse(worker.token_wake.is_set());worker.token_index.poll.assert_not_called()
        worker.project_progress=None;request()
        self.assertTrue(worker.token_wake.is_set())

    def test_bad_pass_marker_starts_a_fresh_pass(self):
        import project_cost
        files=[Path('a'),Path('b')]
        with closing(sqlite3.connect(':memory:')) as db,patch.object(project_cost,'scan',return_value=False) as scan:
            project_cost.migrate(db)
            for value in (None,'{','["z", -1, false]','[null, 1, "true"]'):
                with db:
                    db.execute("INSERT OR REPLACE INTO cost_cursor VALUES('pass_v1',?)",(value,))
                    result=project_cost.update(db,files,budget=2)
                self.assertEqual([call.args[1] for call in scan.call_args_list],files)
                self.assertFalse(result['pending'] or result['errors'])
                scan.reset_mock()

    def test_budgeted_pass_finishes_each_source_once_and_next_pass_rechecks(self):
        import project_cost
        files=[Path(f'{i:02}.jsonl') for i in range(11)]
        now=[0.];seen=[]
        def scan(db,path,stop,deadline,audit):
            now[0]+=.061;seen.append(path)
            return False
        with closing(sqlite3.connect(':memory:')) as db,patch.object(project_cost,'scan',scan),patch('project_cost.time.monotonic',lambda:now[0]):
            for batch in range(8):
                with db:result=project_cost.update(db,files,budget=.15)
                if not result['pending']:break
            self.assertEqual((batch+1,seen,result['pending']),(4,files,False))
            seen.clear()
            with db:result=project_cost.update(db,files+[Path('01a.jsonl')],budget=1.)
            self.assertEqual(seen,sorted(files+[Path('01a.jsonl')]))
            self.assertFalse(result['pending'])

    def test_rollback_retries_same_frontier_counts_errors_and_keeps_large_file(self):
        import project_cost
        files=list(map(Path,'abcde'));seen=[];now=[0.]
        def scan(db,path,stop,deadline,audit):
            seen.append(str(path));now[0]+=.08
            if str(path)=='a':raise OSError()
            return str(path)=='b' and seen.count('b')==1
        with closing(sqlite3.connect(':memory:')) as db,patch.object(project_cost,'scan',scan),patch('project_cost.time.monotonic',lambda:now[0]):
            def step():return project_cost.update(db,files,budget=.15)
            with db:first=step()
            self.assertEqual((seen,first['errors']),(['a','b'],1))
            with self.assertRaises(RuntimeError),db:
                step()
                raise RuntimeError('snapshot failed')
            with db:second=step()
            with db:last=step()
            self.assertEqual(seen,list('abbcbcde'))
            self.assertEqual((second['pending'],last['pending'],last['errors']),(True,False,1))

    def test_fragment_waits_for_next_poll_and_does_not_block_others(self):
        import project_cost
        files=list(map(Path,'abc'));seen=[];published=[]
        def scan(db,path,stop,deadline,audit):
            seen.append(path)
            return path==files[0]
        with closing(sqlite3.connect(':memory:')) as db,patch.object(project_cost,'scan',scan):
            def step():
                with db:return project_cost.update(db,files)
            drain(step,published.append,lambda:False,lambda s:len(seen)>5,lambda:False)
            self.assertEqual(seen,files)
            self.assertTrue(published[0]['pending'] and published[0]['waiting_tail'])

    def test_known_paths_do_not_need_repeated_resolves(self):
        import project_cost
        from project_cost_store import migrate
        with closing(sqlite3.connect(':memory:')) as db,db:
            migrate(db)
            paths=[Path(f'{i:02}.jsonl').absolute() for i in range(20)]
            db.executemany('INSERT INTO cost_source_active(path) VALUES(?)',[(str(p),) for p in paths])
            with patch.object(Path,'resolve',side_effect=AssertionError('redundant resolve')):
                result=project_cost.update(db,paths,budget=0)
            self.assertTrue(result['syncing'])

    def run_drain(self,count=8,interrupt=999):
        now=[0.];calls=[];published=[]
        def wait(seconds):now[0]+=seconds;return False
        def step():
            calls.append(now[0]);now[0]+=.15
            return dict(pending=len(calls)<count)
        drain(step,lambda p:published.append((now[0],p)),lambda:False,wait,
              lambda:len(calls)>=interrupt,clock=lambda:now[0])
        return calls,published,now[0]
    def test_backlog_finishes_without_thirty_second_gaps(self):
        calls,events,elapsed=self.run_drain()
        self.assertEqual(len(calls),8);self.assertLess(elapsed,3)
        self.assertFalse(events[-1][1]['pending'])
    def test_manual_refresh_preempts(self):
        calls,events,_=self.run_drain(interrupt=2)
        self.assertEqual(len(calls),2);self.assertEqual(events,[])
    def test_throttled_progress_and_bounded_work(self):
        calls,events,elapsed=self.run_drain(count=999)
        self.assertLessEqual(elapsed,20.3)
        self.assertTrue(all(b[0]-a[0]>=2 for a,b in zip(events,events[1:])))
    def test_stop_during_wait_does_no_work(self):
        calls=[]
        drain(lambda:calls.append(1),lambda p:None,lambda:False,lambda s:True,lambda:False)
        self.assertEqual(calls,[])
    def test_unfinished_source_keeps_cursor(self):
        import sqlite3,project_cost
        from pathlib import Path
        with sqlite3.connect(':memory:') as db:
            project_cost.migrate(db)
            db.execute("INSERT INTO cost_cursor VALUES('path','a')")
            def unfinished(*args):time[0]=1.;return True
            time=[0.]
            with patch.object(project_cost,'scan',side_effect=unfinished) as scan, patch('project_cost.time.monotonic',side_effect=lambda:time[0]):
                result=project_cost.update(db,[Path('b'),Path('c')])
            self.assertTrue(result['pending']);self.assertEqual(scan.call_count,1)
            self.assertEqual(db.execute('SELECT value FROM cost_cursor').fetchone()[0],'a')
    def test_worker_continues_cost_without_repolling_tokens(self):
        import threading,time
        from types import SimpleNamespace
        from enhanced import ActivityThread
        from refresh_flow import RefreshRuns
        from unittest.mock import Mock
        events=[]
        index=SimpleNamespace(poll=Mock(return_value={'projects':{'pending':True}}),
            project_step=Mock(return_value={'pending':False}),project_snapshot=Mock(return_value={'pending':False,'ranges':{}}))
        worker=SimpleNamespace(token_runs=RefreshRuns(),event=SimpleNamespace(emit=events.append),wsl=False,
            context_lock=threading.Lock(),week_cycle=None,stop=threading.Event(),token_wake=threading.Event(),
            project_range=None,project_wake=threading.Event(),
            last_token_scan=time.monotonic(),token_index=index,
            today_total=SimpleNamespace(reconcile=Mock(),snapshot=Mock(return_value=None)))
        worker._project_progress=ActivityThread._project_progress.__get__(worker)
        worker._publish_project_progress=ActivityThread._publish_project_progress.__get__(worker)
        ActivityThread.read_tokens(worker)
        index.poll.assert_called_once();index.project_step.assert_called_once()
        kinds=[e['kind'] for e in events]
        self.assertLess(kinds.index('token_usage'),kinds.index('project_cost'))
        self.assertFalse(next(e for e in events if e['kind']=='token_busy' and not e['busy'])['busy'])
    def test_maintenance_defers_index_writes_without_clearing_previous_ui_snapshot(self):
        import threading,time
        from types import SimpleNamespace
        from enhanced import ActivityThread
        from refresh_flow import RefreshRuns
        from unittest.mock import Mock
        events=[];index=SimpleNamespace(prepare=Mock(return_value={'state':'copy','pending':True}),poll=Mock())
        worker=SimpleNamespace(token_runs=RefreshRuns(),event=SimpleNamespace(emit=events.append),wsl=False,
            context_lock=threading.Lock(),week_cycle=None,stop=threading.Event(),token_wake=threading.Event(),
            last_token_scan=time.monotonic(),token_index=index)
        ActivityThread.read_tokens(worker);index.poll.assert_not_called()
        self.assertIn('database_maintenance',[e['kind'] for e in events])
        self.assertNotIn('token_usage',[e['kind'] for e in events])
        self.assertTrue(any(e['kind']=='token_busy' and not e['busy'] for e in events))

if __name__=='__main__':unittest.main()
