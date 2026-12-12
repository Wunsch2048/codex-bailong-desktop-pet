"""Offscreen checks for the second status study, independent of live sessions."""
import itertools
import math
import unittest

from PySide6.QtGui import QColor, QImage, QPainter

import status_ribbon as ribbon
import theme_registry as themes
from status_ribbon import RibbonMotion, paint_ribbon


KEYS = ('idle', 'think', 'work', 'reply', 'other', 'ask', 'done', 'pause', 'offline')
LOOPS = ('think', 'work', 'reply')


class RibbonTests(unittest.TestCase):
    def test_samples_from_the_approved_study(self):
        # Independent points from the JS preview, including a slowed beat.
        for key, t, x, y, width in (
            ('think', .37, 7.037419064, 9.079429263, 1.984380072),
            ('think', .64, 6.742331888, 8.849745393, 1.735210199),
            ('think', 12., 4.941615106, 7.046936270, 1.990605613),
            ('work', .37, 2.560068304, 8.027260647, 2.43),
            ('work', 12., 10.255299611, 12.950477115, 2.43),
            ('reply', .37, 6.4125, 5.15, 2.46),
        ):
            motion = RibbonMotion(0)
            motion.set_state(key, 0, animate=False)
            a, b = motion.sample(t)
            self.assertLess(math.dist(a.p[12], (x, y)), 1e-7, (key, t))
            self.assertAlmostEqual(a.w, width)
            if key == 'reply':
                self.assertAlmostEqual(b.p[24][0], 8.188088902)

    def test_turns_and_special_transitions_keep_the_original_direction(self):
        for old, key, x, y in (
            ('pause', 'idle', 5.701117778, 5.452792389),
            ('pause', 'think', 9.201643406, 9.536970045),
            ('ask', 'reply', 7.257983685, 4.920321361),
            ('reply', 'ask', 8.071658355, 4.757639841),
            ('idle', 'pause', 4.864730986, 6.818336890),
            ('other', 'ask', 7.640963715, 2.474462254),
        ):
            motion = RibbonMotion(0)
            motion.set_state(old, 0, animate=False)
            motion.set_state(key, .84)
            self.assertLess(math.dist(motion.sample(.95)[0].p[12], (x, y)), 1e-7, (old, key))

    def test_all_routes_start_from_the_visible_pose_and_respect_the_canvas(self):
        for old, key in itertools.permutations(KEYS, 2):
            motion = RibbonMotion(0)
            motion.set_state(old, 0, animate=False)
            first = motion.sample(1.)
            motion.set_state(key, 1.)
            self.assertEqual(first, motion.sample(1.))
            span = {'ask': .135, 'pause': .135, 'offline': .135, 'done': .19}.get(key, .23)
            if old == 'other' and key == 'ask':
                span = .17
            self.assertTrue(motion.moving(1 + span - .001))
            self.assertFalse(motion.transitioning(1 + span))
            self.assertEqual(motion.moving(1 + span), key in LOOPS)
            for i in range(17):
                for stroke in motion.sample(1 + span * i / 16):
                    self.assertEqual(len(stroke.p), 33)
                    margin = min(min(x, y, 16 - x, 16 - y) for x, y in stroke.p) - stroke.w / 2
                    self.assertGreater(margin, .8, (old, key, i))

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

    def test_reduced_motion_uses_distinct_complete_symbols(self):
        motion = RibbonMotion(0)
        shapes = set()
        for i, key in enumerate(KEYS):
            motion.set_state(key, i)
            pose = motion.sample(i, still=True)
            self.assertEqual(pose, motion.sample(i + 60, still=True))
            shapes.add(pose)
            if key == 'reply':
                self.assertAlmostEqual(pose[0].p[-1][0], 13.35)
                self.assertAlmostEqual(pose[1].p[-1][0], 9.9)
        self.assertEqual(len(shapes), len(KEYS))

    def test_theme_switch_resolves_existing_pose_on_both_surfaces(self):
        old, p = themes.current(), themes.palette()
        self.addCleanup(themes.activate, old, {'theme_' + k: p[k] for k in ('accent', 'ink', 'surface')})
        motion = RibbonMotion(0)
        motion.set_state('think', 0)
        pose = motion.sample(.37)
        for name in themes.NAMES:
            themes.activate(name, dict(theme_surface='#171a1b', theme_ink='#fcfcfc', theme_accent='#b666de'))
            for island in (False, True):
                palette = ribbon._palette(themes.revision(), island)
                bg = themes.palette()['pill' if island else 'surface']
                for rgb in palette[:6]:
                    self.assertGreaterEqual(themes.contrast(QColor(*rgb).name(), bg), 3.)
                if name == 'bailong':
                    color = ribbon._color(pose[1].c[1], palette)
                    if not island:
                        self.assertEqual(color.getRgb()[:3], (123, 119, 189))
                    else:
                        self.assertEqual(palette[0], (209, 157, 255))
                self.assertEqual(motion.sample(.37), pose)

    def test_fractional_scales_round_caps_and_painter_state(self):
        for scale, island in itertools.product((1, 1.25, 1.5, 2), (False, True)):
            side = int(16 * scale)
            motion = RibbonMotion(0)
            for i, key in enumerate(KEYS):
                motion.set_state(key, i, animate=False)
                image = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
                image.fill(0)
                painter = QPainter(image)
                try:
                    painter.scale(scale, scale)
                    before = painter.transform(), painter.renderHints(), painter.pen()
                    paint_ribbon(painter, motion.sample(i + .38), island)
                    self.assertEqual(before, (painter.transform(), painter.renderHints(), painter.pen()))
                finally:
                    painter.end()
                self.assertGreater(max(image.pixelColor(x, y).alpha()
                                       for x in range(side) for y in range(side)), 190, key)
                border = (image.pixelColor(x, y).alpha() for j in range(side)
                          for x, y in ((0, j), (j, 0), (side - 1, j), (j, side - 1)))
                self.assertLess(max(border), 128, (scale, island, key))

    def test_dot_survives_the_final_chat_fold(self):
        motion = RibbonMotion(0)
        motion.set_state('other', 0, animate=False)
        motion.set_state('ask', 1.)
        image = QImage(32, 32, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        painter = QPainter(image)
        try:
            painter.scale(2, 2)
            paint_ribbon(painter, motion.sample(1.164))
        finally:
            painter.end()
        self.assertGreater(image.pixelColor(16, 25).alpha(), 240)


if __name__ == '__main__':
    unittest.main()
