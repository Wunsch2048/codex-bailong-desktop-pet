"""Visual motion invariants, independent of live sessions and system clocks."""
import itertools
import math
import unittest

from PySide6.QtGui import QImage, QPainter
from status_ink import _palette, _surface
import theme_registry as themes
from status_ribbon import RibbonMotion, paint_ribbon, KEYS


def at(key, now, still=False):
    m = RibbonMotion(0)
    m.set_state(key, 0, False)
    return m.sample(now, still=still)


def frame(pose, scale, island=False):
    side=round(22*scale)
    image=QImage(side,side,QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter=QPainter(image)
    try:
        painter.scale(side/16,side/16)
        before=painter.transform(),painter.renderHints(),painter.pen(),painter.brush(),painter.opacity()
        paint_ribbon(painter,pose,island)
        after=painter.transform(),painter.renderHints(),painter.pen(),painter.brush(),painter.opacity()
    finally:
        painter.end()
    if before!=after:raise AssertionError('The mark leaked state into another element')
    return image


class RibbonTests(unittest.TestCase):
    def test_single_closed_thinking_contour_changes_shape_and_waiting_opens(self):
        shapes=[]
        for i in range(120):
            pose=at('think',i/30)
            a,b=pose.body.strands
            self.assertTrue(pose.body.joined())
            self.assertLess(math.dist(a.p[-1],b.p[0]),1e-8)
            self.assertLess(math.dist(b.p[-1],a.p[0]),1e-8)
            self.assertEqual(pose.echo.radius,0)
            shapes.append(math.dist(a.p[6],b.p[6]))
            a,b=at('other',i/30).body.strands
            self.assertGreater(math.dist(a.p[-1],b.p[0]),2)
            self.assertGreater(math.dist(b.p[-1],a.p[0]),2)
        self.assertGreater(max(shapes)-min(shapes),1.2)

    def test_idle_to_thinking_never_splits_the_contour_at_a_join(self):
        for start in (.45,1.8,3.54,10.,28.4):
            m=RibbonMotion()
            m.set_state('think',start)
            for frame_no in range(18):
                self.assertTrue(m.sample(start+frame_no/60).body.joined())
            m.set_state('done',start+1,completion=True)
            for frame_no in range(30):
                self.assertTrue(m.sample(start+1+frame_no/60).body.joined())

    def test_work_is_directional_and_faster_than_even_reply(self):
        def sweep(key):
            before=at(key,0).body.strands[0]
            radii=[math.hypot(*v) for v in _surface(before)[1]]
            angles=[]
            for n in range(180):
                points=at(key,n/60).body.strands[0].p
                x,y=points[len(points)//2]
                angles.append(math.atan2(y-8,x-8))
            speeds=[(b-a+math.pi)%math.tau-math.pi for a,b in zip(angles,angles[1:])]
            self.assertGreater(min(speeds),0)
            return radii[-1]/radii[0],sum(speeds)
        wt,ws=sweep('work')
        rt,rs=sweep('reply')
        self.assertGreater(wt,2.)
        self.assertLess(rt,1.8)
        self.assertGreater(ws,rs*1.35)

    def test_execution_turns_rigidly_about_the_centre_at_constant_speed(self):
        clock=RibbonMotion()
        clock.set_state('work',0,False)
        first=clock.sample(0).body
        self.assertEqual(clock.sample(1.30).body,first)
        x,y=first.strands[0].p[0]
        radius=math.hypot(x-8,y-8)
        u,v=clock.sample(.1).body.strands[0].p[0]
        speed=math.remainder(math.atan2(v-8,u-8)-math.atan2(y-8,x-8),math.tau)/.1
        self.assertGreater(speed,0.)
        for t in (0.,.016,.26,.61,1.3,5.37,10.544543,60.125):
            a,b=clock.sample(t).body.strands
            c,s=math.cos(speed*t),math.sin(speed*t)
            for stroke,base in zip((a,b),first.strands):
                self.assertEqual(stroke[1:],base[1:])
                for (x,y),(u,v) in zip(stroke.p,base.p):
                    self.assertAlmostEqual(math.hypot(x-8,y-8),radius)
                    self.assertAlmostEqual(x-8,c*(u-8)-s*(v-8))
                    self.assertAlmostEqual(y-8,s*(u-8)+c*(v-8))
            for (x,y),(u,v) in zip(a.p,b.p):
                self.assertAlmostEqual(x+u,16.)
                self.assertAlmostEqual(y+v,16.)

    def test_parallel_execution_has_a_stationary_inset_and_independent_alerts(self):
        m=RibbonMotion()
        m.set_state('work',0,False)
        self.assertEqual(m.sample(.3).echo.radius,0)
        marks=set()
        for secondary in ('work','think','reply','other'):
            m.set_state('work',0,False,secondary=secondary)
            echo=m.sample(0).echo
            self.assertGreater(echo.radius,0)
            marks.add(echo)
            for now in (.035,.33,.79,2.4,10.544543):
                pose=m.sample(now)
                self.assertEqual(pose.echo,echo)
                self.assertEqual(pose.body,at('work',now).body)
            if secondary=='work':
                self.assertEqual((echo.x,echo.y,echo.dx,echo.dy),(8,8,0,0))
        self.assertEqual(len(marks),4)
        m.set_state('work',12.,secondary='work',alert='ask')
        self.assertGreater(m.sample(12.3).signals[0],.7)
        self.assertEqual(m.sample(12.3).body,at('work',12.3).body)
        m.set_state('work',13.)
        self.assertGreater(m.sample(13.09).echo.radius,0.)
        self.assertEqual(m.sample(13.2).echo.radius,0.)

    def test_switching_execution_keeps_the_same_secondary_continuous(self):
        m=RibbonMotion()
        m.set_state('reply',0,False,secondary='think')
        for now,key in ((.7,'work'),(.76,'reply'),(.82,'work'),(1.7,'reply')):
            before=m.sample(now)
            m.set_state(key,now,secondary='think')
            self.assertEqual(m.sample(now),before)
            self.assertLess(math.dist(m.sample(now+.001).echo,before.echo),.02)
        self.assertNotEqual(m.sample(2.).echo,m.sample(2.1).echo)

    def test_all_routes_start_at_the_visible_pose_and_keep_both_halves_inside(self):
        for old,key in itertools.permutations(KEYS,2):
            motion=RibbonMotion(0)
            motion.set_state(old,0,False)
            first=motion.sample(1.)
            motion.set_state(key,1.,completion=key=='done')
            self.assertEqual(first,motion.sample(1.))
            self.assertTrue(motion.transitioning(1.13))
            self.assertFalse(motion.transitioning(1.27))
            self.assertEqual(motion.moving(2.),key not in ('pause','offline'))
            for i in range(18):
                body=motion.sample(1+i/60).body
                for stroke in body.strands:
                    points,normals,_=_surface(stroke)
                    self.assertEqual(len(points),len(normals))
                    width=.56-.17*body.ask
                    for (x,y),(dx,dy) in zip(points,normals):
                        self.assertGreater(min(x,y,16-x,16-y)-math.hypot(dx,dy)*width,.63,(old,key,i))

    def test_opposed_orbit_phases_do_not_collapse_to_a_dot(self):
        for a,b in (('work','reply'),('reply','work'),('work','think'),('think','work')):
            for start in (.5,1.5,1.8,3.8,4.7,7.3,10.,22.7):
                m=RibbonMotion()
                m.set_state(a,0,False)
                m.set_state(b,start)
                for j in range(16):
                    points=[pt for part in m.sample(start+j/60).body.strands for pt in part.p]
                    xs,ys=zip(*points)
                    self.assertGreater(max(max(xs)-min(xs),max(ys)-min(ys)),6.5,(a,b,start,j))

    def test_interruption_and_frozen_clock_never_restart_the_loop(self):
        motion = RibbonMotion(100)
        for i, key in enumerate(KEYS * 5):
            now = 101 + .033 * i
            before = motion.sample(now)
            motion.set_state(key, now)
            self.assertEqual(before, motion.sample(now))
            frame = motion.sample(now + .024)
            motion.set_state(key, now + .024)
            self.assertEqual(frame, motion.sample(now + .024))
        motion.set_state('think', 104, animate=False)
        frozen = motion.sample(114.5)
        motion.set_state('think', 114.5)
        self.assertEqual(motion.since, 104)
        self.assertEqual(motion.sample(114.5), frozen)
        self.assertNotEqual(motion.sample(114.52), frozen)

    def test_every_reduced_motion_state_is_stable_and_visually_distinct(self):
        images=set()
        for key in KEYS:
            pose=at(key,.17,True)
            self.assertEqual(pose,at(key,180.,True))
            img=frame(pose,1.)
            images.add(bytes(img.constBits()))
        self.assertEqual(len(images),len(KEYS))

    def test_theme_switch_uses_readable_inks_for_the_same_pose_and_both_surfaces(self):
        old,p=themes.current(),themes.palette()
        self.addCleanup(themes.activate,old,{'theme_'+k:p[k] for k in ('accent','ink','surface')})
        pose=at('think',.37)
        hashes=set()
        for name in themes.NAMES:
            themes.activate(name,dict(theme_surface='#171a1b',theme_ink='#fcfcfc',theme_accent='#b666de'))
            for island in (False,True):
                palette=_palette(themes.revision(),island)
                bg=themes.palette()['pill' if island else 'surface']
                for color in palette[:5]:
                    self.assertGreaterEqual(themes.contrast(color.name(),bg),3.,(name,island,color))
                self.assertEqual(at('think',.37),pose)
                img=frame(pose,1.5,island)
                if not island:hashes.add(bytes(img.constBits()))
        self.assertEqual(len(hashes),len(themes.NAMES))

    def test_fractional_scales_round_caps_and_painter_state(self):
        for scale,island,key in itertools.product((.85,1,1.25,1.5,2,3),(False,True),KEYS):
            motion=RibbonMotion()
            motion.set_state(key,0,False)
            image=frame(motion.sample(.38),scale,island)
            side=image.width()
            self.assertGreater(max(bytes(image.constBits())[3::4]),180,key)
            border=(image.pixelColor(x,y).alpha() for j in range(side)
                    for x,y in ((0,j),(j,0),(side-1,j),(j,side-1)))
            self.assertLess(max(border),128,(scale,island,key))

    def test_request_dot_and_corner_mark_survive_small_scales(self):
        m=RibbonMotion()
        m.set_state('other',0,False)
        m.set_state('ask',1.)
        image=frame(m.sample(1.21),2)
        self.assertGreater(image.pixelColor(22,30).alpha(),200)
        for key in ('ask','done','pause'):
            m.set_state('work',2.,False,secondary='think',alert=key)
            image=frame(m.sample(2.5),1.)
            self.assertGreater(image.pixelColor(17,17).alpha(),200)
            self.assertLess(max(image.pixelColor(21,k).alpha() for k in range(22)),80)


if __name__=='__main__':
    unittest.main()
