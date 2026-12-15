"""Source CI without optional multi-GB artwork; isolate Qt and user settings.

The release runner additionally binds source, compiled modules and actual assets.
Hosted Windows may disable desktop animation, so animation tests use an explicit
enabled system-policy fixture; performance/reduced-motion cases can override it.
"""
import concurrent.futures,json,os,re,subprocess,sys,tempfile,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
MODULES='''test_storage_locations test_token_calendar test_material_store test_quota_compare_ui test_quota_detail_time test_quota_speed_evidence test_report_calendar test_surface_policy test_wsl_codex test_animation_updates test_quota_history test_daily_report test_quota_summary_data test_spring_motion test_status_reactions.SchedulerTests test_ring_metrics test_work_actions test_sustained_reactions test_soft_curves_navigation test_release_version test_app_updates test_loop_cache test_decoder_runtime test_animation_quality test_sustained_player test_program_updates test_status_indicator test_read_completion test_reset_card test_reset_presentation test_reset_watch test_reset_recovery test_audit_fixes test_chat_config test_chat_config_ui test_chat_transport test_typography test_liquid_status test_release_retention test_local_workflow test_tray_history test_tray_quota test_native_landing test_hover_hints test_shared_card_transition test_status_handoff test_decode_geometry test_shortcuts_startup test_entry_icon test_token_rate test_rate_floor test_rate_integration test_live_rate test_quota_workload test_project_cost test_project_cost_reliability test_project_cost_drain test_index_maintenance test_material_incremental test_material_publication test_material_recovery test_stable_tray test_process_launch test_codex_close test_upgrade_settings test_presentation_policy test_transition_recovery test_qt_trim test_locomotion test_large_card_layout test_large_card_morph test_large_chat_ui test_settings_presentation test_live_rate_hover test_runtime_activity test_attached_conversations test_live_today test_number_roll test_official_api_prices test_official_credit_rates test_pricing_navigation test_quota_reference_badge test_report_scope_motion test_report_visit_reset test_quota_chart_hover test_hover_native_surfaces test_bundled_tls test_layered_style test_public_status test_report_cold_surface test_linked_cards test_quota_summary test_compact_bubble test_enhanced_core'''.split()
MODULES += ['test_accounting_audit', 'test_chat_audit', 'test_completion_badge', 'test_report_audit', 'test_session_lifecycle_review', 'test_slot_motion', 'test_status_ribbon']
# macOS window suites skip their native checks on other systems.
MODULES += ['test_mac_window', 'test_mac_full_screen', 'test_macos_upgrade']
def run(module):
 """在独立进程中只运行指定模块，避免 unittest 回退到目录发现"""
 with tempfile.TemporaryDirectory(prefix='bailong-source-ci-') as folder:
  env=dict(os.environ,LOCALAPPDATA=folder,APPDATA=str(Path(folder)/'roaming'),CODEX_HOME=str(Path(folder)/'codex'),BAILONG_ISOLATED='1',QT_QPA_PLATFORM='offscreen',QT_QPA_PLATFORMTHEME='',PYTHONIOENCODING='utf-8',PYTHONPATH=os.pathsep.join(map(str,(ROOT/'app',ROOT/'tools',ROOT))))
  code="import faulthandler,unittest;from unittest.mock import patch;faulthandler.dump_traceback_later(65);fixture=patch('settings_controls._system_motion_enabled',return_value=True);fixture.start();suite=unittest.defaultTestLoader.loadTestsFromName("+repr(module)+");result=unittest.TextTestRunner(verbosity=2).run(suite);raise SystemExit(0 if result.wasSuccessful() and result.testsRun>0 else 1)"
  started=time.monotonic()
  try:
   done=subprocess.run([sys.executable,'-c',code],cwd=ROOT,env=env,capture_output=True,timeout=75)
   output=(done.stdout+done.stderr).decode('utf-8',errors='replace');count=re.search(r'Ran (\d+) tests?',output)
   result=dict(module=module,returncode=done.returncode if count and int(count[1])>0 else 'no_tests',tests=int(count[1]) if count else 0,seconds=round(time.monotonic()-started,2))
   if done.returncode:result['failure']=(done.stdout+done.stderr).decode('utf-8',errors='replace')[-6000:]
  except subprocess.TimeoutExpired:result=dict(module=module,returncode='timeout')
  return result
if __name__=='__main__':
 modules=sys.argv[1:] or ['test_source_checks', *MODULES, 'test_conversation_navigation', 'test_live_compaction', 'test_connection_and_sessions', 'test_missing_program_maintenance']
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(run,modules))
 for item in results:print(json.dumps(item,ensure_ascii=True),flush=True)
 failed=[x['module'] for x in results if x['returncode']!=0]
 print(json.dumps(dict(sourceModules=len(results),failed=failed,optionalArtwork=False,fullReleaseAcceptance=False)))
 raise SystemExit(1 if failed else 0)
