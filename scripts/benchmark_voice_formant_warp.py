"""Offline trial of a bounded, speaker-specific warp of voiced spectral envelopes."""

from __future__ import annotations

import math
import struct
import sys
from dataclasses import dataclass
from typing import Any

import numpy as np  # type: ignore[import-not-found]
from scipy.signal import resample_poly  # type: ignore[import-untyped]

FREQUENCIES = np.arange(120.0, 4801.0, 40.0)
KNOTS = np.array([0.0, 450.0, 1200.0, 2300.0, 3600.0, 4800.0])
GRID = (-0.05, -0.025, 0.0, 0.025, 0.05)
GAIN_LIMIT = math.log(10) * 4 / 20
Array = Any


@dataclass(frozen=True)
class Warp:
    offsets: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)

    def input_frequencies(self, output: Array) -> Array:
        positions = KNOTS * (1 + np.array([0.0, *self.offsets, 0.0]))
        return output + np.interp(output, KNOTS, positions - KNOTS, left=0.0, right=0.0)


def frames(wave: Array, rate: int) -> tuple[Array, Array, int, int]:
    size = round(0.040 * rate)
    hop = round(0.010 * rate)
    pad = size // 2
    samples = np.pad(wave, (pad, pad + hop))
    view = np.lib.stride_tricks.sliding_window_view(samples, size)[::hop]
    return view, np.hanning(size), hop, pad


def frame_features(windows: Array, window: Array, rate: int) -> tuple[Array, Array, Array, Array]:
    spectra = np.fft.rfft(windows * window, axis=1)
    magnitude = np.abs(spectra)
    frequency = np.fft.rfftfreq(window.size, d=1 / rate)
    power = magnitude**2
    # A normalized autocorrelation peak identifies periodic excitation. The upper
    # frequency energy rule withholds hiss, even if machinery adds a narrow tone.
    corr = np.fft.irfft(power, n=window.size, axis=1)
    region = corr[:, max(1, rate // 420) : rate // 75 + 1]
    periodicity = region.max(1) / np.maximum(corr[:, 0], 1e-12)
    low = power[:, frequency < 2500].sum(1)
    high = power[:, (frequency >= 2500) & (frequency < 7000)].sum(1)
    rms = np.sqrt((windows**2).mean(1))
    voiced = (periodicity > 0.38) & (low > 1.5 * high) & (rms > max(0.0003, 0.04 * rms.max()))
    ceps = np.fft.irfft(np.log(np.maximum(magnitude, 1e-7)), n=window.size, axis=1)
    distance = np.minimum(np.arange(window.size), window.size - np.arange(window.size)) / rate
    # A short raised-cosine lifter removes individual pitch harmonics.
    taper = 0.5 + 0.5 * np.cos(np.pi * np.clip((distance - 0.0016) / 0.0012, 0, 1))
    envelope = np.fft.rfft(ceps * taper, axis=1).real
    return spectra, envelope, voiced, frequency


def interpolate_rows(rows: Array, original: Array, wanted: Array) -> Array:
    left = np.clip(np.searchsorted(original, wanted, side="right") - 1, 0, len(original) - 2)
    ratio = np.clip((wanted - original[left]) / (original[left + 1] - original[left]), 0, 1)
    return rows[:, left] * (1 - ratio) + rows[:, left + 1] * ratio


def centered(shape: Array) -> Array:
    # Remove recording level. The frequency response remains available for the loss.
    return shape - shape.mean(axis=1, keepdims=True)


def read_shapes(wave: Array, rate: int) -> Array:
    if (
        not 8000 <= rate <= 48000
        or np.ndim(wave) != 1
        or not 0.125 * rate <= len(wave) <= 15 * rate
    ):
        raise ValueError("Invalid trial recording")
    if not np.isfinite(wave).all():
        raise ValueError("Invalid trial samples")
    divisor = math.gcd(16000, rate)
    pcm = resample_poly(wave, 16000 // divisor, rate // divisor) if rate != 16000 else wave
    windows, window, _, _ = frames(pcm, 16000)
    _, bands, voiced, frequency = frame_features(windows, window, 16000)
    shapes = centered(interpolate_rows(bands[voiced], frequency, FREQUENCIES))
    # Equal per-reading influence and a bounded alignment matrix.
    if len(shapes) > 128:
        shapes = shapes[np.linspace(0, len(shapes) - 1, 128).round().astype(int)]
    return shapes


def align(source: Array, target: Array) -> tuple[Array, Array] | None:
    if min(len(source), len(target)) < 10:
        return None
    a = source / np.maximum(np.linalg.norm(source, axis=1, keepdims=True), 1e-8)
    b = target / np.maximum(np.linalg.norm(target, axis=1, keepdims=True), 1e-8)
    cost = 1 - np.clip(a @ b.T, -1, 1)
    n, m = cost.shape
    distance = np.full((n + 1, m + 1), np.inf)
    previous = np.zeros((n, m), dtype=np.uint8)
    distance[0, 0] = 0
    for i in range(n):
        for j in range(m):
            if abs((i + 0.5) / n - (j + 0.5) / m) > 0.25:
                continue
            choices = (distance[i, j], distance[i, j + 1] + 0.02, distance[i + 1, j] + 0.02)
            direction = min(range(3), key=choices.__getitem__)
            previous[i, j] = direction
            distance[i + 1, j + 1] = choices[direction] + cost[i, j]
    if not np.isfinite(distance[-1, -1]):
        return None
    rows, columns = [], []
    i, j = n - 1, m - 1
    while i >= 0 and j >= 0:
        rows.append(i)
        columns.append(j)
        direction = previous[i, j]
        i -= int(direction != 2)
        j -= int(direction != 1)
    return source[rows], target[columns]


def loss(pair: tuple[Array, Array], warp: Warp) -> float:
    source, goal = pair
    moved = interpolate_rows(source, FREQUENCIES, warp.input_frequencies(FREQUENCIES))
    predicted = centered(source + np.clip(moved - source, -GAIN_LIMIT, GAIN_LIMIT))
    # Bound the effect of individual unmatched vowel transitions and microphone peaks.
    residual = np.abs(predicted - goal)
    return float(np.mean(np.where(residual < 0.7, residual**2, 1.4 * residual - 0.49)))


def estimate(pairs: list[tuple[Array, Array]]) -> Warp:
    offsets = [0.0] * 4
    for _ in range(2):
        for k in range(4):
            best = math.inf
            selected = offsets[k]
            for amount in sorted(GRID, key=abs):
                offsets[k] = amount
                warp = Warp(tuple(offsets))  # type: ignore[arg-type]
                error = sum(loss(p, warp) for p in pairs) / len(pairs)
                error += 0.08 * sum(v**2 for v in offsets)
                if error < best:
                    best, selected = error, amount
            offsets[k] = selected
    return Warp(tuple(offsets))  # type: ignore[arg-type]


def fit_formant_warp(readings: list[tuple[Array, int, Array, int]]) -> Warp:
    """Each tuple contains converted speech, its rate, matched recorded speech, and its rate."""
    if not 4 <= len(readings) <= 6:
        raise ValueError("Four to six verified, matched readings are required")
    pairs = []
    for source, source_rate, target, target_rate in readings:
        match = align(read_shapes(source, source_rate), read_shapes(target, target_rate))
        if match is not None:
            pairs.append(match)
    identity = Warp()
    if len(pairs) < 4:
        return identity
    before, after, wins = 0.0, 0.0, 0
    for i, pair in enumerate(pairs):
        fitted = estimate(pairs[:i] + pairs[i + 1 :])
        baseline, trial = loss(pair, identity), loss(pair, fitted)
        if trial > 1.05 * baseline:
            return identity
        before += baseline
        after += trial
        wins += int(trial < baseline)
    if before < 1e-8 or after > 0.98 * before or 4 * wins < 3 * len(pairs):
        return identity
    return estimate(pairs)


def apply_formant_warp(wave: Array, rate: int, warp: Warp) -> Array:
    if warp == Warp():
        return wave.copy()
    windows, window, hop, pad = frames(wave, rate)
    spectra, bands, voiced, frequency = frame_features(windows, window, rate)
    if not np.any(voiced):
        return wave.copy()
    gain = (
        interpolate_rows(bands[voiced], frequency, warp.input_frequencies(frequency))
        - bands[voiced]
    )
    moved = spectra[voiced] * np.exp(np.clip(gain, -GAIN_LIMIT, GAIN_LIMIT))
    # Add the windowed correction to the original. Fully unvoiced intervals stay exact.
    changed = np.fft.irfft(moved - spectra[voiced], n=window.size, axis=1)
    output = np.zeros((len(windows) - 1) * hop + window.size)
    weight = np.zeros_like(output)
    for i in range(len(windows)):
        weight[i * hop : i * hop + window.size] += window**2
    for i, delta in zip(np.flatnonzero(voiced), changed, strict=True):
        output[i * hop : i * hop + window.size] += delta * window
    correction = output[pad : pad + len(wave)] / np.maximum(weight[pad : pad + len(wave)], 1e-8)
    return np.clip(wave + correction, -1, 1).astype(np.float32)


def synthetic_trial() -> None:
    """Accept only the bounded per-speaker stream produced by the offline trial."""

    def packet(limit: int) -> tuple[Array, int]:
        rate, count = struct.unpack("<II", sys.stdin.buffer.read(8))
        if not 8000 <= rate <= 48000 or not rate // 8 <= count <= rate * limit:
            raise ValueError("Invalid synthetic trial packet")
        samples = np.frombuffer(sys.stdin.buffer.read(count * 4), dtype="<f4")
        if len(samples) != count or not np.isfinite(samples).all() or np.abs(samples).max() > 1.001:
            raise ValueError("Invalid synthetic trial samples")
        return samples, rate

    num_pairs, num_outputs = struct.unpack("<II", sys.stdin.buffer.read(8))
    if not 4 <= num_pairs <= 6 or num_outputs != 4:
        raise ValueError("Invalid trial size")
    targets = [packet(6) for _ in range(num_pairs)]
    converted = [packet(15) for _ in range(num_pairs)]
    warp = fit_formant_warp(
        [(*source, *target) for source, target in zip(converted, targets, strict=True)]
    )
    sys.stdout.buffer.write(struct.pack("<4f", *warp.offsets))
    for _ in range(num_outputs):
        source, rate = packet(15)
        result = apply_formant_warp(source, rate, warp)
        sys.stdout.buffer.write(struct.pack("<II", rate, len(result)))
        sys.stdout.buffer.write(result.astype("<f4", copy=False).data)
    if sys.stdin.buffer.read(1):
        raise ValueError("Unexpected trailing input")


if __name__ == "__main__":
    if sys.argv[1:] != ["--synthetic-formant-trial"]:
        sys.exit(1)
    synthetic_trial()
