"""The scene plan's pure parts (BUG-2117, BUG-2115): which scenes get a visual, and the tone each point is given."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'app'))
sys.argv = ['test']


class Rank(unittest.TestCase):
    def test_half_get_a_visual(self):
        import scenes
        self.assertEqual(len(scenes.rank([5] * 18)), 9)
        self.assertEqual(len(scenes.rank([5] * 7)), 4)

    def test_strong_scenes_are_spread_out(self):
        import scenes
        self.assertEqual(scenes.rank([9] * 8), {0, 2, 4, 6})

    def test_weak_never_displaces_strong(self):
        import scenes
        # 1 and 2 are strong and side by side, 5 is weak: the strong one is taken even though it sits next to another.
        chosen = scenes.rank([0, 10, 9, 0, 0, 2])
        self.assertEqual(chosen, {1, 2, 5})

    def test_worthless_scene_never_chosen(self):
        import scenes
        self.assertEqual(scenes.rank([0, 0, 8, 0]), {2})


class AutoTone(unittest.TestCase):
    def test_tone_is_from_its_band_and_fixed(self):
        import scenes
        for intensity, band in scenes.TONE_BANDS.items():
            t = scenes.auto_tone('1.4', intensity)
            self.assertIn(t, band)
            self.assertEqual(t, scenes.auto_tone('1.4', intensity))

    def test_never_twice_in_a_row(self):
        import scenes
        t = scenes.auto_tone('2.2', 3)
        self.assertNotEqual(scenes.auto_tone('2.2', 3, prev=t), t)


if __name__ == '__main__':
    unittest.main()
