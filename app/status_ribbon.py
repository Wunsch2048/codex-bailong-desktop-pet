"""Two continuous strokes on a 16 × 16 canvas, driven by the host's visible clock."""
import math
from functools import lru_cache
from typing import NamedTuple

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen

import theme_registry as themes


_K = 32
_BEATS = (1.42, 1.22, 1.44, 1.24, 1.30, 1.54)
_PROFILE = tuple((math.cos(i * math.pi / 40), math.sin(i * math.pi / 40)) for i in range(41))
_ACTIVE = frozenset(('think', 'work', 'reply'))
_DURATION = {'ask': .135, 'pause': .135, 'offline': .135, 'done': .19}

# Linear colour weights keep the same pose usable on the card and the pill,
# even during an interrupted morph. Black has no contribution to RGB.
_A, _B, _DIM, _ASK, _DONE, _ERR, _WHITE = tuple(
    tuple(float(i == j) for j in range(7)) for i in range(7)
)
_BLACK = (0.,) * 7


class Strand(NamedTuple):
    p: tuple
    w: float
    c: tuple


def _ease(x):
    x = max(0., min(1., x))
    return x * x * (3 - 2 * x)


def _blend(a, b, f):
    if a is b:
        return a
    return tuple(x + (y - x) * f for x, y in zip(a, b))


def _uniform(points):
    """Arc-length sampling lets every source morph into every destination."""
    lengths = [0.]
    x0, y0 = points[0]
    for x, y in points[1:]:
        lengths.append(lengths[-1] + math.hypot(x - x0, y - y0))
        x0, y0 = x, y
    result = []
    k = 1
    for j in range(_K + 1):
        pos = lengths[-1] * j / _K
        while k < len(lengths) - 1 and lengths[k] < pos:
            k += 1
        f = min(1., (pos - lengths[k - 1]) / (lengths[k] - lengths[k - 1] or 1.))
        a, b = points[k - 1]
        x, y = points[k]
        result.append((a + (x - a) * f, b + (y - b) * f))
    return tuple(result)


def _line(points, width, role):
    return Strand(_uniform(points), width, (role,) * 3)


def _arc(radius, start, span):
    # Equal angles on the same circle already give equal chord lengths.
    return tuple((8 + radius * math.cos(start + span * i / _K),
                  8 + radius * math.sin(start + span * i / _K)) for i in range(_K + 1))


_STATIC = {
    'idle': (_line([(2, 8), (8, 2.5), (14, 8)], 1.86, _DIM),
             _line([(2, 8), (8, 13.5), (14, 8)], 1.86, _DIM)),
    'other': (_line([(5.2, 12.3), (4, 14), (4, 11.7), (2.7, 11), (2, 9.6), (2, 5.4),
                     (2.6, 4), (3.8, 3.1), (5.2, 2.8), (10.9, 2.8), (12.4, 3.1),
                     (13.4, 4), (14, 5.4), (14, 9.1), (13.6, 10.6), (12.4, 11.6),
                     (10.9, 12.1), (5.2, 12.3)], 1.67, _DIM),
              _line([(6, 7.4), (10, 7.4)], 1.86, _DIM)),
    'ask': (_line([(8, 2.3), (8, 8.75)], 2.9, _ASK),
            _line([(8, 12.45), (8, 12.7)], 2.95, _ASK)),
    'done': (_line([(2.4, 3.3), (1.7, 4.3), (1.7, 11.8), (2.65, 12.8), (13.35, 12.8),
                    (14.3, 11.8), (14.3, 4.3), (13.6, 3.3), (2.4, 3.3)], 1.75, _DONE),
             _line([(2.55, 4.5), (8, 8.7), (13.45, 4.5)], 1.7, _DONE)),
    'pause': (_line([(5, 3.35), (5, 12.65)], 2.5, _DIM),
              _line([(11, 3.35), (11, 12.65)], 2.5, _DIM)),
    'offline': (_line(_arc(5.6, -.76, math.tau - .055), 1.78, _ERR),
                _line([(2.9, 13.1), (13.1, 2.9)], 2.1, _ERR)),
}
_SPLIT_IDLE = (_line([(8, 2.5), (2, 8), (8, 13.5)], 1.86, _DIM),
               _line([(8, 2.5), (14, 8), (8, 13.5)], 1.86, _DIM))


def _long_time(t):
    if t < 6:
        return t
    x = t - 6
    return 6 + .58 * x + .42 * (1 - math.exp(-x))


def _think(t):
    s = t % 8.16
    for n, h in enumerate(_BEATS):
        if s < h or n == 5:
            break
        s -= h
    v = max(0., min(1., (s / h - .09) / .79))
    f = v ** 3 * (10 + v * (6 * v - 15))
    phase = n * math.pi + .77 * s + (math.pi - .77 * h) * f
    x, y = math.cos(phase), math.sin(phase)
    z = 5.65 + .78 * y * y
    angle = -.544 + .19 * x - .17 * y
    cs, sn = math.cos(angle), math.sin(angle)
    back, front = [], []
    for c, s in _PROFILE:
        u, v = -z * c, s * x * (-6.7 * c + 2.17 * y)
        cx, cy = 8 + u * cs, 8 + u * sn
        dx, dy = v * sn, v * cs
        back.append((cx + dx, cy - dy))
        front.append((cx - dx, cy + dy))
    shade = _blend(_blend(_A, _B, .5 + .42 * x), _BLACK, .30)
    light = _blend(_blend(_A, _B, .5 - .42 * x), _WHITE, .12)
    return (Strand(_uniform(back), 2.04 - .32 * y * y, (_A, shade, _B)),
            Strand(_uniform(front), 2.38 - .32 * y * y, (_A, light, _B)))


def _work(t):
    u = t / 1.43 * math.tau
    swing = math.sin(2 * u)
    phi, span = u - .22 * swing + .66, 2.22 + .14 * swing
    arc = _arc(5.44, phi, span)
    return (Strand(arc, 2.43, (_A,) * 3),
            Strand(tuple((16 - x, 16 - y) for x, y in arc), 2.43, (_B,) * 3))


def _reply(t, still=False):
    u = (t + .34) % 1.38
    hold = 1 - _ease((u - 1.12) / .26)
    top = 13.35 if still else 8.7 + 4.65 * _ease((u - .03) / .36) * hold
    bottom = 9.9 if still else 6.15 + 4.31 * _ease((u - .34) / .44) * hold
    return (_line([(2.25, 5.15), (top, 5.15)], 2.46, _A),
            _line([(2.25, 10.85), (bottom, 10.85)], 2.46, _B))


_MOTIONS = {'think': _think, 'work': _work, 'reply': _reply}
_STILL = {**_STATIC, 'think': _think(.09), 'work': _work(0), 'reply': _reply(0, True)}
_START = {**_STATIC, **{k: fn(0) for k, fn in _MOTIONS.items()}}


def _assign(source, destination):
    """Pick the least travel among the two pairings and both directions."""
    def distance(p, q):
        # Preserve the study's accumulation order for symmetric paths.
        # Python's compensated sum can otherwise reverse a tied stroke.
        total = 0.
        for (x, y), (a, b) in zip(p[::2], q[::2]):
            dx, dy = x - a, y - b
            total += dx * dx + dy * dy
        return total

    def align(pair):
        cost = 0.
        result = []
        for s, d in zip(pair, destination):
            forward = distance(s.p, d.p)
            reverse = distance(s.p, d.p[::-1])
            cost += min(forward, reverse)
            result.append(Strand(s.p[::-1], s.w, s.c[::-1]) if reverse < forward else s)
        return cost, tuple(result)

    return min(align(source), align(source[::-1]), key=lambda v: v[0])[1]


def _morph(source, target, t, fold_chat):
    k = _ease(t)
    result = []
    for i, (a, b) in enumerate(zip(source, target)):
        if fold_chat:
            fold, drop = _ease(t / .80), _ease((t - .21) / .79)
            points = tuple((x + (8 - x) * fold, y + (12.6 - y) * drop if i
                            else y + (2.30 + (y - 2.8) * .58 - y) * fold) for x, y in a.p)
        else:
            points = tuple((x + (u - x) * k, y + (v - y) * k)
                           for (x, y), (u, v) in zip(a.p, b.p))
        colors = tuple(_blend(c, d, k) for c, d in zip(a.c, b.c))
        result.append(Strand(points, a.w + (b.w - a.w) * k, colors))
    return tuple(result)


class RibbonMotion:
    """Absolute time in seconds. Reuse the widget's freeze-adjusted clock."""
    def __init__(self, now):
        self.state = 'idle'
        self.since = now
        self.settle()

    def settle(self):
        self._span = 0.
        self._source = self._first = None
        self._fold_chat = False

    def set_state(self, key, now, animate=True):
        if key not in _START:
            key = 'offline'
        if key == self.state:
            return
        if animate:
            previous = self.state if now >= self.since + .24 else ''
            self._first = self.sample(now)
            source = _SPLIT_IDLE if (previous, key) == ('idle', 'pause') else self._first
            self._fold_chat = (previous, key) == ('other', 'ask')
            self._span = .17 if self._fold_chat else _DURATION.get(key, .23)
            self._source = source if self._fold_chat else _assign(source, _START[key])
        else:
            self.settle()
        self.state, self.since = key, now

    def transitioning(self, now):
        return self._source is not None and now < self.since + self._span

    def moving(self, now):
        return self.state in _ACTIVE or self.transitioning(now)

    def sample(self, now, *, still=False):
        if still:
            return _STILL[self.state]
        t = now - self.since
        if t <= 0:
            return self._first or _START[self.state]
        pose = _STATIC.get(self.state) or _MOTIONS[self.state](_long_time(t))
        if self.transitioning(now):
            return _morph(self._source, pose, t / self._span, self._fold_chat)
        return pose


@lru_cache(maxsize=2)
def _palette(revision, island):
    # The two approved study palettes. Other themes already define a
    # contrast-corrected pair for tiny, animated status marks.
    name = themes.current()
    p = themes.palette()
    if name == 'bailong' and not island:
        colors = ('#7460bb', '#13877b', '#706879', '#a45e07', '#177454', '#a74b53')
    elif name in ('bailong', 'night'):
        colors = ('#d19dff', '#ff92ce', '#c9bdce', '#ffcb76', '#6fe2b3', '#ffa68e')
    else:
        a, b, _ = themes.status_rgb(island)
        colors = (QColor(*a).name(), QColor(*b).name(), p['pillMuted' if island else 'muted'],
                  p['ringWarn' if island else 'warningText'], p['success'],
                  p['ringDanger' if island else 'danger'])
    bg, ink = (p['pill'], p['onPill']) if island else (p['surface'], p['ink'])
    return tuple(QColor(themes.readable(c, (bg,), ink, 3)).getRgb()[:3] for c in colors) + ((255, 255, 255),)


def _color(weights, palette):
    r = g = b = 0.
    for w, (x, y, z) in zip(weights, palette):
        if w:
            r += w * x
            g += w * y
            b += w * z
    return QColor(int(r + .5), int(g + .5), int(b + .5))


@lru_cache(maxsize=32)
def _path(points):
    path = QPainterPath()
    path.moveTo(*points[0])
    for x, y in points[1:]:
        path.lineTo(x, y)
    return path


def paint_ribbon(painter, pose, island=False):
    """Paint only the glyph, honouring the host's transform, opacity and clip."""
    palette = _palette(themes.revision(), bool(island))
    pen = QPen()
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.save()
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for points, width, colors in pose:
            a, b = points[0], points[-1]
            pen.setWidthF(width)
            if colors[0] == colors[1] == colors[2] or math.dist(a, b) <= .25:
                pen.setColor(_color(colors[1], palette))
            else:
                gradient = QLinearGradient(*a, *b)
                for i, weights in enumerate(colors):
                    gradient.setColorAt(i * .5, _color(weights, palette))
                pen.setBrush(gradient)
            path = _path(points)
            if path.isEmpty():
                painter.setPen(pen)
                painter.drawPoint(path.currentPosition())
            else:
                painter.strokePath(path, pen)
    finally:
        painter.restore()
