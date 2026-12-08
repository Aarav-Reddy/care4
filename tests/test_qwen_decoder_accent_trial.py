"""Check spectral fitting and exact restoration of the decoder convolution."""

from __future__ import annotations

import unittest
from importlib.util import find_spec

from scripts.qwen_decoder_accent_trial import (
    GAIN_LIMIT,
    RATE,
    apply_channel_gains,
    fit_channel_gains,
    hash_tensor,
    spectral_rows,
)


@unittest.skipUnless(find_spec("torch"), "Requires the local voice runtime")
class QwenDecoderWeightTests(unittest.TestCase):
    def test_spectral_fit_reduces_the_enrollment_residual(self) -> None:
        import numpy as np  # type: ignore[import-not-found]

        time = np.arange(RATE, dtype=np.float32) / RATE
        components = np.array([np.sin(2 * np.pi * freq * time) for freq in (550, 2310)])
        base = components.sum(axis=0)
        source = np.array([0.9, 1.1], dtype=np.float32) @ components
        rows = spectral_rows(source, base, components)
        gains, fit = fit_channel_gains([rows, rows])
        self.assertEqual(rows[0].shape, (18, 2))
        self.assertLess(float(gains[0]), 0)
        self.assertGreater(float(gains[1]), 0)
        self.assertLessEqual(float(np.abs(gains).max()), GAIN_LIMIT)
        self.assertLess(fit["linearFitResidualRmsDb"], fit["targetRmsDb"])

    def test_actual_convolution_changes_waveform_and_restores_weights_on_failure(self) -> None:
        import numpy as np
        import torch  # type: ignore[import-not-found]

        layer = torch.nn.Conv1d(2, 1, 3)
        with torch.no_grad():
            layer.weight.copy_(torch.arange(6).reshape(1, 2, 3).float() / 10)
            layer.bias.fill_(0.125)
        signal = torch.arange(60).reshape(1, 2, 30).float() / 100
        base = layer(signal)
        original = layer.weight.detach().clone()
        weight_sha = hash_tensor(original)
        bias_sha = hash_tensor(layer.bias)
        gains = np.array([0.1, -0.03], dtype=np.float32)
        with self.assertRaisesRegex(RuntimeError, "Synthetic interruption"):
            with apply_channel_gains(layer, gains) as changed:
                self.assertIs(changed, layer.weight)
                expected = original * (1 + torch.from_numpy(gains)[None, :, None])
                self.assertTrue(torch.equal(changed, expected))
                self.assertEqual(layer(signal).shape, base.shape)
                self.assertFalse(torch.equal(layer(signal), base))
                self.assertEqual(hash_tensor(layer.bias), bias_sha)
                raise RuntimeError("Synthetic interruption")
        self.assertEqual(hash_tensor(layer.weight), weight_sha)
        self.assertTrue(torch.equal(layer(signal), base))

    def test_rejects_out_of_bound_update(self) -> None:
        import numpy as np
        import torch

        layer = torch.nn.Conv1d(2, 1, 1)
        gains = np.array([0.15, 0], dtype=np.float32)
        with (
            self.assertRaisesRegex(ValueError, "Invalid bounded decoder gains"),
            apply_channel_gains(layer, gains),
        ):
            self.fail("The adapter must reject an out-of-bound update")
