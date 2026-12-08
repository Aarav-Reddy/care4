"""Run with the local converter interpreter. All inputs are synthetic."""

import importlib.util
import sys
import unittest
from pathlib import Path

if importlib.util.find_spec("torch") and importlib.util.find_spec("scipy"):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import numpy as np
    import torch
    from voice_openvoice import SpeakerFlow, load_model, pool_speaker_references
else:
    torch = None


@unittest.skipUnless(torch is not None, "Requires the separately installed OpenVoice runtime")
class OpenVoiceWeightsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.set_num_threads(2)
        cls.model = load_model()

    def test_private_biases_match_publisher_conditioning_and_restore(self):
        with torch.inference_mode():
            rng = torch.Generator().manual_seed(7419)
            target = torch.randn(1, 256, 1, generator=rng)
            neutral = torch.zeros_like(target)
            z = torch.randn(1, 192, 30, generator=rng)
            mask = torch.ones(1, 1, 30)
            flow = SpeakerFlow(self.model, target)
            self.assertEqual(sum(b.numel() for b, _, _ in flow.biases), 6144)
            before = self.model.flow(z, mask, g=neutral, reverse=True)
            standard = self.model.flow(z, mask, g=target, reverse=True)
            got = flow.reverse(z, mask)
            torch.testing.assert_close(standard, got, rtol=1e-4, atol=3e-5)
            self.assertGreater(float((before - got).abs().mean()), 0.01)
            self.assertTrue(torch.equal(before, self.model.flow(z, mask, g=neutral, reverse=True)))

    def test_conversion_returns_finite_resampled_signal(self):
        with torch.inference_mode():
            t = np.arange(16000, dtype=np.float32) / 16000
            pcm = 0.3 * np.sin(2 * np.pi * 165 * t)
            adapter = SpeakerFlow(self.model, torch.zeros(1, 256, 1))
            signal = adapter.convert(pcm, 16000)
            self.assertLess(abs(len(signal) - 24000), 400)
            self.assertGreater(float(np.abs(signal).max()), 0.001)
            self.assertTrue(np.isfinite(signal).all())

    def test_consensus_pool_preserves_short_and_balanced_reference_sets(self):
        directions = torch.eye(6, 256).reshape(6, 1, 256, 1)
        for count in (2, 3, 4, 5, 6):
            references = list(directions[:count])
            self.assertTrue(
                torch.equal(
                    pool_speaker_references(references, "consensus"), directions[:count].mean(0)
                )
            )
        with self.assertRaises(ValueError):
            pool_speaker_references(list(directions[:1]), "consensus")

    def test_one_outlying_reading_has_less_influence_and_order_does_not_matter(self):
        generator = torch.Generator().manual_seed(71)
        center = torch.randn(1, 256, 1, generator=generator)
        ordinary = [
            center + 0.05 * torch.randn(center.shape, generator=generator) for _ in range(5)
        ]
        outlier = center + 3 * torch.randn(center.shape, generator=generator)
        references = [*ordinary, outlier]
        corrected = pool_speaker_references(references, "consensus")
        average = pool_speaker_references(references, "mean")
        self.assertLess(float((corrected - center).norm()), float((average - center).norm()) / 4)
        torch.testing.assert_close(
            corrected, pool_speaker_references(list(reversed(references)), "consensus")
        )
