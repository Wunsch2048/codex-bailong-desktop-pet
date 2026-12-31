"""Lightweight motion mark. Two calibrated theme tones, no gloss or outlines."""
import math
from functools import lru_cache

from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QBrush

import theme_registry as themes

# Second ink is tuned independently of the theme's warning/success colours.
SECOND_INK = {
    'bailong': '#9c78bf',
    'mist': '#3c92c3',
    'jade': '#2d9e7e',
    'amber': '#df7378',
    'night': '#aa94ed',
    'cyber': '#74d5cf',
    'starfield': '#c57946',
    'division': '#e68a40',
}


def _mix(a,b,f):
    if f<=0:return a
    if f>=1:return b
    return QColor(round(a.red()+(b.red()-a.red())*f),
                  round(a.green()+(b.green()-a.green())*f),
                  round(a.blue()+(b.blue()-a.blue())*f))


@lru_cache(maxsize=4)
def _palette(revision, island):
    p=themes.palette()
    bg, ink = (p['pill'], p['onPill']) if island else (p['surface'],p['ink'])
    base = p['pillAccent' if island else 'accentText']
    def readable(c, ratio=3.):
        return QColor(themes.readable(c, (bg,), ink, ratio))
    second=SECOND_INK.get(themes.current(), p['accent'])
    if island:
        second=themes.mix(second,ink,.40)
    first=readable(themes.mix(base,ink,.21),4.2)
    if themes.current()=='custom':
        second=themes.mix(second, '#6dadd3' if QColor(second).hsvHue()<235 else '#cd79ac', .5)
    return (first,readable(second),readable(p['warning']),readable(p['danger']),
            readable(p['success']),QColor(bg))


def _brush(a,b,colors):
    if abs(a[0]-b[0])+abs(a[1]-b[1])<.1:return QBrush(colors[0])
    g=QLinearGradient(*a,*b)
    for i,c in enumerate(colors):g.setColorAt(i/(len(colors)-1),c)
    return QBrush(g)


def _line(p,points,color,w):
    path=QPainterPath()
    path.moveTo(*points[0])
    for pt in points[1:]:path.lineTo(*pt)
    p.strokePath(path,QPen(QBrush(color),w,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap,Qt.PenJoinStyle.RoundJoin))


def _dot(p,x,y,r,color):
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawEllipse(QPointF(x,y),r,r)


def _surface(strand):
    """Project a continuously varying tube, retaining its tangent at each end."""
    points, width, depths, taper = strand
    n = len(points) - 1
    loop = math.dist(points[0], points[-1]) < .02
    left = points[-2] if loop else points[0]
    right = points[1] if loop else points[-1]
    normal = []
    spread = .104 + .091 * max(0., 1.-taper/.16)
    for i, ((ax, ay), (bx, by), z) in enumerate(zip((left,) + points, points[1:] + (right,), depths)):
        dx, dy = bx - ax, by - ay
        size = width * (.48 + spread * z) * (1. - taper * .85 * (1. - i/n)**1.25)
        scale = size / max(.0001, math.hypot(dx, dy))
        normal.append((dy * scale, -dx * scale))
    return points, normal, loop


def _side(path, points):
    # Interpolate through every other sample, including at fractional DPI.
    ax, ay = points[0]
    for (x,y), (bx,by) in zip(points[1::2], points[2::2]):
        path.quadTo(2*x-.5*(ax+bx), 2*y-.5*(ay+by), bx, by)
        ax, ay = bx, by


def _skin(points, normals, size, closed):
    path = QPainterPath()
    path.reserve(2*len(points)+10)
    path.setFillRule(Qt.FillRule.WindingFill)
    outer = [(x+nx*size, y+ny*size) for (x,y),(nx,ny) in zip(points, normals)]
    inner = [(x-nx*size, y-ny*size) for (x,y),(nx,ny) in zip(points, normals)]
    inner.reverse()
    path.moveTo(*outer[0])
    _side(path, outer)
    if closed:
        path.closeSubpath()
        path.moveTo(*inner[0])
    else:
        nx, ny = normals[-1]
        a, b = outer[-1]
        u, v = inner[0]
        w = size * 4 / 3
        path.cubicTo(a - w*ny, b + w*nx, u - w*ny, v + w*nx, u, v)
    _side(path, inner)
    if not closed:
        nx, ny = normals[0]
        a, b = inner[-1]
        u, v = outer[0]
        path.cubicTo(a + w*ny, b - w*nx, u + w*ny, v - w*nx, u, v)
    path.closeSubpath()
    return path


def _ribbons(p,body,ink,light):
    if body.joined():
        # A closed contour has one gradient and one fill. Joining the samples
        # before computing tangents also removes cap seams at both poles.
        a,b=body.strands
        joined=a._replace(p=a.p+b.p[1:],z=a.z+b.z[1:])
        points, normals, closed = _surface(joined)
        p.fillPath(_skin(points,normals,.56,closed),_brush(a.p[0],a.p[-1],(light,ink)))
        return
    for i, strand in enumerate(body.strands):
        points, normals, closed = _surface(strand)
        n=len(points)-1
        if i and body.ask>.93:
            _dot(p,*points[n//2],.80,ink)
            continue
        colors=(light,ink) if not i else (ink,light)
        brush=_brush(points[0],points[-1],colors)
        width=.56 - .17*body.ask
        p.fillPath(_skin(points,normals,width,closed),brush)


def _secondary(p,echo,signals,colors):
    ink,light,warn,error,ok,back=colors
    if echo.radius>.05:
        x,y,r,dx,dy,twin=echo
        p.save()
        p.translate(8,8)
        p.scale(.63,.63)
        p.translate(-8,-8)
        if twin>.01:
            _dot(p,x-dx,y-dy,r*twin,light)
        elif dx or dy:
            _line(p,((x-dx,y-dy),(x,y)),ink,r*1.35)
        _dot(p,x,y,r,ink)
        p.restore()
    scale=max(signals)
    if scale<.03:return
    p.save()
    p.translate(12.37,12.12)
    p.scale(.82+.18*scale,.82+.18*scale)
    p.setOpacity(p.opacity()*min(1.,scale*1.54))
    ask,err,done=signals
    accent=warn if ask==scale else error if err==scale else ok
    _dot(p,0,0,3.06,back)
    _dot(p,0,0,2.50,accent)
    symbol=QColor('#ffffff') if themes.luminance(accent.name())<.38 else QColor('#222028')
    if done==scale:_line(p,((-1.15,.06),(-.37,.84),(1.24,-.93)),symbol,.83)
    elif err==scale:_line(p,((-.95,.95),(.95,-.95)),symbol,.9)
    else:
        _line(p,((0,-1.30),(0,.03)),symbol,.9)
        _dot(p,0,1.22,.47,symbol)
    p.restore()


def paint_ribbon(p,pose,island=False):
    p.save()
    try:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        colors=_palette(themes.revision(),bool(island))
        primary,second,warn,danger,ok,bg=colors
        b=pose.body
        ink=_mix(_mix(primary,warn,b.ask),danger,b.error)
        light=_mix(_mix(second,warn,b.ask),danger,b.error*.75)
        r=b.radius
        if b.ask>.01:
            pulse=.23+.47*b.aperture
            glow=QColor(ink)
            glow.setAlphaF(max(0.,min(1.,pulse*b.ask)))
            p.setPen(QPen(glow,.97))
            p.setBrush(Qt.BrushStyle.NoBrush)
            radius=5.36+b.aperture*.62
            p.drawEllipse(QPointF(8,8),radius,radius)
        c = _mix(ink,ok,b.done)
        l = _mix(light,ok,b.done*.7)
        if b.orb >= 1.:
            arc=b.strands[0].p
            p.setPen(QPen(_brush(arc[0],arc[-1],(l,c)),1.28))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(8,8),r,r)
        else:
            _ribbons(p,b,c,l)
        if b.orb>b.done:
            _dot(p,8+b.aperture,8,(b.orb-b.done)*(1.08+b.aperture*.22),c)
        if b.done>.01:
            p.save()
            p.setOpacity(p.opacity()*b.done)
            _line(p,((5.56,8.06),(7.36,9.78),(10.61,6.42)),c,1.27)
            p.restore()
        _secondary(p,pose.echo,pose.signals,colors)
    finally:
        p.restore()
