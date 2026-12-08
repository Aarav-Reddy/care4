"""Check the acoustic distances used for the synthetic pronunciation comparison."""

import unittest

import numpy as np  # type: ignore[import-not-found]

from scripts.benchmark_accent_pairing import RATE, cepstra, spectral_distance


class AccentPairingTests(unittest.TestCase):
    def test_distance_is_symmetric_and_zero_for_equal_sequences(self) -> None:
        a = np.array([[0, 1], [2, 3], [3, 4]], dtype=float)
        b = np.array([[1, 1], [1, 2]], dtype=float)
        self.assertEqual(spectral_distance(a, a), 0.0)
        self.assertGreater(spectral_distance(a, b), 0.0)
        self.assertAlmostEqual(spectral_distance(a, b), spectral_distance(b, a))

    def test_different_spectral_shapes_prefer_the_correct_assignment(self) -> None:
        t = np.arange(RATE) / RATE
        a = cepstra(np.sin(2 * np.pi * 400 * t))
        b = cepstra(np.sin(2 * np.pi * 1600 * t))
        self.assertEqual(a.shape[1], 12)
        matched = spectral_distance(a, a) + spectral_distance(b, b)
        swapped = spectral_distance(a, b) + spectral_distance(b, a)
        self.assertGreater(swapped, matched)
        with self.assertRaisesRegex(ValueError, "audible"):
            cepstra(np.zeros(RATE))
