"""Keep one opaque quota inspection surface across scans and data refreshes."""
import os,unittest
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from unittest.mock import patch
from PySide6.QtCore import QPointF,Qt,QEvent
from PySide6.QtWidgets import QApplication
from quota_compare_ui import CyclePlot

APP=QApplication.instance() or QApplication([])

def cycles():
    return [dict(id=str(i),start=1792300000+i*604800,end=None,used=100+i*10,estimated_total=300,remaining=70,fresh=True) for i in range(3)]

class QuotaHoverTests(unittest.TestCase):
    def setUp(self):
        self.plot=CyclePlot();self.plot.resize(246,94);self.data=cycles();self.plot.set_data(self.data,'2');self.plot.show();APP.processEvents()
        self.plot.reveal.animation.stop();self.plot.reveal.progress=1.;self.plot.grab()
    def tearDown(self):
        self.plot.hide();self.plot.deleteLater();APP.sendPostedEvents(None,QEvent.Type.DeferredDelete);APP.processEvents()
    def inspect(self,index=1):
        self.plot.inspect_at(self.plot.hits[index][0].center());self.plot.show_inspection()
        self.assertTrue(self.plot._popup.isVisible())
    def test_fully_open_frame_is_opaque_and_rows_are_available(self):
        self.inspect();popup=self.plot._popup
        popup.animation.setCurrentTime(popup.animation.duration())
        self.assertEqual(popup.level,1.);self.assertEqual(popup.record['rows'][0][0],'已用 Token')
        image=popup.grab().toImage();self.assertEqual(image.pixelColor(image.width()//2,image.height()//2).alpha(),255)
    def test_painted_gutters_are_part_of_continuous_hit_cells(self):
        self.inspect(0);p=self.plot;chart=p.chart_rect();slot=chart.width()/len(p.cycles)
        with patch.object(p._popup,'hide',wraps=p._popup.hide) as hide:
            for offset in (-1.,-.1,.1,1.):
                p.inspect_at(QPointF(chart.left()+slot+offset,chart.center().y()));self.assertGreaterEqual(p._inspection,0);self.assertTrue(p._popup.isVisible())
            hide.assert_not_called()
    def test_quota_plan_label_is_painted_in_the_existing_header(self):
        self.inspect()
        popup=self.plot._popup
        popup.animation.setCurrentTime(popup.animation.duration())
        before=popup.grab().toImage()
        self.data[1]=dict(self.data[1],plan='prolite',kind='changed',previous_plan='plus')
        self.plot.set_data(self.data,'2')
        self.inspect()
        popup.animation.setCurrentTime(popup.animation.duration())
        after=popup.grab().toImage()
        self.assertIn('Plus → Pro Lite',popup.accessibleName())
        self.assertEqual(before.size(),after.size())
        dpr=after.devicePixelRatio()
        region=(round(115*dpr),round(4*dpr),round(125*dpr),round(20*dpr))
        self.assertNotEqual(before.copy(*region),after.copy(*region))
    def test_hover_keeps_the_reset_date_until_the_period_closes(self):
        from quota_compare_ui import date_text
        start=self.data[1]['start']
        self.data[1].update(end=start+86400,reset_at=start+604800,closed=False)
        self.plot.set_data(list(self.data),'2')
        self.plot.invalidate_layers();self.plot.grab()
        self.inspect()
        self.assertTrue(self.plot._popup.record['label'].endswith(date_text(start+604800)))
        self.data[1]=dict(self.data[1],closed=True)
        self.plot.set_data(self.data,'2')
        self.assertTrue(self.plot._popup.record['label'].endswith(date_text(start+86400)))
    def test_capacity_range_is_available_when_usage_exceeds_estimate(self):
        self.data[1]=dict(self.data[1],used=340,estimate_low=250,estimate_high=400,segments=[{}])
        self.plot.set_data(self.data,'2');self.plot.grab();self.inspect()
        record=self.plot._popup.record
        self.assertEqual(record['subtitle'],'按片段推算，随用法变化')
        self.assertEqual([row[:2] for row in record['rows'][:3]],
                         [('已用 Token','340'),('估算容量','300'),('估算范围','250 至 400')])
    def test_refresh_changes_rows_without_hiding_or_representing_same_surface(self):
        self.inspect();p=self.plot;ident=p.cycles[p._inspection]['id']
        updated=[dict(c,fresh=False,used=c['used']+10) for c in self.data]
        with patch.object(p._popup,'hide',wraps=p._popup.hide) as hide,patch.object(p._popup,'present',wraps=p._popup.present) as present:
            p.set_data(updated,'2');self.assertTrue(p._popup.isVisible());self.assertEqual(p.cycles[p._inspection]['id'],ident)
            self.assertIn('120',p._popup.record['rows'][0][1]);hide.assert_not_called();present.assert_not_called()
    def test_removed_history_and_real_hide_dismiss_inspection(self):
        self.inspect();self.plot.set_data([],None);self.assertFalse(self.plot._popup.isVisible());self.assertEqual(self.plot._inspection,-1)
        self.plot.set_data(self.data,'2');self.plot.grab();self.inspect();self.plot.hide();self.assertFalse(self.plot._popup.isVisible());self.assertFalse(self.plot._inspect_delay.isActive())

