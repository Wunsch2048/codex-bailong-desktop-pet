"""One scan instant for card, model, cost, rate and calendar projections."""
from contextlib import closing
from datetime import date,datetime,timedelta
from pathlib import Path
import sqlite3
import tempfile
import unittest

import test_daily_report as fixture
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QScrollArea
from cost_details import detail_snapshot,export_rows
import project_cost
import rate_index
from rate_chart import chart_cost_buckets,daily_rates
from report_dates import (DAY,MONTH,WEEK,axis_dates,chart_groups,date_bounds,
                          period_text,range_key)
from test_quota_compare_ui import row
from token_analytics import model_series
from token_calendar import TokenUsageIndex,usage_series
from typography import register_font,ui_font

APP=fixture.APP
MIDNIGHT=datetime(2027,1,1).timestamp()
NEW=date(2027,1,1)
OLD=date(2026,12,31)
DELTA=timedelta(days=1)


def usage_db(db):
    db.execute('CREATE TABLE usage(stamp REAL,model TEXT,session TEXT,tokens INTEGER,input_tokens INTEGER,output_tokens INTEGER,known INT)')
    db.execute('CREATE TABLE messages(stamp REAL)')
    for seconds,model,count in ((-1,'a',20),(0,'b',10),(1,'b',40),(1.0005,'c',70),(86400,'c',90)):
        db.execute('INSERT INTO usage VALUES (?,?,?,?,?,?,1)',(MIDNIGHT+seconds,model,'s',count,count-1,1))
        db.execute('INSERT INTO messages VALUES (?)',(MIDNIGHT+seconds,))


class CalendarStatistics(unittest.TestCase):
    def test_instant_itself_is_included_and_yesterday_stays_closed(self):
        with closing(sqlite3.connect(':memory:')) as db:
            usage_db(db)
            for seconds,total in ((-1,20),(0,30),(1,70)):
                s=TokenUsageIndex.snapshot(None,db,MIDNIGHT+seconds)
                self.assertEqual(usage_series(s,'all')['total'],total)
                self.assertEqual(model_series(s['report'],'all')['total'],total)
                self.assertEqual(s['all_total'],total)
            r=s['report']
            self.assertEqual((r['day'],r['through'],r['hours'][23],r['messages']),('2026-12-31','2027-01-01',20,1))
            self.assertEqual((s['hours'][0],s['total']),(50,50))
            month=model_series(r,MONTH,date_bounds(MONTH,NEW))
            week=model_series(r,WEEK,date_bounds(WEEK,NEW))
            self.assertEqual((month['days'],month['total'],month['peak'],month['model_peaks']),(1,50,50,{'b':50}))
            self.assertEqual((week['days'],week['total'],week['peak']),(5,70,50))
            self.assertEqual((week['start'],week['through'],week['end']),('2026-12-28','2027-01-01','2027-01-03'))
            self.assertEqual([x['total'] for x in week['bins']],[0,0,0,20,50,0,0])
            self.assertEqual(model_series(r,MONTH,date_bounds(MONTH,OLD))['total'],20)

    def test_bucket_coverage_is_exact_and_calendar_aligned(self):
        for first in (date(2023,12,31),date(2024,2,29),date(2026,10,16),date(2026,1,1)):
            for span in (1,7,24,25,48,49,78,100,169,180,300,365,366,367,730,731,1097,3000,8900,19000):
                last=first+(span-1)*DELTA
                with self.subTest(first=first,span=span):
                    groups,_=chart_groups(first,last,'all')
                    self.assertLessEqual(len(groups),24)
                    self.assertEqual((groups[0][0],groups[-1][1]),(first,last))
                    if span<=24:self.assertEqual(len(groups),span)
                    previous=first-DELTA
                    for a,b in groups:
                        self.assertEqual(a,previous+DELTA)
                        self.assertLessEqual(a,b)
                        if last.year-first.year<24:self.assertEqual(a.year,b.year)
                        if (last.year-first.year)*12+last.month-first.month<24:
                            self.assertEqual(a.month,b.month)
                        if span>=366:
                            if a!=first:self.assertEqual(a.day,1)
                            if b!=last:self.assertEqual((b+DELTA).day,1)
                        if a.year!=b.year:
                            if a!=first:self.assertEqual((a.month,a.day),(1,1))
                            if b!=last:self.assertEqual((b.month,b.day),(12,31))
                        previous=b
        self.assertIn((date(2024,2,1),date(2024,2,29)),chart_groups(date(2024,1,1),date(2025,1,1),'all')[0])

    def test_calendar_years_use_whole_months_and_longer_histories_use_whole_years(self):
        full,kind=chart_groups(date(2024,1,1),date(2024,12,31),'all')
        self.assertEqual((len(full),kind),(12,'按月'))
        self.assertEqual(full[1],(date(2024,2,1),date(2024,2,29)))
        start=date(2000,11,15)
        years,_=chart_groups(start,NEW,'all')
        self.assertLessEqual(len(years),24)
        self.assertEqual(years[0][0],start)
        self.assertEqual(years[-1][-1],NEW)
        for a,b in years[1:-1]:
            self.assertEqual((a.month,a.day,b.month,b.day),(1,1,12,31))
        for period in (WEEK,MONTH):
            first,last=date_bounds(period,NEW)
            bars,_=chart_groups(first,last,period)
            self.assertTrue(all(a==b for a,b in bars))

    def test_sparse_long_history_cost_and_weighted_rates_use_identical_intervals(self):
        days={'2024-02-29':10,'2025-12-31':20,'2026-01-01':30,'2026-01-02':40,'2027-01-01':50}
        rows=[dict(day=d,model='a',total=t,input=t-1,output=1,known=True) for d,t in days.items()]
        report=dict(day=OLD.isoformat(),through=NEW.isoformat(),daily_models=rows)
        snap=dict(history_days=days,report=report,checked=MIDNIGHT)
        card=usage_series(snap,'all')
        model=model_series(report,'all')
        self.assertEqual([(b['start'],b['end'],b['value']) for b in card['bins']],
                         [(b['start'],b['end'],b['total']) for b in model['bins']])
        self.assertEqual((card['total'],model['total'],model['peak']),(150,150,50))
        self.assertEqual(model['days'],(NEW-date(2024,2,29)).days+1)
        rates={d:dict(duration_ms=t*100,rate=100/t,output=10) for d,t in days.items()}
        projects=dict(chart_cost=dict(days={d:{'a':(t*.1,t)} for d,t in days.items()}))
        for bar,cost,speed in zip(card['bins'],chart_cost_buckets(card['bins'],projects),daily_rates(card['bins'],rates)):
            slot=[d for d in days if bar['start']<=d<=bar['end']]
            self.assertEqual(bar['value'],sum(days[d] for d in slot))
            if slot:
                self.assertEqual(cost['a'][1],bar['value'])
                self.assertAlmostEqual(speed['rate'],100*len(slot)/bar['value'])
            else:self.assertEqual((cost,speed),({},None))

    def test_cost_list_turn_chart_and_export_match_on_either_side_of_midnight(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'sample.sqlite'
            with closing(sqlite3.connect(path)) as db:
                project_cost.migrate(db)
                for i,(delta,count) in enumerate(((-1,20),(0,10),(1,40),(1.0005,70),(86400,90))):
                    db.execute('INSERT INTO cost_events VALUES (?,?,?,?,?,?,?,?,?,?)',
                               (str(i),MIDNIGHT+delta,'s','D:/sample','gpt-6.1-sol',count,count-1,0,1,1))
                db.commit()
                cache={}
                def scan(offset):
                    return project_cost.snapshot(db,MIDNIGHT+offset,dict(pending=False,errors=0),
                                                 calendar_range=(NEW,NEW),cache=cache)
                self.assertEqual(scan(-1)['ranges']['all'][0]['tokens'],20)
                self.assertEqual(scan(0)['ranges']['all'][0]['tokens'],30)
                data=scan(1)
            self.assertEqual(data['calendar_days'],['2026-12-31','2027-01-01'])
            self.assertEqual(data['chart_cost']['days'][NEW.isoformat()]['gpt-6.1-sol'][1],50)
            for key,expected in [('all',70),(DAY,20),(range_key((NEW,NEW)),50),
                                 (range_key(date_bounds(WEEK,NEW)),70),(range_key(date_bounds(MONTH,NEW)),50)]:
                project=data['ranges'][key][0]
                detail=detail_snapshot(path,project,key,now=data['checked'])[0]
                exported=list(export_rows(data,key,'','all'))[0]
                self.assertEqual((project['tokens'],detail['tokens'],exported['tokens']),(expected,)*3)
                self.assertAlmostEqual(project['cost'],detail['cost'],places=6)
                self.assertEqual(exported['range_end'],(OLD if key==DAY else NEW).isoformat())

    def test_rate_cutoff_excludes_later_submillisecond_records_and_keeps_old_samples(self):
        with closing(sqlite3.connect(':memory:')) as db:
            rate_index.migrate(db)
            for i,stamp in enumerate((datetime(2014,5,12).timestamp(),MIDNIGHT-1,MIDNIGHT,MIDNIGHT+.0005)):
                db.execute('INSERT INTO rate_samples VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                           ('src','s',str(i),stamp,100,10+i,0,None,1000,None,'task'))
            out=rate_index.snapshot(db,MIDNIGHT)
            self.assertEqual(out['today'][0]['rate'],12.)
            self.assertEqual(out['yesterday'][23]['rate'],11.)
            self.assertEqual(out['days']['2014-05-12']['rate'],10.)
            self.assertEqual(out['days']['2027-01-01']['samples'],1)

    def test_axis_years_and_old_month_names(self):
        self.assertEqual(axis_dates('2026-01-01','2027-01-01'),('2026/01/01','2027/01/01'))
        self.assertEqual(axis_dates('2026-01-01','2027-01-01',compact=True),('26/01/01','27/01/01'))
        self.assertEqual(axis_dates('2027-01-01','2027-01-02',reference='2027-01-02'),('01/01','01/02'))
        self.assertEqual(axis_dates('2026-01-01','2026-12-31',reference='2027-01-02'),('2026/01/01','2026/12/31'))
        self.assertEqual(period_text(MONTH,date_bounds(MONTH,OLD),cost=True,reference=NEW),'2026.12')
        self.assertEqual(period_text(MONTH,date_bounds(MONTH,NEW),cost=True,reference=NEW),'1月')
        self.assertEqual(period_text(WEEK,date_bounds(WEEK,NEW),full=True,reference=NEW),'2026/12/28 – 2027/1/3')


class CalendarViews(unittest.TestCase):
    setUp=fixture.ReportUiTests.setUp
    tearDown=fixture.ReportUiTests.tearDown
    complete=fixture.ReportUiTests.complete

    def snapshot(self,now):
        with closing(sqlite3.connect(':memory:')) as db:
            usage_db(db)
            data=TokenUsageIndex.snapshot(None,db,now)
            project_cost.migrate(db)
            for i,(delta,count) in enumerate(((-1,20),(0,10),(1,40))):
                db.execute('INSERT INTO cost_events VALUES (?,?,?,?,?,?,?,?,?,?)',
                           (str(i),MIDNIGHT+delta,'s','D:/sample','gpt-6.1-sol',count,count-1,0,1,1))
            data['projects']=project_cost.snapshot(db,now,dict(pending=False,errors=0),calendar_range=(NEW,NEW))
        rates=dict(days={OLD.isoformat():dict(rate=10.,output=10,duration_ms=1000),
                         NEW.isoformat():dict(rate=40.,output=120,duration_ms=3000)})
        data['report']['rates']=data['rates']=rates
        return data

    def test_midnight_without_reopening_redraws_current_month_and_daily_metrics(self):
        r=self.r;r.set_snapshot(self.snapshot(MIDNIGHT-1))
        r.open('models');self.complete();r.set_period(MONTH)
        self.assertEqual(r.plot.series['total'],20)
        self.assertEqual(r.model_rate_label.text(),'10.0')
        r.set_snapshot(self.snapshot(MIDNIGHT+1));APP.processEvents()
        self.assertEqual((r.plot.series['total'],r.plot.series['through']),(50,'2027-01-01'))
        self.assertEqual([v.text() for v in r.model_usage.value_labels],['50','50'])
        self.assertEqual(r.model_date_entry.text(),'2027 年 1 月')
        self.assertEqual(r.model_rate_label.text(),'40.0')
        r.set_period('all')
        self.assertEqual(r.plot.series['total'],70)
        self.assertEqual([v.text() for v in r.model_usage.value_labels],['50','35'])
        self.assertEqual(r.model_rate_label.text(),'32.5')
        r.select_model('b')
        self.assertEqual(r.model_total.text(),'50')
        self.assertEqual([v.text() for v in r.model_usage.value_labels],['50','25'])
        r.set_period(WEEK);r.model_date_entry.click();r.page_fade.clear();APP.processEvents()
        self.assertIn('2026/12/28',r.calendar.range.text())
        self.assertIn('2027/01/01 00:00',r.calendar.note.text())
        self.assertTrue(r.calendar.buttons[NEW].marker)
        self.assertFalse(r.calendar.buttons[NEW+DELTA].marker)
        self.assertTrue(r.calendar.buttons[NEW+DELTA].future)

    def test_today_is_available_in_cost_but_daily_link_still_opens_only_yesterday(self):
        r=self.r;r.set_snapshot(self.snapshot(MIDNIGHT+1))
        r.open('projects');self.complete()
        for period in (MONTH,WEEK):
            r.set_period(period)
            self.assertEqual(r.project_view.period,range_key(date_bounds(period,NEW)))
            self.assertFalse(r.project_view.data.get('calendar_loading'))
        r.set_period(DAY);r.project_view.date_button.click();r.page_fade.clear();APP.processEvents()
        c=r.calendar
        self.assertEqual(c.selected,OLD)
        c.jump.click()
        self.assertEqual(c.selected,NEW)
        self.assertTrue(c.buttons[NEW].marker)
        c.apply.click();r.page_fade.clear();APP.processEvents()
        self.assertEqual(r.project_view.period,range_key((NEW,NEW)))
        r.set_page('overview');r.page_fade.clear();APP.processEvents()
        r.daily_cost.click();r.page_fade.clear();APP.processEvents()
        self.assertEqual(r.project_view.period,DAY)
        self.assertEqual(r.project_view.date_caption,'2026.12.31')
        self.assertEqual(r.project_view.data['ranges'][DAY][0]['tokens'],20)

    def test_expanded_week_caption_and_narrow_fallback_preserve_rates(self):
        self.assertTrue(register_font())
        r=self.r;r.set_snapshot(self.snapshot(MIDNIGHT+1));r.open('models');self.complete();r.set_period(WEEK)
        for width,year in ((268,'26/'),(360,'2026/'),(268,'26/')):
            self.b.setFixedWidth(width);r.sync_geometry();APP.processEvents()
            entry=r.model_date_entry
            self.assertTrue(entry.text().startswith(year),entry.text())
            self.assertLessEqual(entry.sizeHint().width(),entry.width())
            self.assertIn('2027/1/3',entry.accessibleName())
            self.assertEqual(r.model_rate_label.text(),'32.5')

    def test_long_quota_observation_preserves_the_full_interval_at_normal_width(self):
        from quota_compare_ui import rise_text
        from rate_chart import ChartBubble
        value=rise_text(dict(rise_span=(MIDNIGHT-120,MIDNIGHT+60)))
        popup=ChartBubble();self.addCleanup(popup.deleteLater)
        popup.record=dict(rows=[('已用 Token','1M',None),('回升区间',value,None)])
        lines=popup.groups()[0]
        self.assertEqual(len(lines),2)
        self.assertEqual([x[1] for x in lines],['2026/12/31 23:58','2027/01/01 00:01'])
        self.assertEqual(popup.hint_size()[0],254)

    def test_quota_selector_preserves_clocks_and_hover_includes_both_years(self):
        self.assertTrue(register_font())
        data=self.snapshot(MIDNIGHT+1)
        data['quota_history']=dict(cycles=[row(start=datetime(2026,12,28,23,58).timestamp(),
                                               reset_at=datetime(2027,1,4,23,58).timestamp())])
        r=self.r;r.set_snapshot(data);r.open('cycle');self.complete();r.page_fade.clear()
        choice=r.cycle_view.choice
        for width in (268,335,360):
            self.b.setFixedWidth(width);r.sync_geometry();APP.processEvents()
            self.assertEqual(r.surface.width(),width)
            metrics=QFontMetrics(ui_font(12))
            title=choice.fitted_title(metrics)
            self.assertLessEqual(metrics.horizontalAdvance(title),choice.width()-26)
            self.assertTrue('26' in title and '27' in title)
            self.assertEqual(title.count('23:58'),2)
            r.cycle_view.plot.grab()
            self.assertEqual(r.cycle_view.plot._combo_records[0]['label'],'2026/12/28 至 2027/01/04')
        self.b.setFixedWidth(268);r.sync_geometry();choice.showPopup();r.page_fade.clear();APP.processEvents()
        self.assertIn('2026/12/28',r.calendar.range.text())
        self.assertIn('2027/01/04',r.calendar.range.text())
        self.assertEqual(r.calendar.findChild(QScrollArea).horizontalScrollBar().maximum(),0)


if __name__=='__main__':unittest.main()
