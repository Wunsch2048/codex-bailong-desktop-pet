"""Reference badges are descriptive, current-window-bound and theme readable."""
import os,time,copy,unittest
os.environ['QT_QPA_PLATFORM']='offscreen'
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from quota_history import visible_quota_change,visible_anomaly
from quota_summary import QuotaSummary
from theme_registry import values,NAMES,contrast,mix,activate,current,palette

APP=QApplication.instance() or QApplication([])

class ReferenceBadgeTests(unittest.TestCase):
    def setUp(self):
        self.now=time.time();self.deadline=self.now+86400
        self.windows=[dict(name='一周',remaining=60,resetsAt=self.deadline,plan='pro')]
        base=dict(closed=True,complete=True,fresh=True,drop=30,estimated_total=1000,plan='pro',eligible=False)
        self.snapshot=dict(quota_history=dict(cycles=[dict(base,closed=False,estimated_total=856,recent_reference_totals=[856,850,855],through=self.now,reset_at=self.deadline,remaining=60),base]))
    def test_mixed_usage_reference_is_yellow_payload_not_a_quota_alert(self):
        badge=visible_quota_change(self.snapshot,self.windows,self.now)
        self.assertEqual((badge['kind'],badge['change']),('reference',-14.4))
        self.assertIn('参考差异',badge['description']);self.assertIsNone(visible_anomaly(self.snapshot,self.windows,self.now))
        self.assertEqual(self.snapshot['quota_history']['cycles'][0]['estimated_total'],856)
    def test_existing_qualified_red_green_alert_wins_without_double_badges(self):
        alert=dict(change=18,description='同条件推测容量增加')
        with patch('quota_history.visible_anomaly',return_value=alert):
            self.assertIs(visible_quota_change(self.snapshot,self.windows,self.now),alert)
    def test_valid_short_window_cannot_give_an_unknown_week_a_badge(self):
        windows=[dict(name='5小时',remaining=86),dict(self.windows[0],remaining=None)]
        self.assertIsNone(visible_quota_change(self.snapshot,windows,self.now))
        alert=dict(change=18,through=self.now,reset_at=self.deadline,plan='pro',comparison_version=2)
        self.assertIsNone(visible_anomaly(dict(quota_history=dict(anomaly=alert)),windows,self.now))
    def test_partial_stale_new_cycle_plan_change_and_missing_data_hide_reference(self):
        mutations=[lambda s:s.update(partial=True),lambda s:s.update(refresh_failed=True),
          lambda s:s['quota_history'].update(pending=True),lambda s:s['quota_history'].update(partial=True),
          lambda s:s['quota_history']['cycles'].pop(),lambda s:s['quota_history']['cycles'][0].update(through=self.now-901),
          lambda s:s['quota_history']['cycles'][0].update(closed=True),
          lambda s:s['quota_history']['cycles'][0].update(plan='plus'),
          lambda s:s['quota_history']['cycles'][0].update(drop=0),
          lambda s:s['quota_history']['cycles'][0].update(reset_at=self.deadline+3600)]
        for mutate in mutations:
            snapshot=copy.deepcopy(self.snapshot);mutate(snapshot)
            self.assertIsNone(visible_quota_change(snapshot,self.windows,self.now))
        self.assertIsNone(visible_quota_change(self.snapshot,[dict(self.windows[0],remaining=90)],self.now))
        self.assertIsNone(visible_quota_change(self.snapshot,[],self.now))
    def test_fifteen_stable_points_is_explicitly_preliminary_in_hover(self):
        self.snapshot['quota_history']['cycles'][0]['drop']=15
        badge=visible_quota_change(self.snapshot,self.windows,self.now)
        self.assertTrue(badge['preliminary']);self.assertIn('初步参考差异',badge['description'])
    def test_yellow_hover_names_baseline_and_explains_why_it_is_a_reference(self):
        current,previous=self.snapshot['quota_history']['cycles']
        current['comparison_reason']='上一周期的重置类型不同，暂不比较'
        previous['start']=self.now-86400
        badge=visible_quota_change(self.snapshot,self.windows,self.now)
        self.assertIn('重置类型不同',badge['description'])
        self.assertIn('开始的周期',badge['description'])
    def test_all_themes_and_custom_surfaces_keep_text_contrast_on_all_button_states(self):
        cases=[(key,None) for key in NAMES if key!='custom']
        cases += [('custom',dict(theme_surface='#fafafa',theme_ink='#222222',theme_accent='#305080')),
                  ('custom',dict(theme_surface='#141414',theme_ink='#eeeeee',theme_accent='#b470d0'))]
        for key,custom in cases:
            p=values(key,custom)
            for f in (0,.07,.14):
                self.assertGreaterEqual(contrast(p['referenceBadge'],mix(p['referenceBg'],p['ink'],f)),4.5,(key,f))
            self.assertNotEqual(p['referenceBg'],p['successBg']);self.assertNotEqual(p['referenceBg'],p['dangerBg'])
    def test_badge_no_approximation_same_size_click_route_and_theme_refresh(self):
        original=current();custom=dict(theme_accent=palette()['accent'],theme_surface=palette()['surface'],theme_ink=palette()['ink'])
        try:
            for expanded in (False,True):
                for five_hour in (False,True):
                    windows=([dict(name='5小时',remaining=30)]+self.windows) if five_hour else self.windows
                    badge=visible_quota_change(self.snapshot,self.windows,self.now)
                    card=QuotaSummary(windows,anomaly=badge,expanded=expanded);card.setFixedWidth(160 if expanded else 121);card.show();APP.processEvents()
                    try:
                        self.assertEqual(card.height(),105 if expanded else 102)
                        self.assertEqual(card.alert_badge.text(),'-14%');self.assertNotIn('≈',card.alert_badge.text())
                        self.assertIn('参考差异',card.alert_badge.toolTip())
                        self.assertTrue(card.rect().contains(card.alert_badge.geometry()))
                        called=[];card.anomalyRequested.connect(lambda:called.append(True))
                        QTest.mouseClick(card.alert_badge,Qt.MouseButton.LeftButton);self.assertEqual(called,[True])
                        for key in NAMES:
                            if key=='custom':continue
                            activate(key);card.refresh_theme_colors()
                            self.assertIn(palette()['referenceBg'],card.alert_badge.styleSheet())
                    finally:card.close();card.deleteLater();APP.processEvents()
        finally:activate(original,custom)
    def test_small_difference_has_no_card_badge(self):
        self.snapshot['quota_history']['cycles'][0].update(estimated_total=999,recent_reference_totals=[999,1001,1000])
        self.assertIsNone(visible_quota_change(self.snapshot,self.windows,self.now))

    def test_first_observed_point_can_show_yellow_at_99_percent(self):
        current=self.snapshot['quota_history']['cycles'][0]
        current.update(remaining=99,drop=1,estimated_total=None,reference_total=1200)
        badge=visible_quota_change(self.snapshot,[dict(self.windows[0],remaining=99)],self.now)
        self.assertEqual((badge['kind'],badge['change']),('reference',None))
        self.assertIn('已观察 1 / 15 个百分点',badge['description'])
        card=QuotaSummary(self.windows,anomaly=badge)
        self.assertEqual(card.alert_badge.text(),'观察中')
        self.assertEqual(card.alert_badge.property('quotaComparisonValue'),'观察中')
        card.deleteLater()

    def test_segment_badge_distinguishes_small_difference_and_no_prior_period(self):
        current,old=self.snapshot['quota_history']['cycles']
        current.update(segments=[],estimated_total=990,recent_reference_totals=[990,1000,990],
                       segment_comparison=dict(pairs=0,blocked='records',reason='本轮缺少速度档位记录'))
        small=visible_quota_change(self.snapshot,self.windows,self.now)
        self.assertEqual((small['status'],small['change']),('差异小',None))
        self.assertIn('不足 5%',small['hover_note'])
        self.snapshot['quota_history']['cycles'].pop()
        current.update(segment_comparison=dict(pairs=0,blocked='baseline',reason='当前账号还没有可对照的已结束周期'))
        pending=visible_quota_change(self.snapshot,self.windows,self.now)
        for expanded in (True,False):
            card=QuotaSummary(self.windows,expanded=expanded,anomaly=pending)
            self.assertEqual(card.alert_badge.text(),'待对照')
            self.assertEqual(card.alert_badge.property('quotaComparisonValue'),'待对照')
            self.assertIn('待对照',card.alert_badge.accessibleName())
            card.set_anomaly(small)
            self.assertEqual(card.alert_badge.text(),'差异小')
            self.assertEqual(card.alert_badge.property('quotaComparisonValue'),'-1.0%')
            card.deleteLater()

    def test_early_spike_and_direction_flip_hide_the_number(self):
        current,previous=self.snapshot['quota_history']['cycles']
        for drop,totals in ((5,[2230]),(14,[1100,1110,1140]),(15,[743,870,1115]),(18,[850,920,980]),(30,[730,735])):
            with self.subTest(drop=drop):
                current.update(drop=drop,estimated_total=totals[0],recent_reference_totals=totals)
                self.assertIsNone(visible_quota_change(self.snapshot,self.windows,self.now)['change'])
        current.update(drop=19,estimated_total=743,recent_reference_totals=[743,780,800])
        self.assertEqual(visible_quota_change(self.snapshot,self.windows,self.now)['change'],-25.7)
        previous['drop']=19
        self.assertIsNone(visible_quota_change(self.snapshot,self.windows,self.now)['change'])

if __name__=='__main__':unittest.main()
