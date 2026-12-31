"""Capability failures, honest statistics and keyboard/pointer user journeys."""
import os
os.environ['QT_QPA_PLATFORM']='offscreen'
import copy,json,sqlite3,tempfile,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch,Mock
from PySide6.QtCore import Qt,QPoint,QRect
from PySide6.QtWidgets import QToolButton,QPushButton,QApplication
from PySide6.QtTest import QTest
from connection_health import CapabilityHealth,sample,CAPABILITIES
from codex_connection import data_home,saved_paths,save_paths,validate_paths,_saved_paths,check_connection
from session_read_state import read_tracking_probe,seen_completed_turns
from enhanced_core import RolloutTail
from token_calendar import TokenUsageIndex
from ui_theme import contrast,PRIMARY,ON_PRIMARY,SURFACE,INK,MUTED
import test_interaction_batch as journeys
from test_daily_report import sample as report_sample
from daily_report import DailyReport
APP=journeys.APP


class HealthTests(unittest.TestCase):
    def test_account_recheck_does_not_inherit_the_previous_quota_success(self):
        h=CapabilityHealth('home',clock=lambda:1000)
        h.record('quota',sample('available'));h.record('tokens',sample('available'))
        h.record('quota',sample('unknown','account_changed'))
        self.assertEqual(h.records['quota']['code'],'account_changed')
        self.assertIsNone(h.records['quota']['last_success'])
        self.assertEqual(h.records['tokens']['last_success'],1000)
        h.record('quota',sample('available'))
        self.assertEqual(h.records['quota']['last_success'],1000)

    def test_failure_keeps_last_success_and_each_capability_is_independent(self):
        now=[1000.];h=CapabilityHealth('home',clock=lambda:now[0]);h.record('tasks',sample('available'))
        now[0]=1002;h.record('read',sample('unavailable','read_schema'));h.record('tasks',sample('degraded','logs_unreadable'))
        s=h.snapshot()['capabilities'];self.assertEqual(s['tasks']['last_success'],1000)
        self.assertIsNone(s['read']['last_success']);self.assertEqual(s['quota']['state'],'unknown')
        self.assertEqual(s['tasks']['code'],'logs_unreadable')
    def test_stale_and_restart_never_claim_a_current_connection(self):
        now=[1000.];h=CapabilityHealth('home',clock=lambda:now[0]);h.record('read',sample('available'))
        now[0]=1030;self.assertEqual(h.snapshot()['capabilities']['read']['code'],'stale')
        fresh=CapabilityHealth('home',h.snapshot(),clock=lambda:now[0]);self.assertEqual(fresh.records['read']['state'],'unknown')
        self.assertEqual(fresh.records['read']['last_success'],1000)
        other=CapabilityHealth('another-home',h.snapshot(),clock=lambda:now[0]);self.assertIsNone(other.records['read']['last_success'])
    def test_untrusted_state_and_errors_are_reduced_to_safe_codes(self):
        h=CapabilityHealth('home',previous=['bad schema']);h.record('quota',dict(state='unavailable',code='PRIVATE ERROR body',success_at=float('nan')))
        text=json.dumps(h.snapshot());self.assertNotIn('PRIVATE',text);self.assertIsNone(h.records['quota']['last_success'])
        h=CapabilityHealth('home',dict(home_key=h.home_key,capabilities={'read':{'last_success':float('nan')}}));self.assertIsNone(h.records['read']['last_success'])
    def test_zero_and_unknown_are_not_interchangeable_for_token_logs(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'sessions').mkdir();p=root/'sessions/rollout-test.jsonl'
            index=TokenUsageIndex(root/'usage.sqlite',root);s=index.poll();self.assertTrue(s['unavailable']);self.assertFalse(s['report'])
            p.write_text('{"unknown":"format"}\n',encoding='utf-8');s=index.poll();self.assertTrue(s['unavailable']);self.assertTrue(s['format_unknown'])
            p.write_text(json.dumps(dict(type='session_meta',payload=dict(id='a')))+'\n',encoding='utf-8')
            # A rewritten file with equal length is a different fixture/index.
            s=TokenUsageIndex(root/'valid.sqlite',root).poll();self.assertFalse(s.get('unavailable',False));self.assertEqual(s['all_total'],0)
    def test_scan_and_compaction_cards_use_distinct_progress_and_event_times(self):
        from connection_widgets import CapabilityPanel
        from connection_health import success_time,token_health
        now=time.time();ledger=CapabilityHealth('test',clock=lambda:now)
        ledger.update(dict(tokens=token_health(dict(scan_pending=True,partial=True,log_files=11,readable_files=3)),
                           compaction=dict(state='degraded',code='ipc_disconnected',ipc_code='ipc_disconnected',
                                           pre_at=now-20,post_at=now-10)))
        panel=CapabilityPanel()
        try:
            panel.set_snapshot(ledger.snapshot())
            state,stamp,detail=panel.labels['tokens']
            self.assertEqual(state.text(),'扫描中')
            self.assertEqual(stamp.text(),'尚无成功记录')
            self.assertIn('3 / 11',detail.text())
            state,stamp,detail=panel.labels['compaction']
            self.assertIn('最近检查',stamp.text())
            self.assertIn('IPC 未连接',detail.text())
            self.assertIn('PreCompact '+success_time(now-20),detail.text())
            self.assertIn('PostCompact '+success_time(now-10),detail.text())
            self.assertIn('等待',detail.text())
        finally:
            panel.close();panel.deleteLater()

    def test_rollout_health_distinguishes_missing_unknown_and_ready(self):
        with tempfile.TemporaryDirectory() as folder:
            home=Path(folder);tail=RolloutTail(home);tail.poll();self.assertEqual(tail.health['code'],'logs_missing')
            (home/'sessions').mkdir();p=home/'sessions/rollout-test.jsonl';p.write_text('{"unsupported":true}\n',encoding='utf-8')
            tail=RolloutTail(home);tail.poll();self.assertEqual(tail.health['code'],'logs_schema')
            p.write_text('{"type":"session_meta","payload":{"id":"a"}}\n',encoding='utf-8')
            tail=RolloutTail(home);tail.poll();self.assertEqual(tail.health['state'],'available')


class ProbeTests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.home=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def marker(self,value=None):
        p=self.home/'.codex-global-state.json';p.write_text(json.dumps(value if value is not None else {'electron-thread-read-state-v1':dict(version=1,unreadByIdentity={'u':{'local:h':[]}})}),encoding='utf-8');return p
    def test_empty_supported_markers_need_publication_schema_and_never_ack_on_failure(self):
        self.marker();self.assertNotEqual(read_tracking_probe(self.home)['state'],'available')
        with sqlite3.connect(self.home/'state_5.sqlite') as db:db.execute('CREATE TABLE thread_read_receipts(thread_id TEXT,last_published_turn TEXT)')
        db.close()
        before=(self.home/'state_5.sqlite').read_bytes();self.assertEqual(read_tracking_probe(self.home)['state'],'available')
        self.assertEqual((self.home/'state_5.sqlite').read_bytes(),before)
        self.marker([]);self.assertNotEqual(read_tracking_probe(self.home)['state'],'available')
        self.assertEqual(seen_completed_turns(self.home,[('a','turn-a')]),[])
    def test_locked_database_is_degraded_and_does_not_forge_read_receipts(self):
        self.marker();db=sqlite3.connect(self.home/'state_5.sqlite');db.execute('CREATE TABLE thread_read_receipts(thread_id TEXT,last_published_turn TEXT)');db.commit()
        try:
            db.execute('BEGIN EXCLUSIVE');p=read_tracking_probe(self.home);self.assertEqual(p['code'],'database_busy');self.assertNotEqual(p['state'],'available')
        finally:db.rollback();db.close()
    def test_schema_changed_can_use_valid_history_fallback(self):
        self.marker()
        with sqlite3.connect(self.home/'state_5.sqlite') as db:db.execute('CREATE TABLE thread_read_receipts(changed TEXT)')
        db.close()
        with sqlite3.connect(self.home/'thread_history_1.sqlite') as db:db.execute('CREATE TABLE thread_turns(thread_id TEXT,turn_id TEXT,status TEXT,rollout_ordinal INTEGER)')
        db.close()
        self.assertEqual(read_tracking_probe(self.home)['state'],'available')
    def test_saved_paths_are_frozen_until_restart_and_environment_is_not_modified(self):
        with patch.dict(os.environ,{'LOCALAPPDATA':str(self.home),'CODEX_HOME':'','BAILONG_CODEX_HOME':''}),patch('codex_connection.user_environment',return_value=''):
            _saved_paths.cache_clear();original=data_home();folder=self.home/'custom';(folder/'sessions').mkdir(parents=True)
            save_paths(validate_paths(dict(home=str(folder),cli='')));self.assertEqual(data_home(),original)
            _saved_paths.cache_clear();self.assertEqual(data_home(),folder.resolve());self.assertEqual(os.environ['CODEX_HOME'],'')
    def test_path_validation_rejects_gui_and_checks_cli_version_without_a_prompt(self):
        app=self.home/'app';(app/'resources').mkdir(parents=True);gui=app/'Codex.exe';gui.write_bytes(b'gui');cli=app/'resources/codex.exe';cli.write_bytes(b'cli')
        with patch('codex_connection.subprocess.run') as run:
            with self.assertRaisesRegex(ValueError,'桌面主程序'):validate_paths(dict(cli=str(gui)))
            run.assert_not_called();run.return_value=SimpleNamespace(returncode=0,stdout='codex-cli 0.100.0\n')
            self.assertEqual(validate_paths(dict(cli=str(cli)))['cli'],str(cli.resolve()));self.assertEqual(run.call_args.args[0][-1],'--version')
    def test_manual_quota_probe_without_windows_is_not_reported_full_or_zero(self):
        with patch('codex_connection.data_home',return_value=self.home),patch('codex_connection.find_executable',return_value='cli'),patch('desktop_services.codex_desktop_open',return_value=False),patch('quota.read_quota',return_value={'rateLimits':{'primary':None,'secondary':None}}):
            r=check_connection();self.assertTrue(r['quota_read']);self.assertEqual(r['capabilities']['quota']['code'],'no_windows');self.assertNotEqual(r['capabilities']['quota']['state'],'available')


class VisualInteractionTests(unittest.TestCase):
    tearDown=journeys.InteractionTests.tearDown
    def setUp(self):
        journeys.InteractionTests.setUp(self);self.pet.bubble.redraw();journeys.settle(self.pet)
    settings=journeys.InteractionTests.settings;chat=journeys.InteractionTests.chat
    def test_normal_header_has_accessible_names_and_non_overlapping_icon_targets(self):
        b=self.pet.bubble;b.set_mode('auto');journeys.settle(self.pet);targets=[]
        for name in ('bubble_refresh_all','bubble_report','bubble_compact','bubble_details'):
            button=next(w for w in b.findChildren(QToolButton) if w.objectName()==name and w.isVisible())
            self.assertEqual(button.width(),26);self.assertEqual(button.height(),26);self.assertFalse(button.text());self.assertTrue(button.accessibleName())
            rect=QRect(button.mapToGlobal(QPoint()),button.size());self.assertTrue(QRect(b.mapToGlobal(QPoint()),b.size()).contains(rect));targets.append(rect)
            self.assertEqual(button.focusPolicy(),Qt.FocusPolicy.NoFocus)
        for i,a in enumerate(targets):
            for other in targets[i+1:]:self.assertFalse(a.intersects(other))
    def test_editors_offer_keyboard_focus_save_and_return(self):
        s=self.settings();s.fields['scale'].setValue(125);s.fields['scale'].setFocus();APP.processEvents()
        QTest.keyClick(s.fields['scale'],Qt.Key.Key_S,Qt.KeyboardModifier.ControlModifier);journeys.settle(self.pet)
        self.assertEqual(self.pet.settings['scale'],1.25);self.assertFalse(s.draft.dirty)
        toolbar=next(w for w in self.pet.bubble.findChildren(QToolButton) if w.objectName()=='bubble_chat' and w.isVisible())
        self.assertEqual(toolbar.focusPolicy(),Qt.FocusPolicy.StrongFocus)
        QTest.keyClick(s,Qt.Key.Key_Escape);journeys.settle(self.pet);self.assertEqual(self.pet.bubble.panel_page,'status')
    def test_primary_secondary_and_destructive_controls_have_distinct_roles(self):
        s=self.settings();self.assertEqual(s.apply_button.property('role'),'primary');self.assertIsNone(s.discard_button.property('role'))
        c=self.chat();self.assertEqual(c.send_button.property('role'),'primary');c.delete();self.assertEqual(c.confirmation.confirm_button.property('role'),'danger')
        self.assertGreaterEqual(contrast(ON_PRIMARY,PRIMARY),4.5)
        for fg in (INK,MUTED):self.assertGreaterEqual(contrast(fg,SURFACE),4.5)
    def test_health_failure_keeps_notification_and_cards_show_last_success(self):
        s=self.settings();icon=self.pet.bubble.status_indicator;icon.notify_complete(dict(session='a',turn='1'))
        self.pet.update_connection_health({'tasks':sample('available'),'read':sample('unavailable','read_schema')})
        self.assertEqual(s.health_panel.labels['tasks'][0].text(),'正常');self.assertEqual(s.health_panel.labels['read'][0].text(),'不可用')
        self.assertEqual(icon.unread,[('a','1')]);self.pet.connection_health.records['tasks']['checked']=time.time()-100
        self.pet.record_state();self.assertEqual(s.health_panel.labels['tasks'][0].text(),'受限');self.assertEqual(icon.unread,[('a','1')])
    def test_changed_input_during_path_validation_is_not_saved(self):
        s=self.settings();s.path_fields['home'].setText('new-value');s.path_job=SimpleNamespace(values=dict(home='old-value',cli=''),isRunning=lambda:False)
        with patch('codex_connection.save_paths') as save:s.paths_done(dict(home='old-value',cli=''));save.assert_not_called()
        self.assertIn('未保存',s.path_status.text())
    def test_model_filter_toggles_without_changing_plot_or_panel_height(self):
        self.pet.open_report();r=self.pet.bubble.report;r.set_snapshot(report_sample());journeys.settle(self.pet);r.animation.setCurrentTime(r.animation.duration());APP.processEvents();self.assertTrue(r.isVisible());r.set_page('models');APP.processEvents()
        r.page_fade.clear();APP.processEvents()
        plot=r.plot;series=r._series();row=r.model_rows[0]
        geometry=(r.height(),r.scroll.viewport().height(),plot.geometry())
        for selected in (True,False,True):
            row.click()
            self.assertEqual(plot.reveal.progress,1.)
            self.assertFalse(plot.reveal.pending)
            self.assertEqual(row.total,series['total']);self.assertEqual(row.isChecked(),selected)
            self.assertEqual(r.selected_model,row.item['model'] if selected else None)
            APP.processEvents()
            self.assertIs(r.plot,plot);self.assertEqual((r.height(),r.scroll.viewport().height(),plot.geometry()),geometry)
            self.assertTrue(r.model_rate_label.isVisible())
    def test_removed_selected_model_resets_filter_and_stale_report_is_labeled(self):
        self.pet.open_report();r=self.pet.bubble.report;r.set_snapshot(report_sample());r.animation.setCurrentTime(r.animation.duration());APP.processEvents();r.set_page('models');r.select_model('gpt-6.1-sol')
        fresh=copy.deepcopy(report_sample());fresh['report']['daily_models']=[v for v in fresh['report']['daily_models'] if v['model']!='gpt-6.1-sol'];fresh['unavailable']=True
        r.set_snapshot(fresh);self.assertIsNone(r.selected_model);self.assertIn('上次成功',r.note_label.text())

if __name__=='__main__':unittest.main()
