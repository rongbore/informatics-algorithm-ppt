import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(ROOT))
from audio_mastering_v32 import PROFILES, get_filter


class AudioMasteringV32Tests(unittest.TestCase):
    def test_all_profiles_have_loudness_and_peak_controls(self):
        for name in ("coach_clear", "coach_warm", "neutral"):
            chain = get_filter(name)
            self.assertIn("loudnorm=I=-16:TP=-1.5", chain)

    def test_coach_clear_has_presence_and_dynamics_processing(self):
        chain = get_filter("coach_clear")
        self.assertIn("equalizer=f=2200", chain)
        self.assertIn("acompressor=", chain)
        self.assertIn("alimiter=", chain)

    def test_neutral_does_not_add_eq_or_compression(self):
        chain = get_filter("neutral")
        self.assertNotIn("equalizer=", chain)
        self.assertNotIn("acompressor=", chain)

    def test_unknown_profile_is_rejected(self):
        with self.assertRaises(ValueError):
            get_filter("cinema_super_voice")

    def test_filter_profiles_are_explicit(self):
        self.assertEqual(set(PROFILES), {"coach_clear", "coach_warm", "neutral"})


if __name__ == "__main__":
    unittest.main()
