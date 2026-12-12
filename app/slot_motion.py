"""Replace a small, fixed piece of text without moving its hit target."""
from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QPainter, QPixmap

import settings_controls
from theme_registry import revision


class SlotMotion:
    """Keep only the visible outgoing ink, including a partially completed roll."""
    def __init__(self, owner):
        self.owner = owner
        self.previous = None
        self.progress = 1.
        self.animation = QVariantAnimation(owner)
        self.animation.setStartValue(0.)
        self.animation.setEndValue(1.)
        self.animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self.animation.valueChanged.connect(self.advance)
        self.animation.finished.connect(self.finish)

    def advance(self, value):
        if self.previous is None:
            return
        self.progress = float(value)
        self.owner.update()

    def finish(self):
        self.animation.stop()
        self.previous = None
        self.progress = 1.
        self.owner.update()

    def snapshot(self, paint):
        # Draw directly into our tiny transparent raster. Grabbing a QWidget
        # here can flush unrelated children of the layered native window.
        if not self.owner.isVisible() or not settings_controls.motion_enabled():
            return None
        dpr = self.owner.devicePixelRatioF()
        pm = QPixmap(self.owner.size()*dpr)
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        try:
            p.setFont(self.owner.font())
            self.paint(p, paint)
        finally:
            p.end()
        return pm

    def prepare(self, previous, *, distance=None, direction=1):
        """Use advance/finish directly when a parent page owns the clock."""
        if previous is None or not self.owner.isVisible() or not settings_controls.motion_enabled():
            self.finish()
            return
        self.animation.stop()
        self.previous = previous
        self.theme = revision()
        self.progress = 0.
        self.distance = distance or self.owner.height()
        self.direction = direction
        self.owner.update()

    def start(self, previous, duration=180, *, distance=None, direction=1):
        self.prepare(previous, distance=distance, direction=direction)
        if self.previous is None:
            return
        self.animation.setDuration(duration)
        settings_controls.play_animation(self.animation)

    def paint(self, p, paint):
        if self.previous is None or self.progress >= 1.:
            paint(p)
            return
        dpr = self.owner.devicePixelRatioF()
        if revision() != self.theme or self.previous.devicePixelRatioF() != dpr:
            paint(p)
            return
        # Snap both strips to the same device-pixel seam. Only translate
        # unscaled glyphs, never blend one line of text over another.
        travel = round(self.distance*dpr)/dpr
        offset = round(self.progress*self.distance*dpr)/dpr
        clip = QRectF(0, (self.owner.height()-travel)/2, self.owner.width(), travel)
        p.save()
        p.setClipRect(clip, Qt.ClipOperation.IntersectClip)
        p.drawPixmap(QPointF(0, -self.direction*offset), self.previous)
        p.translate(0, self.direction*(travel-offset))
        p.setClipRect(clip, Qt.ClipOperation.IntersectClip)
        paint(p)
        p.restore()
