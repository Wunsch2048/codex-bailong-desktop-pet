"""The quota details use the system zone at each reset instant."""
from datetime import datetime, timezone
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QDateTime, QLocale, QTimeZone, QVariantAnimation
from PySide6.QtWidgets import QApplication, QLabel

from detail_sections import DetailsTabs, quota_reset_subtitle


APP = QApplication.instance() or QApplication([])


def utc_stamp(month):
    return datetime(2030, month, 15, 12, tzinfo=timezone.utc).timestamp()


class QuotaDetailTimeTests(unittest.TestCase):
    def test_both_windows_follow_reset_instant_across_daylight_saving(self):
        zone = QTimeZone(b'America/Denver')
        if not zone.isValid():
            self.skipTest('system time-zone data unavailable')
        windows = [dict(name=name, remaining=60, resetsAt=utc_stamp(month))
                   for name, month in [('5小时', 1), ('一周', 7)]]
        bubble = SimpleNamespace(windows=windows, quota_caption='', token_snapshot=None,
                                 reset_snapshot=None, reset_feed_error='', detail_tab='quota',
                                 show_explanations=lambda: None,
                                 size_transition=SimpleNamespace(animation=QVariantAnimation()))
        with patch.object(QTimeZone, 'systemTimeZone', return_value=zone), patch('quota_summary_data.time.time', return_value=utc_stamp(1)-100):
            tabs = DetailsTabs(bubble)
        try:
            labels = {label.text() for label in tabs.widget(0).findChildren(QLabel)}
            for prefix, month in [('01月15日 05:00', 1), ('07月15日 06:00', 7)]:
                date = QDateTime.fromSecsSinceEpoch(int(utc_stamp(month)), zone)
                name = zone.displayName(date, QTimeZone.NameType.LongName, QLocale.system())
                self.assertIn(f'{prefix} 重置 / {name}', labels)
            self.assertGreater(tabs.content_height(0, 236), 0)
        finally:
            tabs.close()
            tabs.deleteLater()

    def test_missing_and_expired_states_do_not_show_a_timezone(self):
        self.assertEqual(quota_reset_subtitle(dict(reset_at=None, expired=False)), '重置时间未提供')
        self.assertEqual(quota_reset_subtitle(dict(reset_at=utc_stamp(1), expired=True)), '重置时间已到 / 等待刷新')

    def test_missing_name_keeps_local_time_and_utc_offset(self):
        stamp = utc_stamp(1)
        with patch.object(QTimeZone, 'systemTimeZone', return_value=QTimeZone()), patch.object(QTimeZone, 'displayName', return_value=''):
            actual = quota_reset_subtitle(dict(reset_at=stamp, expired=False))
        local = QDateTime.fromSecsSinceEpoch(int(stamp), QTimeZone(QTimeZone.Initialization.LocalTime))
        self.assertEqual(actual, local.toString('MM月dd日 HH:mm')+' 重置 / UTC'+local.toString('ttt'))
