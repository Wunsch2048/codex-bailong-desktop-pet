"""One notification action, separate from both navigation and live status."""
from functools import lru_cache

from PySide6.QtCore import Qt, QRectF, QPointF, QEasingCurve, QSignalBlocker, QVariantAnimation
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QToolButton

from theme_registry import mix, palette, readable, revision
from typography import ui_font
from slot_motion import SlotMotion
import settings_controls


@lru_cache(maxsize=32)
def _tones(theme_revision, role, level):
    p = palette()
    bg = mix(p['surface'], p[role], (.12, .18, .24)[level])
    fg = readable(p[role], (bg, p['surface']), p['ink'], 4.5)
    return fg, bg


def tones(role, level=0):
    return _tones(revision(), role, level)


def compact_count(n):
    return str(n) if n < 100 else '99+'


class CompletionBadge(QToolButton):
    def __init__(self, indicator, parent):
        super().__init__(parent)
        self.indicator = indicator
        self._keys = ()
        self.count = None
        self.reveal = 0.
        self.roll = SlotMotion(self)
        self.visibility = QVariantAnimation(self)
        self.visibility.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.visibility.valueChanged.connect(self._advance)
        self.visibility.finished.connect(self._settle)
        self.setObjectName('mark_completions_read')
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedSize(44, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty('headerActionHint', '标为已读')
        self.pressed.connect(self._capture)
        self.clicked.connect(self._confirm)
        self.refresh()

    def _capture(self):
        if not self._keys:
            self._keys = tuple(self.indicator.unread)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._keys = ()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self._keys = ()

    def _confirm(self):
        keys, self._keys = self._keys, ()
        self.indicator.acknowledge_keys(keys)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return):
            if not event.isAutoRepeat():
                self.click()
            event.accept()
            return
        super().keyPressEvent(event)

    def refresh(self):
        count = len(self.indicator.unread)
        previous = self.count
        self.count = count
        if previous == count:
            return
        shown = bool(count)
        animate = self.parentWidget().isVisible() and settings_controls.motion_enabled()
        self.setEnabled(shown)
        if not count:
            self._keys = ()
            self.setProperty('headerActionHint', '')
            self.setAccessibleName('')
        else:
            tip = f'仅将 {count} 条完成提醒标为已读'
            self.setProperty('headerActionHint', '标为已读')
            self.setProperty('headerActionDetail', tip)
            self.setAccessibleName(tip)
            if self.text() != compact_count(count):
                old = self.roll.snapshot(self._number) if previous and animate else None
                self.setText(compact_count(count))
                self.roll.start(old, 160, distance=16, direction=1 if count > (previous or 0) else -1)
        if previous is None or not animate:
            self._settle()
            return
        if bool(previous) == shown:
            return
        start=self.reveal
        self.visibility.stop()
        self.show()
        # Qt re-evaluates a stopped animation at its old timestamp as soon
        # as duration changes. Never expose those intermediate settings.
        with QSignalBlocker(self.visibility):
            self.visibility.setCurrentTime(0)
            self.visibility.setDuration(155 if shown else 120)
            self.visibility.setStartValue(start)
            self.visibility.setEndValue(float(shown))
        settings_controls.play_animation(self.visibility)

    def _advance(self, value):
        self.reveal = float(value)
        self.update()

    def _settle(self):
        self.visibility.stop()
        self.reveal = float(bool(self.count))
        self.setVisible(bool(self.count))
        self.update()

    def hideEvent(self, event):
        # Height changes temporarily hide this child even while it owns a press.
        # Keep the press snapshot until release, never absorb newer turns.
        self.roll.finish()
        self.visibility.stop()
        self.reveal = float(bool(self.count))
        if not self.count and not self.isHidden():
            self.hide()
        super().hideEvent(event)

    def _number(self, p):
        p.setFont(ui_font(12, True))
        p.setPen(QColor(tones('success', 2 if self.isDown() else int(self.underMouse()))[0]))
        tw = QFontMetrics(p.font()).horizontalAdvance(self.text())
        p.drawText(QRectF((self.width()-tw-15)/2+14, 0, tw+2, self.height()), Qt.AlignmentFlag.AlignCenter, self.text())

    def paintEvent(self, event):
        if not self.reveal:
            return
        fg, bg = tones('success', 2 if self.isDown() else int(self.underMouse()))
        p = QPainter(self)
        if self.reveal<1.:
            p.setOpacity(self.reveal)
            dpr = self.devicePixelRatioF()
            p.translate(0, round(4*(1-self.reveal)*dpr)/dpr)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(ui_font(12, True))
        tw = QFontMetrics(p.font()).horizontalAdvance(self.text())
        width = min(self.width()-2, max(36, tw+22))
        box = QRectF((self.width()-width)/2, (self.height()-20)/2, width, 20)
        p.setPen(QPen(QColor(fg), 1) if self.hasFocus() else Qt.PenStyle.NoPen)
        p.setBrush(QColor(bg))
        p.drawRoundedRect(box, 7, 7)
        x, y = (self.width()-tw-15)/2, self.height()/2
        p.setPen(QPen(QColor(fg), 1.85, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(x, y), QPointF(x+3.5, y+3.5))
        p.drawLine(QPointF(x+3.5, y+3.5), QPointF(x+10, y-3.5))
        self.roll.paint(p, self._number)
        p.end()
