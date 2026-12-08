"""Independent known-resonance and unchanged-signal controls, using generated signals."""

import importlib.util
import unittest

if importlib.util.find_spec("scipy") and importlib.util.find_spec("numpy"):
    import numpy as np
    from scipy.ndimage import gaussian_filter1d
    from scipy.signal import welch

    from scripts.benchmark_voice_formant_warp import Warp, apply_formant_warp, fit_formant_warp
else:
    np = None


def vowel(formants, stretch, f0, rate, duration):
    t = np.arange(round(rate * duration)) / rate
    wave = np.zeros_like(t)
    for harmonic in range(1, int(0.45 * rate / f0) + 1):
        hz = harmonic * f0
        # Sum three smooth resonances in the magnitude response of a harmonic source.
        power = 0.018 + sum(
            strength * np.exp(-0.5 * ((hz - stretch * center) / width) ** 2)
            for center, width, strength in zip(
                formants, (90, 110, 150), (1, 0.83, 0.6), strict=True
            )
        )
        wave += power * np.sin(2 * np.pi * hz * t + harmonic * 0.14)
    ramp = np.minimum(1, np.minimum(t, np.maximum(0, duration - t)) / 0.018)
    return np.float32(0.45 * wave * ramp / max(abs(wave)))


def phrase(order, stretch, f0, rate, pace=1.0):
    result = []
    for i, formants in enumerate(order):
        result.append(vowel(formants, stretch, f0 + i * 6, rate, (0.24 + 0.02 * i) * pace))
        result.append(np.zeros(round(rate * 0.04), np.float32))
    return np.concatenate(result)


def independent_envelope(wave, rate):
    frequencies, power = welch(wave, rate, nperseg=512, noverlap=256, nfft=2048)
    smooth = 10 * np.log10(np.maximum(gaussian_filter1d(power, 8), 1e-12))
    return frequencies, smooth


@unittest.skipUnless(np is not None, "Requires the local voice runtime")
class FormantWarpTests(unittest.TestCase):
    rate = 16000
    vowels = [(500, 1550, 2750), (730, 1100, 2500), (400, 2100, 2850), (600, 1550, 2400)]

    def test_known_resonance_shift_generalizes_to_an_unseen_vowel(self):
        pairs = []
        for i in range(4):
            sequence = self.vowels[i:] + self.vowels[:i]
            source = phrase(sequence, 1, 96 + 4 * i, 24000)
            target = phrase(sequence, 1.05, 97 + 4 * i, self.rate, 1.04)
            pairs.append((source, 24000, target, self.rate))
        warp = fit_formant_warp(pairs)
        self.assertNotEqual(warp, Warp())
        source = vowel((450, 1800, 2650), 1, 104, self.rate, 0.52)
        target = vowel((450, 1800, 2650), 1.05, 104, self.rate, 0.52)
        moved = apply_formant_warp(source, self.rate, warp)
        f, ideal = independent_envelope(target, self.rate)
        _, base = independent_envelope(source, self.rate)
        _, corrected = independent_envelope(moved, self.rate)
        band = (f > 250) & (f < 3600)
        old_error = float(np.mean(np.abs(base[band] - ideal[band])))
        new_error = float(np.mean(np.abs(corrected[band] - ideal[band])))
        self.assertLess(new_error, 0.87 * old_error)

        # Estimate two peaks with an estimator independent of the training cepstrum.
        def peak_error(contour):
            total = 0
            for expected in (1800 * 1.05, 2650 * 1.05):
                local = abs(f - expected) < 220
                total += abs(f[local][np.argmax(contour[local])] - expected)
            return total

        self.assertLess(peak_error(corrected), peak_error(base))
        self.assertEqual(moved.shape, source.shape)

    def test_identical_pairs_return_exact_identity(self):
        pairs = []
        for i in range(4):
            signal = phrase(self.vowels[i:] + self.vowels[:i], 1, 105, self.rate)
            pairs.append((signal, self.rate, signal.copy(), self.rate))
        calculated = fit_formant_warp(pairs)
        self.assertEqual(calculated, Warp())
        np.testing.assert_array_equal(apply_formant_warp(signal, self.rate, calculated), signal)

    def test_noise_silence_and_unvoiced_tails_remain_exact(self):
        noise = np.random.default_rng(176).normal(0, 0.07, self.rate).astype(np.float32)
        warp = Warp((-0.05, -0.025, -0.05, -0.025))
        for signal in (noise, np.zeros_like(noise)):
            np.testing.assert_array_equal(apply_formant_warp(signal, self.rate, warp), signal)
        tone = phrase(self.vowels, 1, 102, self.rate)
        mixed = np.concatenate((tone, noise))
        moved = apply_formant_warp(mixed, self.rate, warp)
        np.testing.assert_array_equal(moved[-self.rate // 2 :], noise[-self.rate // 2 :])
        self.assertEqual(fit_formant_warp([(noise, self.rate, noise, self.rate)] * 4), Warp())
        with self.assertRaises(ValueError):
            fit_formant_warp([(noise, self.rate, noise, self.rate)] * 3)
