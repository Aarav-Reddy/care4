"""Numerical controls for the optional per-speaker inverse calibration."""

import importlib.util
import unittest
from unittest import mock

if importlib.util.find_spec("torch") and importlib.util.find_spec("scipy"):
    import torch

    from scripts import voice_openvoice as voice
else:
    torch = None


@unittest.skipUnless(torch is not None, "Requires the local OpenVoice runtime")
class InverseConditionTests(unittest.TestCase):
    def setUp(self):
        self.target = torch.full((1, 4, 1), 2.0)
        # The four reference recordings differ along a second coordinate.
        self.goals = [self.target.clone() for _ in range(4)]
        for i, goal in enumerate(self.goals):
            goal[:, 1, :] += 0.4 * (-1) ** i
        self.contents = list(range(4))
        self.rates = [16000, 22050, 24000, 48000]
        self.error = torch.tensor([[[0.3], [0.0], [0.0], [0.0]]])
        self.base = [item - self.error for item in self.goals]

    def fit(self, validation_sign=1, count=4):
        visited = []

        def probe(flow, i, rate):
            self.assertEqual(rate, self.rates[i])
            visited.append(i)
            return self.base[i] + (flow - self.target) * (0.75 if i % 2 == 0 else validation_sign)

        with (
            mock.patch.object(voice, "SpeakerFlow", side_effect=lambda _model, target: target),
            mock.patch.object(voice, "encode_conversion", side_effect=probe),
        ):
            result, selected = voice.fit_inverse_condition(
                None,
                self.target,
                self.goals[:count],
                self.rates[:count],
                self.contents[:count],
                self.base[:count],
            )
        return result, selected, visited

    def test_accepts_bounded_correction_on_separate_readings(self):
        corrected, selected, visited = self.fit()
        self.assertTrue(selected)
        self.assertEqual(visited, [0, 2, 1, 3])
        delta = corrected - self.target
        self.assertGreater(delta.norm().item(), 0)
        self.assertLessEqual(delta.norm().item(), 0.48)
        self.assertGreater(self.error.norm().item(), 4 * (self.error - delta).norm().item())

    def test_withholds_correction_when_validation_moves_away(self):
        result, selected, visited = self.fit(validation_sign=-1)
        self.assertFalse(selected)
        self.assertEqual(visited, [0, 2, 1])
        self.assertTrue(torch.equal(result, self.target))

    def test_short_and_zero_residual_sets_preserve_the_original_condition(self):
        for count in (3, 4):
            self.base = self.goals
            result, selected, visited = self.fit(count=count)
            self.assertFalse(selected)
            self.assertFalse(visited)
            self.assertTrue(torch.equal(result, self.target))
