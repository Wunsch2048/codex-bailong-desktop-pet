import os,time,unittest
os.environ['QT_QPA_PLATFORM']='offscreen'
from unittest.mock import patch
from PySide6.QtCore import QRectF,QAbstractAnimation
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication,QWidget
from number_roll import NumberRoll
from quota_summary import TodayTokens
from live_rate_ui import LiveRateCard

APP=QApplication.instance() or QApplication([])

class RollTests(unittest.TestCase):
    def setUp(self):self.widget=QWidget();self.widget.show();APP.processEvents();self.roll=NumberRoll(self.widget)
    def tearDown(self):self.widget.close();self.widget.deleteLater();APP.processEvents()
    def test_direction_and_only_latest_pending(self):
        r=self.roll;r.snap('10',10);r.set('20',20);self.assertEqual(r.direction,1)
        r.set('30',30);r.set('40',40);self.assertEqual(r.pending,('40',40))
        r.animation.setCurrentTime(180);self.assertEqual(r.target,'40');r.animation.setCurrentTime(180)
        r.set('5',5);self.assertEqual(r.direction,-1)
    def test_unchanged_rounded_number_has_no_animation(self):
        r=self.roll;r.snap('90.52M',90520000);r.set('90.52M',90520001)
        self.assertEqual(r.animation.state(),QAbstractAnimation.State.Stopped)
    def test_digit_roll_duration_is_bounded_and_carries_land(self):
        roll=self.roll;roll.digits=True
        for old,new in (('90.52M','90.53M'),('90.32M','90.52M'),('99.98M','100.02M')):
            roll.snap(old,float(old[:-1]));roll.set(new,float(new[:-1]))
            self.assertTrue(320<=roll.animation.duration()<=420)
            for clock,lower,upper in ((.25,.12,.22),(.50,.45,.55),(.75,.78,.88)):
                roll.advance(clock)
                self.assertTrue(lower<=roll.progress<=upper)
            roll.animation.setCurrentTime(roll.animation.duration())
            self.assertEqual(roll.current,new)

    def test_performance_hidden_unknown_and_unit_switch_snap(self):
        r=self.roll;r.digits=True;r.snap('99.99K',99999);r.set('100.00K',100000,animate=False)
        self.assertEqual(r.current,'100.00K')
        with patch('number_roll.motion_enabled',return_value=False):r.set('101.00K',101000)
        self.assertEqual(r.current,'101.00K');r.set('1.00M',1000000);self.assertEqual(r.current,'1.00M')
        r.set('—',None);self.assertEqual(r.current,'—')
    def test_independent_digits_keep_dot_and_unit_fixed(self):
        r=self.roll;r.digits=True;r.snap('90.52M',90520000);r.set('90.53M',90530000);r.advance(.5)
        class Recorder:
            def __init__(self):self.calls=[];self.clips=[]
            def font(self):return QFont()
            def save(self):pass
            def restore(self):pass
            def setClipRect(self,rect,*args):self.clips.append(QRectF(rect))
            def opacity(self):return .8
            def setOpacity(self,value):pass
            def drawText(self,rect,flags,text):self.calls.append((text,rect.y(),rect.x()))
        p=Recorder();r.paint(p,QRectF(0,0,100,20))
        moving=[text for text,y,x in p.calls if y!=0];self.assertEqual(set(moving),{'2','3'})
        self.assertGreater(p.clips[-1].top(),p.clips[0].top())
        self.assertLess(p.clips[-1].bottom(),p.clips[0].bottom())
        self.assertTrue(all(y==0 for text,y,x in p.calls if text in '90.5M'))
    def test_roll_draws_intermediate_digits_in_both_directions(self):
        from PySide6.QtGui import QImage,QPainter
        from unittest.mock import Mock
        roll=self.roll;roll.digits=True;roll.allow_decrease=True
        for start,end,direction in ((1,6,1),(6,1,-1)):
            roll.snap(str(start),start);roll.set(str(end),end)
            self.assertEqual(roll.direction,direction)
            self.assertEqual(roll.digit_tracks,{0:5})
            painter=Mock(spec=QPainter)
            painter.device.return_value=QImage(120,20,QImage.Format.Format_ARGB32)
            painter.font.return_value=QFont()
            painter.opacity.return_value=1.
            rect=QRectF(0,0,100,20)
            for step in range(1,5):
                roll.progress=step/5
                painter.reset_mock()
                roll.paint(painter,rect)
                centered=[call.args[2] for call in painter.drawText.call_args_list if abs(call.args[0].y())<.001]
                self.assertEqual(centered,[str(start+step*direction)])
            roll.animation.setCurrentTime(roll.animation.duration())
            self.assertEqual(roll.current,str(end))

    def test_rate_grouping_keeps_digit_places_and_limits_whole_turns(self):
        self.assertEqual(NumberRoll.tracks('1.0','6.0'),{2:5})
        self.assertEqual(NumberRoll.tracks('1,001.1','1,006.6'),{0:5,2:5})
        self.assertLessEqual(max(NumberRoll.tracks('1.1','9,876.2').values()),13)

    def test_hide_lands_latest_value_and_stops_clock(self):
        card=LiveRateCard();card.show();APP.processEvents();card.set_data(dict(rate=10));card.set_data(dict(rate=20));card.set_data(dict(rate=30));card.hide()
        self.assertEqual(card.roll.current,'30.0');self.assertEqual(card.animation.state(),QAbstractAnimation.State.Stopped);card.deleteLater()
    def test_today_accepts_live_count_and_ignores_yesterdays_overlay(self):
        from datetime import datetime
        day=datetime.now().strftime('%Y-%m-%d');snap=dict(month=day[:7],days={day:90520000});card=TodayTokens(snap);card.show();APP.processEvents()
        card.set_data(snap,live=dict(day=day,count=90530000));self.assertEqual(card.data['count'],90530000);self.assertEqual(card.roll.target,'90.53M')
        card.hide();self.assertEqual(card.roll.current,'90.53M');card.set_data(snap,live=dict(day='2000-01-01',count=1));self.assertEqual(card.data['count'],90520000);card.deleteLater()
    def test_live_receipt_updates_only_footer_and_reused_card_keeps_latest_value(self):
        from compact_bubble import CompactBubble
        from datetime import datetime
        b=CompactBubble();b.show();APP.processEvents();day=datetime.now().strftime('%Y-%m-%d')
        b.token_snapshot=dict(month=day[:7],days={day:90520000});b.redraw();APP.processEvents();card=b.today_tokens_card
        receipt=dict(day=day,count=90530000,generation=1,revision=2)
        with patch.object(b,'redraw',side_effect=AssertionError('live-only rebuild')):
            b.set_live_today(receipt);self.assertEqual(card.data['count'],90530000)
            b.set_live_today(dict(receipt,count=1,revision=1));self.assertEqual(card.data['count'],90530000)
        b.expanded=True;b.redraw();APP.processEvents();self.assertIs(b.today_tokens_card,card);self.assertEqual(card.data['count'],90530000)
        b.close();b.deleteLater();APP.processEvents()
    def test_partial_footer_keeps_full_numbers_across_widths_and_carries(self):
        from datetime import date
        day=date.today().isoformat()
        def snapshot(count,partial=True):
            return dict(month=day[:7],days={day:count},partial=partial)
        for expanded,width in ((False,121),(False,124),(False,139),(False,158),(True,168),(True,212)):
            with self.subTest(expanded=expanded,width=width):
                card=TodayTokens(snapshot(949330000));card.compact=True;card.expanded=expanded
                card.setFixedSize(width,24 if expanded else 22);card.show();APP.processEvents()
                try:
                    card.grab()
                    self.assertEqual(''.join(a for a,b,rect in reversed(card.roll._slots)),'949.33M')
                    self.assertIn('部分日志暂不可读',card.accessibleDescription())
                    for count,text in ((999990000,'999.99M'),(1000000000,'1000.00M'),(9999990000,'9999.99M')):
                        card.set_data(snapshot(count))
                        self.assertEqual(card.roll.animation.state(),QAbstractAnimation.State.Running)
                        card.roll.animation.setCurrentTime(130)
                        card.set_data(snapshot(count,False))
                        self.assertEqual(card.roll.animation.currentTime(),130)
                        self.assertFalse(card.toolTip())
                        card.grab()
                        slots=card.roll._slots
                        self.assertEqual(''.join(b for a,b,rect in reversed(slots)),text)
                        self.assertGreaterEqual(min(rect.left() for a,b,rect in slots),card.roll._paint_rect.left())
                        card.roll.animation.setCurrentTime(card.roll.animation.duration())
                    card.set_data(snapshot(949330000))
                    self.assertEqual(card.roll.current,'949.33M')  # corrections still settle immediately
                finally:card.close();card.deleteLater()

    def test_partial_footer_uses_the_custom_hint_and_clears_it_on_recovery(self):
        from compact_bubble import CompactBubble
        from datetime import date
        import weakref
        day=date.today().isoformat()
        b=CompactBubble();b.token_snapshot=dict(month=day[:7],days={day:949330000},partial=True)
        b.redraw();b.show();b.size_transition.complete();APP.processEvents()
        try:
            card=b.today_tokens_card;hints=b.inline_explanations
            hints.target=weakref.ref(card);hints._show()
            self.assertTrue(hints.popup.isVisible())
            self.assertIn('部分日志暂不可读',hints.popup.subtitle)
            card.set_data(dict(b.token_snapshot,partial=False))
            self.assertFalse(hints.popup.isVisible())
            self.assertNotIn('部分日志',card.accessibleDescription())
        finally:b.close();b.deleteLater();APP.processEvents()
    def test_digit_layout_matches_natural_text_width_even_for_narrow_ones(self):
        from PySide6.QtGui import QImage,QPainter,QFontMetricsF
        from typography import ui_font
        r=self.roll;r.digits=True;r.snap('111.11M',111110000)
        image=QImage(120,20,QImage.Format.Format_ARGB32);p=QPainter(image);p.setFont(ui_font(12,True));r.paint(p,QRectF(0,0,100,20));fm=QFontMetricsF(p.font(),p.device());p.end()
        left=min(rect.left() for a,b,rect in r._slots);self.assertAlmostEqual(100-left,fm.horizontalAdvance('111.11M'))
    def test_status_rebuild_preserves_both_rolls_then_real_hide_stops_them(self):
        self.assert_rolls_survive_status_rebuild(expanded=False)

    def test_expanded_status_rebuild_preserves_both_rolls_then_real_hide_stops_them(self):
        self.assert_rolls_survive_status_rebuild(expanded=True)

    def assert_rolls_survive_status_rebuild(self,expanded):
        from compact_bubble import CompactBubble
        from datetime import datetime
        b=CompactBubble();b.expanded=expanded;b.show();APP.processEvents();day=datetime.now().strftime('%Y-%m-%d')
        b.token_snapshot=dict(month=day[:7],days={day:90520000});b.live_output_rate=dict(rate=10);b.redraw();APP.processEvents()
        today=b.today_tokens_card;live=b.live_rate_card
        today.set_data(dict(month=day[:7],days={day:90530000}));b.token_snapshot=dict(month=day[:7],days={day:90530000})
        b.live_output_rate=dict(rate=20);live.set_data(b.live_output_rate)
        for card in (today,live):card.roll.animation.setCurrentTime(60)
        for repeat in range(3):
            b.redraw();APP.processEvents()
            for card in (today,live):
                self.assertEqual(card.roll.animation.state(),QAbstractAnimation.State.Running)
                self.assertGreaterEqual(card.roll.animation.currentTime(),60);self.assertNotEqual(card.roll.current,card.roll.target)
        self.assertTrue(today.roll.digits)
        self.assertEqual(today.roll.direction,1)
        self.assertTrue(live.roll.digits)
        self.assertEqual(live.roll.direction,1)
        live.animation.setCurrentTime(live.animation.duration())
        live.set_data(dict(rate=15))
        self.assertEqual(live.roll.direction,-1)
        self.assertEqual(live.animation.state(),QAbstractAnimation.State.Running)
        self.assertEqual((live.roll.current,live.roll.target),('20.0','15.0'))
        b.hide();APP.processEvents()
        for card in (today,live):self.assertEqual(card.roll.animation.state(),QAbstractAnimation.State.Stopped)
        b.close();b.deleteLater();APP.processEvents()

    def test_normal_snapshot_reuses_cards_and_does_not_rebuild_unchanged_chart(self):
        self.assert_snapshot_reuses_cards(expanded=False)

    def test_expanded_snapshot_reuses_cards_when_details_are_unchanged(self):
        self.assert_snapshot_reuses_cards(expanded=True)

    def assert_snapshot_reuses_cards(self,expanded):
        from compact_bubble import CompactBubble
        from datetime import datetime
        b=CompactBubble();b.expanded=expanded;b.show();APP.processEvents()
        try:
            day=datetime.now().date().isoformat()
            b.token_snapshot=dict(month=day[:7],days={day:90520000});b.redraw();APP.processEvents()
            deck=b.deck;quota=b.quota_summary_card;plot=deck.pages['tokens'].plot
            today=b.today_tokens_card;live=b.live_rate_card
            b.set_live_today(dict(day=day,count=90530000,generation=1,revision=1))
            with patch.object(b,'redraw',side_effect=AssertionError('snapshot rebuilt the card')),patch('token_charts.usage_series',side_effect=AssertionError('unchanged series recomputed')):
                b.token_snapshot=dict(b.token_snapshot,checked=time.time())
                self.assertTrue(b.refresh_token_snapshot())
            self.assertIs(b.deck,deck);self.assertIs(b.quota_summary_card,quota)
            self.assertIs(b.today_tokens_card,today);self.assertIs(b.live_rate_card,live)
            self.assertEqual(today.roll.target,'90.53M')
            self.assertEqual(today.roll.animation.state(),QAbstractAnimation.State.Running)
            b.token_snapshot=dict(b.token_snapshot,days={day:90600000})
            self.assertTrue(b.refresh_token_snapshot())
            self.assertEqual(plot.series['total'],90600000)
            if expanded:
                b.token_snapshot=dict(b.token_snapshot,all_total=90600000)
                self.assertFalse(b.refresh_token_snapshot())
        finally:b.close();b.deleteLater();APP.processEvents()

    def test_today_sample_during_preparation_is_delivered_at_handoff(self):
        from compact_bubble import CompactBubble
        from datetime import datetime
        b=CompactBubble();b.show();APP.processEvents()
        try:
            day=datetime.now().date().isoformat()
            b.token_snapshot=dict(month=day[:7],days={day:90520000});b.redraw();APP.processEvents()
            b.size_transition.begin()
            b.set_live_today(dict(day=day,count=90530000,generation=1,revision=1))
            b.set_live_today(dict(day=day,count=90540000,generation=1,revision=2))
            self.assertEqual(b.today_tokens_card.data['count'],90520000)
            b.size_transition.commit();b.size_transition.complete();b.size_transition.release_landing()
            self.assertEqual(b.today_tokens_card.data['count'],90540000)
            self.assertEqual(b.today_tokens_card.roll.target,'90.54M')
            self.assertEqual(b.today_tokens_card.roll.animation.state(),QAbstractAnimation.State.Running)
        finally:b.close();b.deleteLater();APP.processEvents()

