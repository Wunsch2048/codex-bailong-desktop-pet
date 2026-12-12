"""Regression checks for report refreshes using only in-memory fixtures."""
import os
import unittest
from copy import deepcopy
from datetime import date,datetime
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QMenu,QToolButton,QScrollArea
import test_daily_report as fixture
from test_turn_detail_cache import Job
from test_quota_compare_ui import row
from project_cost_ui import DetailSummary,ProjectCosts,TurnRow,amount_font,detail_amount
from turn_detail_cache import TurnDetails
from typography import register_font,ui_font

APP=fixture.APP

class ReportAuditTests(unittest.TestCase):
    setUp=fixture.ReportUiTests.setUp
    tearDown=fixture.ReportUiTests.tearDown
    complete=fixture.ReportUiTests.complete

    def show(self,data,page='overview'):
        r=self.r;r.set_snapshot(data);r.open(page);self.complete();r.page_fade.clear();APP.processEvents()
        return r

    def test_return_updates_rate_and_currency_caption(self):
        data=fixture.sample();data['report']['rates']={'yesterday_mean':{'rate':25.5}}
        r=self.show(data);self.assertIn('25.5',r.readout.text())
        r.set_page('models');fresh=deepcopy(data)
        fresh['report']['rates']['yesterday_mean']['rate']=56.5
        r.set_snapshot(fresh)
        with patch('cost_preferences.current',return_value=dict(currency='CNY',fx=7.0)):
            r.set_page('overview')
            self.assertIn('56.5',r.readout.text())
            self.assertNotIn('USD',r.note_label.text())

    def test_initial_failure_is_not_loading_or_saved_history(self):
        r=self.show({});self.assertIn('正在整理',r.empty_message.text())
        r.set_snapshot(dict(partial=True,unavailable=True))
        self.assertIn('暂不可用',r.empty_message.text());self.assertFalse(r.note_label.text())
        r.set_snapshot(dict(readable_files=0));self.assertIn('暂无',r.empty_message.text())
        r.set_snapshot(fixture.sample());self.assertTrue(r.readout.isVisible())

    def test_calendar_refresh_and_empty_selected_model_can_be_cleared(self):
        data=fixture.sample()
        data['report'].update(day='2026-11-16',daily_models=[
            dict(day='2026-10-13',model='A',total=41,input=40,output=1,known=True),
            dict(day='2026-11-10',model='B',total=100,input=80,output=20,known=True)])
        r=self.show(data,'models');r.select_model('A');r.set_period('30d')
        self.assertTrue(r.model_rows[0].isChecked());self.assertEqual(r.model_rows[0].item['model'],'A')
        self.assertIn('全模型',r.model_rate_label.caption)
        r.model_rows[0].click();self.assertIsNone(r.selected_model)
        self.assertEqual(r.model_total.text(),'100')
        r.select_model('A');r.model_date_entry.click()
        calendar=r.calendar;november=calendar.buttons[date(2026,11,1)]
        self.assertFalse(november.isEnabled())
        fresh=deepcopy(data)
        fresh['report']['daily_models'].append(dict(day='2026-11-11',model='A',total=8,input=2,output=6,known=True))
        r.set_snapshot(fresh)
        self.assertTrue(november.isEnabled());self.assertTrue(november.marker)
        self.assertEqual(r.model_total.text(),'8')

    def test_cross_year_week_preserves_numeric_space(self):
        self.assertTrue(register_font())
        data=fixture.sample()
        data['report'].update(day='2027-01-02',daily_models=[dict(day='2027-01-01',model='A',total=987654321,input=987654300,output=21,known=True)],
                              rates={'days':{'2027-01-01':{'rate':80.1}}})
        r=self.show(data,'models');r.set_period('7d');r.select_model('A')
        for width in (268,335,360):
            r.surface.setFixedWidth(width);APP.processEvents()
            self.assertIn('2026/12/28',r.model_date_entry.accessibleName())
            self.assertEqual(r.model_rate_label.text(),'80.1')
            for readout in (r.model_rate_label,r.model_total):
                face,x,unit=readout.value_layout()
                self.assertLessEqual(x+unit+QFontMetrics(face).horizontalAdvance(readout.text()),readout.width())

    def test_quota_calendar_replaced_cycle_and_new_visit(self):
        current=row(id='now',start=datetime(2026,12,8).timestamp(),reset_at=datetime(2026,12,15).timestamp())
        old=row(id='old',start=datetime(2026,12,1).timestamp(),end=current['start'],closed=True)
        data=fixture.sample();data['quota_history']={'cycles':[current,old]}
        r=self.show(data,'cycle');v=r.cycle_view
        v.previous.click();self.assertEqual(v.selected_id,'old')
        r.set_page('models');r.set_page('cycle');self.assertEqual(v.selected_id,'old')
        r.dismiss();self.complete();r.set_page('cycle');r.open('cycle');self.complete()
        self.assertEqual(v.selected_id,'now')
        v.choice.showPopup();r.page_fade.clear()
        fresh=deepcopy(data);fresh['quota_history']={'cycles':[dict(current,id='revised')]}
        r.set_snapshot(fresh);self.assertEqual(r.calendar.selected,'revised')
        r.calendar.apply.click();v.select_id('expired')
        self.assertEqual(v.choice.currentIndex(),0);self.assertEqual(v.selected_id,'revised')

    def test_cross_year_reset_keeps_both_times_and_full_calendar(self):
        self.assertTrue(register_font())
        data=fixture.sample()
        data['quota_history']={'cycles':[row(start=datetime(2026,12,31,16,36).timestamp(),
                                             reset_at=datetime(2027,1,7,16,36).timestamp())]}
        r=self.show(data,'cycle');choice=r.cycle_view.choice
        metrics=QFontMetrics(ui_font(12));title=choice.fitted_title(metrics)
        self.assertLessEqual(metrics.horizontalAdvance(title),choice.width()-26)
        self.assertEqual(title.count('16:36'),2)
        self.assertIn('2027',choice.accessibleDescription())
        choice.showPopup();r.page_fade.clear();APP.processEvents()
        calendar=r.calendar
        self.assertEqual(calendar.range.text(),choice.title)
        self.assertEqual(calendar.findChild(QScrollArea).horizontalScrollBar().maximum(),0)

    def test_model_calendar_cutoff_does_not_move_cells(self):
        data=fixture.sample();data['report']['daily_models'].append(
            dict(day='2026-09-19',model='one',total=41,input=40,output=1,known=True))
        r=self.show(data,'models');r.set_period('30d');r.model_date_entry.click()
        r.page_fade.clear();APP.processEvents()
        calendar=r.calendar;before=calendar.grid.geometry()
        self.assertTrue(calendar.note.isVisible())
        calendar.buttons[date(2026,9,1)].click();APP.processEvents()
        self.assertFalse(calendar.note.isVisible());self.assertEqual(before,calendar.grid.geometry())

    def test_model_click_keeps_aligned_amount_and_percentage(self):
        r=self.show(fixture.sample(),'models')
        self.assertEqual(len({b.width() for b in r.page_buttons.values()}),1)
        before=[item.title_layout() for item in r.model_rows]
        r.model_rows[0].click();APP.processEvents()
        self.assertEqual(before,[item.title_layout() for item in r.model_rows])
        self.assertEqual(len({left+width for left,width,*_ in before}),1)

    def test_long_amount_fits_daily_cost_column(self):
        self.assertTrue(register_font())
        r=self.show(fixture.sample())
        available=r.daily_cost.width()-round(r.daily_cost.width()/2+6)
        for value in ('$123.45','¥128,453.12','HK$1,239,456.00'):
            face=amount_font(value,available)
            self.assertLessEqual(QFontMetrics(face).horizontalAdvance(value),available)
        self.assertEqual(amount_font('$123.45',available).pixelSize(),20)


class SessionAuditTests(unittest.TestCase):
    def setUp(self):
        self.cache=TurnDetails()
        self.jobs=[]
        def create(*args):
            job=Job();self.jobs.append((job,args[2]));return job
        for mock in (patch('turn_detail_cache.shared',return_value=self.cache),
                     patch('project_cost_ui.DetailJob',side_effect=create),
                     patch('project_cost_ui.motion_enabled',return_value=False)):
            mock.start();self.addCleanup(mock.stop)
        self.v=ProjectCosts();self.v.detail_index_path='mock';self.v.resize(260,320);self.v.show()
        self.turn=dict(id='t',stamp=1796918400,models=['model'],tokens=100,input=80,cached=10,output=20,
                       cost=1.,pending_tokens=0,known=True,unknown=False)

    def tearDown(self):
        self.v.close();self.v.deleteLater();APP.processEvents()

    def read(self,day='2026-12-10',tokens=100,cost=1.,pricing='a',revision='a'):
        s=dict(id='s',name='示例',tokens=tokens,cost=cost,pending_tokens=0,detail_revision=revision)
        p=dict(id='p',name='项目',path='D:/demo',tokens=tokens,cost=cost,parts=[cost,0,0],pending_tokens=0,
               sessions=1,session_ids=['s'],session_usage=[s],models=[],model_usage=[],archived=False)
        self.v.set_data(dict(yesterday=day,ranges={'yesterday':[p]},price_revision=pricing),'yesterday')
        if self.v.selected is None:self.v.select(p);self.v.open_session(s)
        APP.processEvents()

    def finish(self,index,*turns):
        self.jobs[index][0].ready.emit([dict(id='s',turns=list(turns))]);APP.processEvents()

    def test_sort_menu_both_actions(self):
        self.read();self.finish(0,self.turn,dict(self.turn,id='t2',cost=2.,stamp=self.turn['stamp']-10))
        for index,first in ((1,'t2'),(0,'t')):
            page=self.v.details.widget()
            button=next(b for b in page.findChildren(QToolButton) if b.accessibleName()=='回合排序')
            button.click();menu=button.findChild(QMenu);self.assertIsNotNone(menu)
            menu.actions()[index].trigger();menu.close();APP.processEvents()
            self.assertEqual(self.v.details.widget().findChildren(TurnRow)[0].turn['id'],first)

    def test_visible_session_refresh_and_late_results(self):
        self.read();self.finish(0,self.turn)
        self.read(tokens=350,cost=4.,revision='b');self.assertTrue(self.v.session['syncing'])
        self.read(tokens=350,cost=5.,revision='b',pricing='b')
        self.assertEqual(self.v.details.widget().findChild(DetailSummary).data['cost'],5.)
        self.assertNotIn('turns',self.v.session)
        self.finish(1,dict(self.turn,tokens=350,cost=4.))
        self.assertNotIn('turns',self.v.session)
        self.finish(2,dict(self.turn,tokens=350,cost=5.))
        self.assertEqual(self.v.session['turns'][0]['cost'],5.)
        self.assertFalse(self.v.session['syncing'])

    def test_equal_token_counts_on_different_days_are_independent(self):
        self.read();self.finish(0,self.turn)
        self.v.go_back();self.v.go_back();self.read('2026-12-11',cost=2.)
        self.assertEqual([scope for _,scope in self.jobs],['calendar:2026-12-10:2026-12-10','calendar:2026-12-11:2026-12-11'])
        self.assertNotIn('turns',self.v.session)
        self.finish(1,dict(self.turn,cost=2.));self.assertEqual(self.v.session['turns'][0]['cost'],2.)

    def test_price_refresh_restores_visible_turn_position(self):
        turns=[dict(self.turn,id=str(i),tokens=5,cost=.05) for i in range(20)]
        self.read();self.finish(0,*turns)
        bar=self.v.details.verticalScrollBar();bar.setValue(235);self.assertEqual(bar.value(),235)
        self.read(pricing='b',cost=2.)
        self.finish(1,*(dict(t,cost=.1) for t in turns))
        self.assertEqual(bar.value(),235)

    def test_leaving_session_and_project_detaches_shared_reader(self):
        self.read();self.v.go_back();self.v.go_back()
        self.finish(0,self.turn);self.read()
        self.assertEqual(len(self.jobs),1)
        self.assertEqual(self.v.session['turns'][0]['id'],'t')

    def test_unknown_and_partial_costs(self):
        self.assertEqual(detail_amount(dict(self.turn,cost=0.,pending_tokens=100)),'待计价')
        self.assertIn('部分',detail_amount(dict(self.turn,pending_tokens=30)))
        self.assertNotIn('部分',detail_amount(self.turn))
