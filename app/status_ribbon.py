"""One projected, articulated stroke on the card's freeze-adjusted visual clock."""
import math
from math import cos, sin, tau, pi
from typing import NamedTuple

from status_ink import paint_ribbon

KEYS = ('idle','think','other','work','reply','ask','done','pause','offline')
N = 16
_U = tuple(i / N for i in range(N + 1))
_HALF = tuple((cos(u*pi),sin(u*pi)) for u in _U)
_FLAT = (0.,)*(N+1)
# One 136-degree arc, sampled once. Its opposite is an exact reflection.
_WORK_ARC = tuple((5.10*cos(a),5.10*sin(a)) for a in ((u-.5)*2.38 for u in _U))


class Strand(NamedTuple):
    p: tuple                  # Centre line projected in the local 16-unit square.
    w: float                  # Diameter at the front of the sweep.
    z: tuple                  # Depth, positive towards the viewer.
    taper: float = 0.


class Body(NamedTuple):
    strands: tuple
    radius: float = 0.        # The loop gathers as it comes to rest.
    aperture: float = 0.
    done: float = 0.
    ask: float = 0.
    error: float = 0.
    orb: float = 0.

    def joined(self):
        a,b=self.strands
        return (math.dist(a.p[0],b.p[-1])<.001 and math.dist(b.p[0],a.p[-1])<.001
                and abs(a.w-b.w)<.001 and not a.taper and not b.taper)


class Echo(NamedTuple):
    x: float = 8.
    y: float = 8.
    radius: float = 0.
    dx: float = 0.
    dy: float = 0.
    twin: float = 0.


_NO_ECHO = Echo()

# Inside the rotating execution ring, keep the secondary role legible
# without a second orbit. The positions are local to the inset painter.
_WORK_INSETS = {
    'work': Echo(radius=1.38),
    'think': Echo(9.,7.,1.29,2.,-2.,.73),
    'reply': Echo(9.30,8.,1.08,2.60,0.,.86),
    'other': Echo(radius=1.03),
}


class Pose(NamedTuple):
    body: Body
    echo: Echo = _NO_ECHO
    # Discrete signal strengths preserve meaning during interruption.
    signals: tuple = (0.,0.,0.)


def _ease(v):
    v = min(1.,max(0.,v))
    return v*v*(3.-2.*v)


def _coils(t, waiting=False):
    """Project one soft, tilted loop, opening it sideways while chats confer."""
    if waiting:
        tempo = .81*t
        angle = -.13 + .12*sin(tempo)
        depth = .47 + .09*sin(.74*tempo)
        amp = .15
        gap = .34 + .10*cos(tempo)
    else:
        tempo = 2.67*t + .64*sin(1.95*t) + .21*sin(1.14*t)
        angle = -.60 + .42*sin(tempo*.53) + t*.29
        depth = .46 + .09*cos(.61*tempo)
        amp = .35 + .14*sin(tempo*.68)
        gap = 0.
    c, s = cos(angle), sin(angle)
    tilt = math.sqrt(1.-depth*depth)
    strands = []
    for i in range(2):
        pts, zs = [], []
        for u in _U:
            a = (i-.5)*pi + gap + (pi-2*gap)*u
            z = .55*sin(2*a-tempo*.82)+.34*sin(a+.71*tempo)
            r = 5.13 + amp*sin(3*a+tempo) + .44*cos(2*a-.81*tempo) + .19*sin(4*a+tempo*.48)
            x, y = r*cos(a), r*tilt*sin(a)+depth*(.79*cos(2*a+tempo*.39)+.51*z)
            if waiting:
                x += (.26 if i==0 else -.26)
            pts.append((8+c*x-s*y, 8+s*x+c*y))
            zs.append(z)
        strands.append(Strand(tuple(pts),2.65 if waiting else 2.84,tuple(zs)))
    return Body(tuple(strands))


def _execution(t):
    """Turn one balanced pair of arcs, keeping the centre, gaps and weights fixed."""
    angle = tau*((t/1.30) % 1.)
    c,s = cos(angle),sin(angle)
    points = tuple((8+c*x-s*y,8+s*x+c*y) for x,y in _WORK_ARC)
    arc = Strand(points,3.08,_FLAT,.62)
    return Body((arc,arc._replace(p=tuple((16-x,16-y) for x,y in points))))


def _reply(t):
    heading = 3.35*t + .08*sin(2.9*t)
    wobble = .22*sin(1.3*t)
    ca,sa = cos(wobble-.36),sin(wobble-.36)
    flatten = .79+.04*sin(t*1.7)
    span = 2.74+.04*sin(t*2.8)
    parts=[]
    for i in range(2):
        pts,zs=[],[]
        for u in _U:
            a = heading + i*pi + (u-.5)*span
            z = sin(a)
            r = 5.18+.16*sin(a*2+t*1.7)
            x,y = r*cos(a),r*flatten*z
            pts.append((8+ca*x-sa*y,8+sa*x+ca*y))
            zs.append(.36*z)
        parts.append(Strand(tuple(pts),2.65,tuple(zs),.08))
    return Body(tuple(parts))


def _pearl(t, complete, kick):
    radius = (5.31 if complete else 4.86) + .20*sin(2.24*t) + kick
    axis = .5*sin(1.63*t)
    start = -.5*pi + axis
    # The same two semicircles turn into the other states. Resting poses
    # can be drawn as one native ellipse with identical light direction.
    x,y = radius*cos(start), radius*sin(start)
    bands = tuple(Strand(tuple((8+sign*(x*u-y*v),8+sign*(y*u+x*v)) for u,v in _HALF),
                          2.39,_FLAT) for sign in (1.,-1.))
    return Body(bands,radius=radius,aperture=axis,done=float(complete),orb=1.)


def _focus(t):
    beat = (.5+.5*cos(tau*t/1.82))**3
    r = .15*beat
    bar = Strand(tuple((8,5.08+u*(3.52-r)) for u in _U),3.7+r,(.4,)*(N+1),.18)
    drop = Strand(tuple((8,10.94+.03*u+r*.6) for u in _U),3.10+r,(.6,)*(N+1))
    return Body((bar,drop),aperture=beat,ask=1.)


def _broken(offline):
    parts=[]
    for i in range(2):
        sign = 2*i-1
        span = 2.18 if offline else 1.91
        heading = (.72 if offline else -.05) + pi*i
        points = tuple((8 + sign*.34 + 5.00*cos(heading+(u-.5)*span),
                        8 - sign*.38 + 5.00*sin(heading+(u-.5)*span)) for u in _U)
        parts.append(Strand(points,2.67,tuple(sin(u*pi) for u in _U),.33))
    return Body(tuple(parts),error=1. if offline else .79)


def _geometry(key,t,kick=0.):
    if key in ('think','other'):return _coils(t,key=='other')
    if key=='work':return _execution(t)
    if key=='reply':return _reply(t)
    if key in ('idle','done'):return _pearl(t,key=='done',kick)
    if key=='ask':return _focus(t)
    return _broken(key=='offline')


def _satellite(key,t):
    if key=='work':
        a = 6.37*t+.7
        return Echo(8+2.65*cos(a),8+2.65*sin(a),1.27,-1.34*sin(a),1.34*cos(a))
    if key=='think':
        a = 3.02*t+.45*sin(2.7*t)
        return Echo(8+1.23*cos(a),8+1.23*sin(a),1.29+.18*sin(a),2.52*cos(a),2.52*sin(a),.73)
    if key=='reply':
        return Echo(8+1.14*sin(4*t),8,1.08,1.96,0.,.86)
    if key=='other':
        return Echo(8,8,1.03+.20*sin(2*t))
    return _NO_ECHO


def _signal(key,t):
    if key=='ask':return (.86+.14*cos(t*4.6),0.,0.)
    if key in ('offline','pause'):return (0.,1.,0.)
    if key=='done':return (0.,0.,1.)
    return (0.,0.,0.)


def _mix(a,b,f):
    return tuple(x+(y-x)*f for x,y in zip(a,b))


def _transport(a, b):
    """Match the direction of each curve before changing its length.

    Estimate a single rigid rotation through all samples, once at retarget time.
    It avoids a discontinuity at ±pi and orbit cancellation in opposite phases.
    """
    angles = []
    for src, dst in zip(a.strands, b.strands):
        dot = cross = 0.
        for (x, y), (u, v) in zip(src.p, dst.p):
            dot += (x - 8)*(u - 8) + (y - 8)*(v - 8)
            cross += (x - 8)*(v - 8) - (y - 8)*(u - 8)
        angle = math.atan2(cross, dot)
        if a.ask != b.ask:
            # A request gathers vertically. A near point is not an orbit.
            angle = 0.
        angles.append(angle)
    # Opposite halves must choose the same direction at the ±pi boundary.
    if abs(angles[1]-angles[0]) > pi:
        angles[1] += tau if angles[1] < angles[0] else -tau
    if a.joined() and b.joined():
        return (sum(angles)*.5,)*2
    return tuple(angles)


def _morph(a, b, t, angles):
    k = _ease(t)
    strands = []
    for s, d, angle in zip(a.strands, b.strands, angles):
        ca, sa = (1-k)*cos(k*angle), (1-k)*sin(k*angle)
        cb, sb = k*cos((k-1)*angle), k*sin((k-1)*angle)
        points = tuple((8 + ca*(x-8) - sa*(y-8) + cb*(u-8) - sb*(v-8),
                        8 + sa*(x-8) + ca*(y-8) + sb*(u-8) + cb*(v-8))
                       for (x,y), (u,v) in zip(s.p,d.p))
        strands.append(Strand(points, s.w+(d.w-s.w)*k, _mix(s.z,d.z,k),
                              s.taper+(d.taper-s.taper)*k))
    return Body(tuple(strands), *_mix(a[1:], b[1:], k))


class RibbonMotion:
    """Retarget from the actual displayed geometry. A secondary never restarts the main."""
    def __init__(self,now=0.):
        self.origin=self.since=now
        self.state='idle'
        self.secondary=self.alert=''
        self.settle()

    def settle(self):
        self._source=self._aux_source=None
        self._span=0.
        self._kick=None

    def set_state(self,key,now,animate=True,*,secondary='',alert='',completion=False):
        if key not in KEYS:key='offline'
        main=key!=self.state
        aux=(secondary,alert)!=(self.secondary,self.alert)
        # An unchanged secondary can still move between a live and a fixed pose.
        if secondary and (key=='work')!=(self.state=='work'):
            aux=True
        if not (main or aux or completion):return
        old=self.sample(now) if animate else None
        if main:
            self.since=now
            self.state=key
            self._source=old.body if old else None
            self._span=.245 if key in ('done','idle') else .19 if key in ('ask','pause','offline') else .26
            self._kick=None
            if self._source:
                middle = max(0., now - self.origin) + .5*self._span
                self._angles = _transport(self._source, _geometry(key, middle))
        if key=='done' and completion and animate and (self._kick is None or now>=self._kick+.58):
            self._kick=now+(self._span*.75 if main else 0.)
        if aux:
            self.secondary,self.alert=secondary,alert
            self._aux_since=now
            self._aux_source=(old.echo,old.signals) if old else None
        if not animate:self.settle()

    def transitioning(self,now):
        return ((self._source is not None and now<self.since+self._span) or
                (self._aux_source is not None and now<self._aux_since+.18))

    def moving(self,now):
        return self.state not in ('offline','pause') or self.transitioning(now) or bool(self.secondary)

    def interval(self,now):
        if self.transitioning(now) or self.secondary or (self._kick is not None and now<self._kick+.62):return 16
        if self.state in ('idle','done'):return 40
        return 32 if self.state in ('other','ask') else 16

    def sample(self,now,*,still=False):
        t=.58 if still else max(0.,now-self.origin)
        kick=0.
        if not still and self._kick is not None:
            v=(now-self._kick)/.58
            if 0.<v<1.:kick=.98*sin(2*pi*v)*sin(pi*v)**.8*(1.-v)*1.75
        body=_geometry(self.state,t,kick)
        if not still and self._source is not None and now<self.since+self._span:
            body=self._source if now<=self.since else _morph(self._source,body,(now-self.since)/self._span,self._angles)
        if self.state=='work':
            echo=_WORK_INSETS.get(self.secondary,_NO_ECHO)
        else:
            echo=_satellite(self.secondary,t)
        signals=_signal(self.alert,t)
        if not still and self._aux_source is not None and now<self._aux_since+.18:
            old_echo,old_signal=self._aux_source
            if now<=self._aux_since:
                echo,signals=old_echo,old_signal
            else:
                k=_ease((now-self._aux_since)/.18)
                echo=Echo(*_mix(old_echo,echo,k))
                signals=_mix(old_signal,signals,k)
        return Pose(body,echo,signals)
