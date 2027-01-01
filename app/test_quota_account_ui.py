"""Cross-account UI and worker regressions. Only synthetic, isolated records."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch, Mock

from PySide6.QtWidgets import QApplication,QPushButton
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtTest import QTest
from compact_bubble import CompactBubble
from daily_report import DailyReport
from enhanced import ActivityThread,EnhancedPet
from pet import Pet
from quota_identity import QuotaWindows
from test_daily_report import sample
from test_quota_compare_ui import row


APP=QApplication.instance() or QApplication([])
A='a'*64
B='b'*64


def page_data(active=1):
    now=int(time.time())
    accounts=[]
    for owner,end,remaining,total in [(1,now+400000,43,99390643),(2,now+380000,48,59254191),(3,now+390000,38,74606911)]:
        cycles=[]
        for i in range(3):
            reset=end-604800*i
            cycles.append(row(id=f'{owner}/{i}',plan='plus',start=reset-604800,end=min(reset,now),
                        reset_at=reset,through=min(now,reset-1),closed=bool(i),remaining=remaining if not i else 5,eligible=False,
                        used=total+i*10000000,drop=100-remaining,estimated_total=164593150+i*20000000))
        accounts.append(dict(id=owner,plan='plus',through=now,reset_at=end,remaining=remaining,
                             cycles=cycles,conflict=False))
    history=dict(cycles=accounts[active-1]['cycles'],active=active,accounts=accounts,
                 pending=False,partial=False,unassigned={'2026-11':243130004,'2026-10':445550004},anomaly=None)
    return dict(sample(),quota_history=history)


def finish(animation):
    APP.processEvents()
    animation.setCurrentTime(animation.duration())
    APP.processEvents()


class AccountPageTests(unittest.TestCase):
    def setUp(self):
        self.b=CompactBubble()
        self.b.move(100,650)
        self.b.show()
        APP.processEvents()
        self.r=DailyReport(self.b)
        self.b.report=self.r
        self.r.set_snapshot(page_data())
        self.r.open()
        finish(self.r.animation)
        self.r.set_page('cycle')
        finish(self.r.page_fade.animation)
        self.view=self.r.cycle_view

    def tearDown(self):
        self.r.animation.stop()
        self.r.close()
        self.b.close()
        self.b.deleteLater()
        APP.processEvents()

    def open_list(self):
        self.r.quota_more_button.click()
        menu=self.view.actions
        finish(menu.animation)
        items=menu.findChildren(QPushButton)
        self.assertIn('查看额度账号',[w.text() for w in items])
        next(w for w in items if w.text()=='查看额度账号').click()
        APP.processEvents()
        page=self.view.account_page
        finish(page.page_motion.animation)
        self.assertEqual(page.geometry(),self.r.scroll.viewport().rect())
        self.assertFalse(self.r.quota_more_button.isChecked())
        return page

    def test_only_login_is_available_in_quota_page_and_calendar(self):
        before=self.r.geometry()
        page=self.open_list()
        self.assertEqual(set(page.cards),{1})
        self.assertEqual([a['id'] for a in self.view.ledger['accounts']],[1])
        self.assertEqual(page.area.horizontalScrollBar().maximum(),0)
        page.edit(2)
        self.assertIsNone(page.editor)
        page.back.click()
        finish(page.page_motion.animation)
        self.assertEqual(self.r.geometry(),before)
        self.assertEqual(self.view.selected_account,1)
        self.assertEqual(self.view.selected_id,'1/0')
        self.assertNotIn('历史账号',self.view.period_line.text())
        self.assertEqual(self.view.used.text(),'99.39M')
        self.assertEqual(self.r.snapshot['quota_history']['active'],1)
        self.assertTrue(all(c['id'].startswith('1/') for c in self.view.plot.cycles))
        self.view.choice.showPopup()
        finish(self.r.page_fade.animation)
        self.assertEqual(self.r.calendar.kind,'quota')
        self.assertTrue(all(c['id'].startswith('1/') for c in self.r._calendar_args('quota')[-1]))
        self.r.apply_calendar('1/1')
        finish(self.r.page_fade.animation)
        self.assertEqual(self.view.selected_id,'1/1')

    def test_recovered_period_only_for_matching_login_and_no_comparison(self):
        data=page_data()
        h=data['quota_history']
        end=h['cycles'][-1]['start']-3*86400
        archived=dict(id='1/archive/345',start=end-500,end=end,reset_at=end,through=end-1,
                      plan='pro',remaining=32,closed=True,kind='recovered',recovered=True,
                      used=3000000,estimated_total=None,complete=False,eligible=False,change=None)
        h['recovered']=[archived,dict(archived,id='2/archive/345')]
        self.r.set_snapshot(data)
        self.assertEqual(len(self.view.cycles),4)
        self.assertEqual(self.r._calendar_args('quota')[-1][-1],archived)
        self.view.select_id('1/archive/345')
        self.assertEqual(self.view.used.text(),'3.00M')
        self.assertIn('历史补录',self.view.period_line.text())
        self.assertTrue(self.view.capacity_pair.isHidden())
        self.assertIn('可核对',self.view.estimate_hint.text())
        self.view.plot.grab()
        rec=self.view.plot._combo_records[0]
        self.assertIn('历史补录',rec['subtitle'])
        self.assertEqual([r[0] for r in rec['rows']],['已用 Token','末次剩余'])
        self.view.choice.showPopup()
        finish(self.r.page_fade.animation)
        cal=self.r.calendar
        first,last=cal.coverage[archived['id']]
        self.assertNotIn(first,cal.reset_days)
        self.assertNotIn(last,cal.reset_days)
        self.assertIn('历史补录',cal.note.text())
        self.assertTrue(cal.buttons[first].circle)
        self.assertFalse(cal.buttons[first].marker)
        self.r.set_snapshot(page_data(2))
        self.assertEqual(self.view.selected_id,'2/0')
        self.assertTrue(all(c['id'].startswith('2/') for c in self.view.plot.cycles))

    def test_reviewed_change_lists_an_interval_only_on_the_right_bar(self):
        data=page_data()
        h=data['quota_history']
        end=h['cycles'][-1]['start']-3*86400
        archived=dict(id='1/archive/review/3',start=end-500,end=end,reset_at=end+3600,through=end-1,
                      plan='plus',remaining=82,closed=True,kind='recovered',recovered=True,
                      reviewed=True,rise_span=(end-99000,end-1000),early_rise=True,
                      used=3000,estimated_total=None,complete=False,eligible=False,change=None)
        h['recovered']=[archived]
        self.r.set_snapshot(data)
        self.view.select_id(archived['id'])
        self.view.plot.grab()
        record=self.view.plot._combo_records[0]
        self.assertEqual(record['rows'][-1][0],'回升区间')
        self.assertIn(record['rows'][-1][1],self.view.comparison_reason.text())
        self.assertIn('本机历史记录',self.view.estimate_hint.text())
        self.assertTrue(self.view.capacity_pair.isHidden())
        self.assertNotIn('回升区间',[name for name,_,_ in self.view.plot._combo_records[1]['rows']])

    def test_upgrade_and_extra_visible_without_moving_the_ledger_or_calendar(self):
        data=page_data()
        h=data['quota_history']
        live=h['accounts'][0]['cycles']
        for item in live:item.update(plan='prolite')
        live[0]['kind']='extra'
        first=live[-1]
        start=first['start']
        first.update(first_observed=start+2*86400,kind='inferred')
        old=dict(id='1/archive/123',plan='plus',start=start,end=start+86400,
                 through=start+86400-1,closed=True,kind='recovered',remaining=47,used=75010000,
                 estimated_total=None,complete=False,eligible=False,recovered=True,precedes=first['id'])
        h['recovered']=[old]
        self.r.set_snapshot(data)
        view=self.view
        self.assertIn('额外补充',view.period_line.text())
        self.assertIn('Pro Lite',view.period_line.text())
        self.assertEqual(len(view.cycles),4)
        self.assertEqual(view.cycles[-2]['start'],first['first_observed'])
        self.assertEqual(first['start'],start)
        view.select_id(first['id'])
        self.assertIn('Plus → Pro Lite',view.period_line.text())
        self.assertIn('首次观测',view.period_line.text())
        view.plot.grab()
        self.assertIn('Plus',view.plot._combo_records[0]['subtitle'])
        self.assertIn('额外补充',view.plot._combo_records[-1]['subtitle'])
        view.select_id(old['id'])
        self.assertIn('推定',view.period_line.text())
        self.assertIn('同一会话',view.comparison_reason.text())
        self.assertTrue(view.capacity_pair.isHidden())
        view.choice.showPopup()
        finish(self.r.page_fade.animation)
        cal=self.r.calendar
        self.assertIn('Plus',cal.note.text())
        self.assertNotIn(cal.coverage[first['id']][0],cal.reset_days)
        self.r.set_snapshot(dict(data,partial=True))
        self.assertEqual(cal.selected,old['id'])
        self.assertEqual(view.selected_id,old['id'])
        self.assertEqual(self.r._calendar_args('quota')[-1],view.cycles)
        self.r.set_snapshot(page_data(2))
        self.assertEqual(view.selected_id,'2/0')
        self.assertTrue(all(c['id'].startswith('2/') for c in view.cycles))

    def test_open_list_tracks_refresh_and_width_change_without_hidden_overflow(self):
        page=self.open_list()
        data=page_data()
        data['quota_history']['accounts'][0]['remaining']=23
        self.r.set_snapshot(data)
        APP.processEvents()
        self.assertIn('23%',page.cards[1].accessibleName())
        self.r.set_snapshot(page_data(3))
        APP.processEvents()
        self.assertEqual(set(page.cards),{3})
        self.assertNotIn('23%',page.cards[3].accessibleName())
        self.assertEqual(page.area.horizontalScrollBar().maximum(),0)
        host=self.r.scroll.viewport()
        host.resize(330,host.height())
        APP.processEvents()
        self.assertEqual(page.size(),host.size())
        self.assertFalse(self.r.quota_more_button.isChecked())
        page.back.click()
        finish(page.page_motion.animation)
        self.assertEqual(self.view.selected_account,3)

    def test_calendar_already_open_cannot_show_a_previous_login(self):
        self.view.choice.showPopup()
        finish(self.r.page_fade.animation)
        self.r.set_snapshot(page_data(2))
        APP.processEvents()
        calendar=self.r.calendar
        self.assertEqual(self.view.selected_id,'2/0')
        if calendar:
            self.assertTrue(all(k.startswith('2/') for k in calendar.cycles))
            self.assertEqual(calendar.selected,'2/0')
        self.view.select_id('1/1')
        self.assertEqual(self.view.selected_id,'2/0')

    def test_preserve_selected_period_until_new_visit_or_real_account_change(self):
        view=self.view
        view.select_id('1/1')
        view.set_snapshot(page_data())
        self.assertEqual(view.selected_id,'1/1')
        self.r._reset_model_visit()
        self.assertEqual(view.selected_id,'1/0')
        self.r.set_snapshot(page_data(2))
        self.assertEqual(view.selected_id,'2/0')
        self.r.set_snapshot(page_data(3))
        self.assertEqual(view.selected_id,'3/0')
        self.assertNotIn('历史账号',view.period_line.text())
        self.assertEqual(view.used.text(),'74.61M')

    def test_identity_pending_clears_old_plot_and_calendar(self):
        self.view.choice.showPopup()
        finish(self.r.page_fade.animation)
        self.r.set_snapshot(dict(sample(),quota_history=dict(accounts=[],active=None,cycles=[],pending=True)))
        self.assertIsNone(self.r.calendar)
        self.assertEqual(self.view.plot.cycles,[])
        self.assertIsNone(self.view.selected_account)
        self.assertEqual(self.view.used.text(),'—')
        self.assertIn('正在读取',self.view.estimate_hint.text())

    def test_account_change_closes_only_the_previous_quality_snapshot(self):
        self.view.show_rules();APP.processEvents()
        overlay=self.view.explanation
        self.assertTrue(overlay.isVisible())
        self.r.set_snapshot(page_data(1))
        self.assertTrue(overlay.isVisible())
        self.r.set_snapshot(page_data(2))
        self.assertFalse(overlay.isVisible())
        self.assertEqual(self.view.selected_account,2)


def load_frames(pet,item):
    frame=QPixmap(60,60)
    frame.fill(Qt.GlobalColor.transparent)
    return [frame]*8


class LiveSwitchTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.root=Path(tmp.name)
        self.addCleanup(tmp.cleanup)
        for hook in [patch('enhanced.STATE_DIR',self.root),patch('enhanced.CONFIG',self.root/'config.json'),
                     patch.object(Pet,'load',load_frames)]:
            hook.start()
            self.addCleanup(hook.stop)
        self.pet=EnhancedPet(monitor=False)
        self.pet.notify=Mock()
        self.pet.refresh_quota=Mock()
        self.now=int(time.time())
        self.end=self.now+500000
        self.reader=ActivityThread(home=self.root)
        self.pet.activity=self.reader

    def tearDown(self):
        self.pet.activity=None
        self.pet.close()
        APP.processEvents()

    def submit(self,key,remaining,dt=0,plan='plus',end=None):
        value=dict(name='一周',remaining=remaining,resetsAt=end or self.end,plan=plan)
        self.pet.update_quota(QuotaWindows([value],key),self.now+dt,'live')

    def test_switch_is_not_a_refill_or_late_session_alert(self):
        self.submit(A,60)
        self.submit(B,100,10,'team',self.end+3000)
        self.assertNotIn('reset',self.pet.local_reset_evidence.state)
        self.assertNotIn('switch',self.pet.local_reset_evidence.state)
        self.submit(A,59,20)
        self.assertNotIn('reset',self.pet.local_reset_evidence.state)
        self.assertEqual(len(self.reader.quota_readings),3)
        self.assertEqual(self.reader.week_cycle['reset_kind'],'natural')
        self.assertEqual(self.pet._tray_window()[1],59)
        self.pet.update_quota([dict(name='一周',remaining=5,plan='team',resetsAt=self.end+3000)],self.now+21,'session')
        self.assertEqual(self.pet.quota_windows[0]['remaining'],59)
        self.pet.refresh_quota.assert_called_once()
        self.pet.notify.assert_not_called()
        self.submit(B,4,8)
        self.assertEqual(self.pet.quota_account,A)
        self.assertEqual(self.pet.quota_windows[0]['remaining'],59)

    def test_refresh_in_flight_only_publishes_the_current_ledger(self):
        self.submit(A,55)
        initial=self.pet.quota_epoch
        self.pet.bubble.token_snapshot=page_data(1)
        self.submit(B,70,10,end=self.end-3000)
        self.assertEqual(self.pet.bubble.token_snapshot['quota_history']['cycles'],[])
        self.pet.on_activity(dict(kind='token_usage',snapshot=dict(page_data(1),all_total=1000),
                                  quota_epoch=initial))
        self.assertEqual(self.pet.bubble.token_snapshot['all_total'],1000)
        self.assertEqual(self.pet.bubble.token_snapshot['quota_history']['cycles'],[])
        self.pet.on_activity(dict(kind='token_usage',snapshot=page_data(2),quota_epoch=self.pet.quota_epoch))
        self.assertEqual(self.pet.bubble.token_snapshot['quota_history']['active'],2)
        self.submit(A,50,15)
        self.pet.on_activity(dict(kind='token_usage',snapshot=page_data(1),quota_epoch=initial))
        self.assertEqual(self.pet.bubble.token_snapshot['quota_history']['cycles'],[])

    def test_background_archive_never_overtakes_a_new_refresh_or_account(self):
        self.submit(A,55)
        self.reader.token_wake.clear()
        data=page_data()
        events=[]
        self.reader.event.connect(events.append)
        def finish_archive(history,stop):
            self.assertIn('token_usage',[e['kind'] for e in events])
            self.assertIs(data['quota_history'],history)
            self.assertFalse(stop())
            return [dict(id='1/archive/100',used=100)]
        with patch.object(self.reader.token_index,'poll',return_value=data), \
                patch.object(self.reader.token_index,'archive_step',side_effect=finish_archive):
            self.reader.read_tokens()
        late=next(e for e in events if e['kind']=='quota_archive')
        self.pet.bubble.token_snapshot=data
        self.pet.on_activity(late)
        self.assertEqual(self.pet.bubble.token_snapshot['quota_history']['recovered'],late['recovered'])
        self.assertNotIn('recovered',data['quota_history'])
        self.pet.bubble.token_snapshot=page_data()
        self.pet.on_activity(late)
        self.assertNotIn('recovered',self.pet.bubble.token_snapshot['quota_history'])
        self.submit(B,70,10,end=self.end-3000)
        self.submit(A,55,20)
        self.pet.bubble.token_snapshot=data
        self.pet.on_activity(late)
        self.assertNotIn('recovered',self.pet.bubble.token_snapshot['quota_history'])

    def test_low_warning_is_per_account_even_when_deadline_equal(self):
        self.submit(A,10)
        self.submit(B,14,10)
        self.submit(A,8,15)
        self.assertEqual(self.pet.notify.call_count,2)

    def test_other_short_window_cannot_replace_the_tray_or_warn_during_switch(self):
        week=dict(name='一周',remaining=51,plan='plus',resetsAt=self.end)
        short=dict(name='5小时',remaining=68,plan='plus',resetsAt=self.now+8000)
        for owner in (A,''):
            self.pet.update_quota(QuotaWindows([short,week],owner),self.now,'live')
            previous=self.pet._tray_window()
            stale=[dict(short,resetsAt=self.now+4000,remaining=2),dict(week,remaining=7)]
            self.pet.update_quota(stale,self.now+1,'session')
            self.assertEqual(self.pet._tray_window(),previous)
            self.assertEqual(self.pet.quota_windows[0]['remaining'],68)
            self.assertEqual(self.pet.quota_windows[1]['remaining'],51)
            self.pet.notify.assert_not_called()
        self.pet.refresh_quota.assert_called_once()

    def test_login_change_invalidates_unknown_and_drops_inflight_reply(self):
        self.submit(A,14)
        self.pet.notify.reset_mock()
        self.pet.bubble.token_snapshot=page_data(1)
        old_cache=self.pet.bubble._ring_values
        old_cache['quota:一周']=.14
        self.pet.quota_inflight=True
        self.pet.quota_runs.reserve()
        worker=self.pet.worker=Mock()
        self.reader.event.connect(self.pet.on_activity)
        with patch('quota_identity.login_stamp',return_value=(2,10,5)):
            self.reader.check_quota_login()
            self.reader.check_quota_login()
        worker.cancel.set.assert_called_once()
        self.assertEqual(self.pet.quota_windows,[])
        self.assertIsNone(self.pet._tray_window()[1])
        self.assertFalse(self.pet.bubble.token_snapshot['quota_history']['cycles'])
        self.assertIsNot(old_cache,self.pet.bubble._ring_values)
        stale=dict(name='一周',remaining=9,plan='plus',resetsAt=self.end)
        self.pet.update_quota([stale],self.now+1,'session')
        self.assertIs(self.pet.quota_ready(QuotaWindows([stale],A)),False)
        self.pet.refresh_quota.assert_called_once()
        self.pet.notify.assert_not_called()
        self.assertFalse(self.pet.quota_windows)
        self.submit(B,94,5)
        self.assertEqual(self.pet._tray_window()[1],94)
        self.assertEqual(self.reader.quota_account,B)

    def test_separate_logins_preserve_the_verified_pair_and_private_generation(self):
        short=dict(name='5小时',remaining=64,plan='plus',resetsAt=self.now+11000)
        week=dict(name='一周',remaining=69,plan='plus',resetsAt=self.end)
        for i,k in enumerate((A,A,B,A)):
            self.pet.update_quota(QuotaWindows([short,week],k),self.now+i,'live')
        readings=self.reader.quota_readings
        self.assertEqual([k for k,_ in readings],[A,A,B,A])
        self.assertEqual(readings[0][1]['login'],readings[1][1]['login'])
        self.assertEqual(len({r['login'] for _,r in readings}),3)
        self.assertTrue(all(r['short_deadline']==short['resetsAt'] and r['short_remaining']==64
                            and r['remaining']==69 for _,r in readings))
        self.assertNotIn('login',self.reader.week_cycle)
        self.assertTrue(all('login' not in w for w in self.pet.quota_windows))

    def test_refill_or_clock_shift_requests_one_authenticated_read(self):
        self.submit(A,46)
        for ix,(amount,offset) in enumerate(((100,0),(99,0),(19,46))):
            self.pet.update_quota([dict(name='一周',plan='plus',remaining=amount,resetsAt=self.end+offset)],
                                  self.now+ix+1,'session')
        self.pet.refresh_quota.assert_called_once()
        self.assertEqual(self.pet.quota_windows[0]['remaining'],46)
        self.assertEqual(len(self.reader.quota_readings),1)
        self.submit(A,99,10)
        self.assertEqual(self.pet.quota_windows[0]['remaining'],99)

    def test_wake_rechecks_stale_balance_and_keeps_fresh_balances(self):
        self.submit(A,74,-210)
        self.reader.event.connect(self.pet.on_activity)
        self.reader._quota_checked=time.time()-270
        self.reader.check_quota_login()
        self.reader.check_quota_login()
        self.pet.refresh_quota.assert_called_once()
        self.submit(A,70)
        self.reader._quota_checked=time.time()-270
        self.reader.check_quota_login()
        self.pet.refresh_quota.assert_called_once()
        self.assertEqual(self.pet.quota_windows[0]['remaining'],70)

    def test_login_change_during_failed_request_rechecks_once_even_before_identification(self):
        from quota import QuotaFailure
        self.submit('',78)
        before=self.pet.quota_epoch
        self.pet.quota_inflight=True
        self.pet.quota_runs.reserve()
        self.pet.on_activity(dict(kind='quota_login_changed'))
        self.pet.on_activity(dict(kind='quota_login_changed'))
        self.assertGreater(self.pet.quota_epoch,before)
        self.assertIs(self.pet.quota_failed(QuotaFailure('offline','network')),False)
        self.pet.refresh_quota.assert_called_once()
        self.assertFalse(self.pet.quota_windows)
        self.assertFalse(self.pet._quota_superseded)

    def test_colliding_accounts_do_not_warn_from_a_log_before_ledger_catches_up(self):
        self.submit(A,74)
        self.submit(B,88,5)
        self.pet.update_quota([dict(name='一周',remaining=4,plan='plus',resetsAt=self.end)],self.now+6,'session')
        self.assertEqual(self.pet._tray_window()[1],88)
        self.pet.notify.assert_not_called()
        self.submit(B,8,7)
        self.submit(A,9,8)
        self.submit(B,7,9,end=self.end+3)
        self.submit(A,6,10,end=self.end-4)
        self.assertEqual(self.pet.notify.call_count,2)
        self.submit(A,4,11,end=self.now+8)
        self.assertEqual(self.pet.notify.call_count,2)
        self.submit(A,10,12,end=self.end+604800)
        self.assertEqual(self.pet.notify.call_count,3)

    def test_failed_poll_retains_queued_accounts_and_next_poll_commits_them(self):
        self.submit(A,60)
        self.submit(B,66,10,end=self.end-3600)
        with patch.object(self.reader.token_index,'poll',side_effect=OSError):
            self.reader.read_tokens()
        self.assertEqual(len(self.reader.quota_readings),2)
        with patch.object(self.reader.token_index,'poll',return_value={'total':100}) as poll:
            self.reader.read_tokens()
        self.assertEqual([x[0] for x in poll.call_args.kwargs['quota_readings']],[A,B])
        self.assertEqual(self.reader.quota_readings,[])

    def test_unknown_owner_never_keeps_the_last_account_or_its_notice(self):
        self.submit(A,88)
        self.pet.bubble.token_snapshot=page_data(1)
        self.submit('',10,10)
        self.assertEqual(self.pet.quota_account,'')
        self.assertFalse(self.pet.bubble.token_snapshot['quota_history']['cycles'])
        self.assertFalse(self.pet.local_reset_evidence.state)
        self.pet.notify.assert_not_called()

    def test_disconnect_keeps_same_account_but_logout_clears_and_rejects_late_log(self):
        from quota import QuotaFailure
        self.submit(A,64)
        self.pet.bubble.token_snapshot=page_data()
        self.pet.quota_failed(QuotaFailure('offline','network'))
        self.assertEqual(self.pet._tray_window()[1],64)
        self.pet.quota_failed(QuotaFailure('logged out','authentication'))
        self.assertIsNone(self.pet._tray_window()[1])
        self.assertEqual(self.reader.quota_account,'')
        self.assertIsNone(self.reader.week_cycle)
        self.assertFalse(self.pet.bubble.token_snapshot['quota_history']['cycles'])
        self.pet.update_quota([dict(name='一周',remaining=3,plan='plus',resetsAt=self.end)],self.now+1,'session')
        self.assertIsNone(self.pet._tray_window()[1])
        self.submit(B,94,5)
        self.assertEqual(self.pet._tray_window()[1],94)


if __name__=='__main__':unittest.main()
