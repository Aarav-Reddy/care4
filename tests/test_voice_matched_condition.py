"""Synthetic controls for the offline matched-reference experiment."""

import importlib.util
import unittest

if importlib.util.find_spec("torch") and importlib.util.find_spec("scipy"):
    import torch

    from scripts.benchmark_voice_matched_condition import select_condition
else:
    torch = None


@unittest.skipUnless(torch is not None, "Requires the isolated OpenVoice test runtime")
class ReferenceDeltaTests(unittest.TestCase):
    def setUp(self):
        offsets = torch.eye(6, 256).reshape(6, 1, 256, 1)
        self.sources = list(2 + offsets)
        self.targets = list(8 + offsets)

    def test_matching_text_covariation_generalizes_to_a_left_out_prompt(self):
        fit, summary = select_condition(self.targets, self.sources)
        self.assertAlmostEqual(summary["gain"], 0.5, places=5)
        self.assertEqual(summary["wins"], 6)
        self.assertLess(summary["enrollmentErrorRatio"], 0.5)
        # An unexpected test-text offset cannot exceed the enrollment spread.
        out = fit.predict(fit.source + 100)
        self.assertLessEqual(float((out - fit.target).norm()), fit.radius + 1e-5)

    def test_unrelated_or_constant_cues_cannot_activate_the_correction(self):
        for sources in ([v * -2 for v in self.sources], [self.sources[0]] * 6):
            fit, summary = select_condition(self.targets, sources)
            self.assertEqual(summary["gain"], 0)
            self.assertTrue(torch.equal(fit.predict(fit.source + 100), fit.target))
        with self.assertRaises(ValueError):
            select_condition(self.targets[:2], self.sources[:2])

    def test_pair_permutation_preserves_the_fit(self):
        original, _ = select_condition(self.targets, self.sources)
        reverse, _ = select_condition(self.targets[::-1], self.sources[::-1])
        torch.testing.assert_close(
            original.predict(self.sources[0]), reverse.predict(self.sources[0])
        )
