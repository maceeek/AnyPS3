"""Map and planner of the level bot on small made-up worlds; the expected result follows from the geometry alone."""
import array
import ctypes as ct
import math
import shutil
import tempfile
import unittest
from pathlib import Path


def box(x0, x1, z0, z1, top, bottom):
    """Closed box, outward counter-clockwise triangles (y up)."""
    p = [(x, y, z) for x in (x0, x1) for y in (bottom, top) for z in (z0, z1)]
    centre = [(a+b)/2 for a, b in ((x0, x1), (bottom, top), (z0, z1))]
    out = []
    for q in ((0, 1, 3, 2), (4, 5, 7, 6), (0, 1, 5, 4), (2, 3, 7, 6), (0, 2, 6, 4), (1, 3, 7, 5)):
        for t in ((q[0], q[1], q[2]), (q[0], q[2], q[3])):
            a, b, c = (p[i] for i in t)
            u, v = [b[i]-a[i] for i in range(3)], [c[i]-a[i] for i in range(3)]
            n = (u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0])
            outward = sum(n[i]*(a[i]-centre[i]) for i in range(3)) > 0
            out += [a, b, c] if outward else [a, c, b]
    return [v for q in out for v in q]


@unittest.skipUnless(shutil.which('cc'), 'C compiler required')
class BotNavTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from anyps3_bot.eyes import library
        cls.make = staticmethod(library)

    def plan(self, boxes, start, goal, deadly=(), safe=(), barriers=(), extra=None):
        lib, f = self.make(), ct.c_float                 # a fresh library: the experience of another test must not count
        for name in ('begin', 'here', 'deadly', 'safe', 'barrier'):
            getattr(lib, name).argtypes = [f, f, f]
        lib.tris.argtypes = [ct.c_void_p, ct.c_int, ct.c_int]
        lib.plan.argtypes = [ct.c_void_p, ct.c_void_p, ct.c_int, ct.c_int, ct.c_void_p, ct.c_void_p, ct.c_int, ct.c_void_p]
        for p in deadly:
            lib.deadly(*p)
        for p in safe:
            lib.safe(*p)
        for p in barriers:
            lib.barrier(*p)
        lib.begin(*start)
        t = array.array('f', [v for b in boxes for v in box(*b)])
        lib.tris(t.buffer_info()[0], len(t)//9, 0)
        if extra:
            extra(lib, f)
        lib.finish()
        out, info = (f*2000)(), (f*4)()
        n = lib.plan((f*3)(*start), (f*3)(), 0, 1, (f*3)(*goal), out, 400, info)
        return [tuple(out[5*i:5*i+5]) for i in range(n)]

    def reaches(self, path, goal):
        return bool(path) and math.dist(path[-1][:3], goal) < 1

    def test_walks_over_a_connected_floor(self):
        path = self.plan([(-10, 10, -3, 3, 0, -1)], (-8, 0, 0), (8, 0, 0))
        self.assertTrue(self.reaches(path, (8, 0, 0)))
        self.assertFalse(any(p[3] for p in path))

    def test_jumps_a_gap_within_reach_only(self):
        for gap, possible in ((5, True), (14, False)):
            path = self.plan([(-10, 0, -3, 3, 0, -1), (gap, gap+10, -3, 3, 0, -1)], (-5, 0, 0), (gap+5, 0, 0))
            self.assertEqual(self.reaches(path, (gap+5, 0, 0)), possible, gap)
            self.assertEqual(any(p[3] for p in path), possible, gap)

    def test_a_closed_wall_is_not_passed_and_a_door_is(self):
        floor, high = (-10, 10, -3, 3, 0, -1), 8
        closed = [floor, (0, .2, -3, 3, high, 0)]
        opened = [floor, (0, .2, -3, -1, high, 0), (0, .2, 1, 3, high, 0)]
        self.assertFalse(self.reaches(self.plan(closed, (-5, 0, 0), (5, 0, 0)), (5, 0, 0)))
        path = self.plan(opened, (-5, 0, 0), (5, 0, 0))
        self.assertTrue(self.reaches(path, (5, 0, 0)))
        self.assertTrue(all(abs(p[2]) < 1 for p in path if abs(p[0]) < .3))

    def test_a_slanting_wall_has_no_holes(self):
        # vertical wall from (-4, -4) to (4, 4) through a square floor, two triangles
        def world(lib, f):
            t = array.array('f', box(-4, 4, -4, 4, 0, -1) + [-4, 0, -4, 4, 0, 4, 4, 8, 4, -4, 0, -4, 4, 8, 4, -4, 8, -4])
            lib.tris(t.buffer_info()[0], len(t)//9, 0)
        self.assertFalse(self.reaches(self.plan([], (-2, 0, 2), (2, 0, -2), extra=world), (2, 0, -2)))

    def test_way_points_do_not_cut_a_corner_over_a_hole(self):
        # an L-shaped floor 1 m wide: the way must stay on it (within half a cell of the map), although the straight line is shorter;
        # the ceiling is too low for a jump
        path = self.plan([(-6, .5, -.5, .5, 0, -1), (-.5, .5, -.5, 7, 0, -1), (-7, 2, -2, 8, 3, 1.7)],
                         (-5, 0, 0), (0, 0, 6))
        self.assertTrue(self.reaches(path, (0, 0, 6)))
        for a, b in zip(path, path[1:]):
            for k in range(11):
                x, z = (a[i]+(b[i]-a[i])*k/10 for i in (0, 2))
                self.assertTrue((x <= .63 and abs(z) <= .63) or (abs(x) <= .63 and z >= -.63), (x, z))

    def test_a_remembered_obstacle_is_walked_around(self):
        floor = [(-6, 6, -3, 3, 0, -1)]
        path = self.plan(floor, (-5, 0, 0), (5, 0, 0), barriers=[(0, 0, 0)])
        self.assertTrue(self.reaches(path, (5, 0, 0)))
        self.assertTrue(all(math.hypot(p[0], p[2]) > .3 for p in path))

    def explore(self, boxes, start, seen, keep=None):
        lib, f = self.make(), ct.c_float
        lib.begin.argtypes = [f, f, f]
        lib.keep.argtypes = [f, f, f, f]
        lib.tris.argtypes = [ct.c_void_p, ct.c_int, ct.c_int]
        lib.plan.argtypes = [ct.c_void_p, ct.c_void_p, ct.c_int, ct.c_int, ct.c_void_p, ct.c_void_p, ct.c_int, ct.c_void_p]
        lib.begin(*start)
        t = array.array('f', [v for b in boxes for v in box(*b)])
        lib.tris(t.buffer_info()[0], len(t)//9, 0)
        lib.finish()
        if keep:
            lib.keep(*keep)
        out, info = (f*2000)(), (f*4)()
        n = lib.plan((f*3)(*start), (f*(3*len(seen)))(*[v for p in seen for v in p]), len(seen), 0, (f*3)(), out, 400, info)
        return tuple(out[5*(n-1):5*(n-1)+3]), info[1]

    def test_a_goal_begun_is_finished_but_is_not_more_news(self):
        # one corridor, a little longer to the right: right is the better goal, unless the left end was begun
        world, start = [(-10, 11, -2, 2, 0, -1)], (0, 0, 0)
        right, news = self.explore(world, start, [start])
        left, kept = self.explore(world, start, [start], (-9.5, 0, 0, 4))
        self.assertGreater(right[0], 8)
        self.assertLess(left[0], -7)
        self.assertLess(kept, news+.01)                      # the advantage must not hide that a way ends

    def test_a_near_end_comes_before_a_far_one(self):
        # 10 m of unseen way ahead against 14 m of it behind 12 m of seen way
        world, seen = [(-26, 10, -2, 2, 0, -1)], [(-float(x), 0, 0) for x in range(0, 13)]
        goal, _ = self.explore(world, (0, 0, 0), seen)
        self.assertGreater(goal[0], 7)

    def test_a_kerb_is_no_wall(self):
        lib, f = self.make(), ct.c_float
        for name in ('begin', 'wall'):
            getattr(lib, name).argtypes = [f, f, f]
        lib.tris.argtypes = [ct.c_void_p, ct.c_int, ct.c_int]
        lib.begin(0, 0, 0)
        t = array.array('f', box(-4, 4, -4, 4, 0, -1)+box(2, 2.3, -4, 4, .4, 0)+box(-2.2, -2.05, -4, 4, 3, 0))
        lib.tris(t.buffer_info()[0], len(t)//9, 0)
        self.assertEqual((lib.wall(2.1, 0, 0), lib.wall(-2.1, 0, 0), lib.wall(0, 0, 0)), (0, 1, 0))

    def test_a_learned_deadly_depth_and_its_limit(self):
        world, start, goal = [(-10, 0, -3, 3, 0, -1), (3, 12, -3, 3, -2.5, -4)], (-5, 0, 0), (7, -2.5, 0)
        self.assertTrue(self.reaches(self.plan(world, start, goal), goal))
        self.assertFalse(self.reaches(self.plan(world, start, goal, deadly=[(5, -2, 0)]), goal))
        # standing safely below that depth farther away limits it to the place where it was learned
        self.assertTrue(self.reaches(self.plan(world, start, goal, deadly=[(-12, -2, 0)], safe=[(-2, -2.5, 0)]), goal))


class BotPadTests(unittest.TestCase):
    def test_every_button_the_bot_uses_can_be_pressed(self):
        from anyps3_bot.game import Game
        with tempfile.TemporaryDirectory() as d:
            g = Game.__new__(Game)
            g.d = Path(d)
            read = lambda: [int(v) for v in (g.d/'control.txt').read_text().split()]
            g.pad('l1')
            self.assertEqual(read(), [1 << 9, 0, 0, 0, 0, -32768, -32768])
            g.pad('l2')                                      # L2 and R2 are axes, not buttons
            self.assertEqual(read(), [0, 0, 0, 0, 0, 32767, -32768])
            g.pad('cross,r2')
            self.assertEqual(read(), [1, 0, 0, 0, 0, -32768, 32767])


class BotRadarTests(unittest.TestCase):
    def test_only_a_moving_body_of_a_living_size_near_the_hero_counts(self):
        from anyps3_bot.brain import Radar
        r = Radar()
        for k in range(10):                                  # two seconds
            t = k*.2
            r.feed(t, {1: ((3+.2*k, 1, 0), 2.6),             # walks away from 3 m to 4.8 m
                       2: ((2, 1, 0), 2.6),                  # a crate of the same size, at rest
                       3: ((1+.3*k, 1, 0), .6),              # flying debris
                       4: ((0, 1, 2+.3*k), 14.),             # a machine
                       5: ((2, 9+.1*k, 0), 2.6),             # far above
                       6: ((.1*k, .8, 0), 1.6)})             # the hero itself, at the place of the hero
        found = r.living((.9, 0, 0), 6, 1.8)
        self.assertEqual([i for _, i, _ in found], [1])
        self.assertAlmostEqual(found[0][0], 3.9, places=5)
        self.assertEqual(r.living((.9, 0, 0), 3, 1.8), [])   # out of range
        self.assertEqual(r.living((.9, 0, 0), 6, 9.), [])    # not seen any more


class BotMachineTests(unittest.TestCase):
    def test_only_a_big_body_that_returns_to_a_long_rest_counts_also_while_it_is_away(self):
        from anyps3_bot.brain import Machines
        m = Machines()
        up, down = (0., 10., 0.), (5., 0., 5.)
        for tick in range(400):                       # 40 s, ten looks per second
            t = tick/10
            turn = t % 14                             # 8 s below, 2 s on the way, 2 s above, 2 s on the way
            lift = (down if turn < 8 else (1.+turn, 5., turn) if turn < 10 else up if turn < 12 else (turn-9, 4., turn))
            m.feed(t, {1: (lift, 20.), 2: (lift, 2.), 3: ((0. if t < 20 else 9., 0., 0.), 20.), 4: ((t, 0., 0.), 20.)})
        self.assertGreater(math.dist(lift, down), 2)  # away at the last look
        self.assertEqual(m.carriers(), [(20., 1, down)])                     # not the small one, the one that moved once, the wanderer

    def test_the_largest_comes_first(self):
        from anyps3_bot.brain import Machines
        m = Machines()
        for tick in range(300):
            t = tick/10
            m.feed(t, {i: ((0. if t % 10 < 5 else 3., 0., 10.*i), size) for i, size in ((1, 4.), (2, 30.), (3, 8.))})
        self.assertEqual([i for _, i, _ in m.carriers()][::2], [2, 3, 1])    # each has two resting places


class BotMemoryTests(unittest.TestCase):
    def test_experience_survives_and_belongs_to_its_level(self):
        from anyps3_bot.memory import Memory
        one, two = array.array('f', [1, 2, 3]), array.array('f', [1, 2, 4])
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'memory.json'
            m = Memory(path)
            m.enter(one)
            m.death((5, 1, 5))
            m.death((5.5, 1, 5))                         # the same place again
            m.depth((0, -3, 0))
            m.opener((7, 2, 7))
            m.freed(['', 'l1'])
            m.freed(['r1'])
            m.freed(['', 'l1'])
            again = Memory(path)
            self.assertEqual(again.enter(two), {'deaths': [], 'depths': [], 'openers': []})
            self.assertEqual(again.enter(one), {'deaths': [[5, 1, 5, 2]], 'depths': [[0, -3, 0, 1]],
                                               'openers': [[7, 2, 7, 1]]})
            # the whole order is kept, the one that helped more often first, and everything else is still tried
            self.assertEqual(again.orders(['', 'r1', 'l2']), [['', 'l1'], ['r1'], ['', 'r1', 'l2']])

    def test_without_a_file_nothing_is_kept_and_an_unknown_file_is_refused(self):
        from anyps3_bot.memory import Memory
        m = Memory()
        m.enter(array.array('f', [1]))
        m.death((0, 0, 0))
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'memory.json'
            path.write_text('{"version": 7}')
            with self.assertRaises(ValueError):
                Memory(path)


if __name__ == '__main__':
    unittest.main()
