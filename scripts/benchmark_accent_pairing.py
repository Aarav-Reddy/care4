"""Compare two synthetic source settings with their matching and swapped clones."""

from __future__ import annotations

import hashlib
import io
import json
import wave
from pathlib import Path
from typing import Any

import numpy as np  # type: ignore[import-not-found]
from scipy.fft import dct  # type: ignore[import-untyped]
from scipy.spatial.distance import cdist  # type: ignore[import-untyped]

TRIAL = Path(__file__).resolve().parents[1] / ".care4/voice-evaluation/accent-transfer"
SOURCES = ("indian", "nigerian", "hong-kong", "control")
ARMS = ("openvoice-two", "openvoice-six", "qwen-two", "qwen-six")
RATE = 24000


def cepstra(pcm: Any) -> Any:
    frames = np.lib.stride_tricks.sliding_window_view(pcm, 600)[::240]
    levels = np.mean(frames**2, axis=1)
    active = np.flatnonzero(levels > max(1e-10, float(levels.max()) * 1e-4))
    if not active.size:
        raise ValueError("No audible signal")
    windows = frames[active[0] : active[-1] + 1] * np.hanning(600)
    power = np.abs(np.fft.rfft(windows, n=1024, axis=1)) ** 2
    frequencies = np.fft.rfftfreq(1024, 1 / RATE)
    edges = 700 * np.expm1(np.linspace(np.log1p(60 / 700), np.log1p(7600 / 700), 32))
    left = (frequencies - edges[:-2, None]) / (edges[1:-1] - edges[:-2])[:, None]
    right = (edges[2:, None] - frequencies) / (edges[2:] - edges[1:-1])[:, None]
    bands = power @ np.maximum(0, np.minimum(left, right)).T
    return dct(np.log(np.maximum(bands, 1e-10)), type=2, norm="ortho", axis=1)[:, 1:13]


def spectral_distance(first: Any, second: Any) -> float:
    costs = cdist(first, second) / np.sqrt(first.shape[1])
    previous = np.full(len(second) + 1, np.inf)
    previous[0] = 0
    for frame in costs:
        current = np.full(len(second) + 1, np.inf)
        for j, value in enumerate(frame, start=1):
            current[j] = value + min(current[j - 1], previous[j], previous[j - 1] + value)
        previous = current
    return float(previous[-1]) / (len(first) + len(second))


def read_json(name: str) -> Any:
    path = TRIAL / name
    if path.resolve() != path or path.stat().st_size > 512 * 1024:
        raise ValueError("Invalid synthetic manifest")
    return json.loads(path.read_bytes())


def load_features(speaker: str, arm: str, sentence: int, item: dict[str, Any]) -> Any:
    path = TRIAL / f"{speaker}-{arm}-{sentence}.wav"
    if item["file"] != path.name or path.resolve() != path or path.stat().st_size > 44 + 30 * RATE:
        raise ValueError("Invalid synthetic WAV")
    blob = path.read_bytes()
    if hashlib.sha256(blob).hexdigest() != item["sha256"]:
        raise ValueError("Synthetic WAV differs from the generator manifest")
    with wave.open(io.BytesIO(blob)) as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, RATE):
            raise ValueError("Unexpected synthetic audio format")
        pcm = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").astype(np.float64)
    return cepstra(pcm / 32768)


def main() -> None:
    manifest = read_json("source-manifest.json")
    if manifest["syntheticOnly"] is not True or {s["id"] for s in manifest["sources"]} != set(
        SOURCES
    ):
        raise ValueError("Incomplete synthetic source panel")
    features: dict[tuple[str, str, int], Any] = {}
    for source in manifest["sources"]:
        speaker = source["id"]
        for i, item in enumerate(source["reference"]):
            features[speaker, "reference", i] = load_features(speaker, "reference", i, item)
        for arm in ARMS:
            batch = read_json(f"{speaker}-{arm}.json")
            if batch["source"] != speaker or batch["arm"] != arm:
                raise ValueError("Invalid synthetic arm")
            for item in batch["clips"]:
                i = item["index"]
                if i not in (0, 1) or item["text"] != source["reference"][i]["text"]:
                    raise ValueError("Mismatched synthetic sentence")
                features[speaker, arm, i] = load_features(speaker, arm, i, item)
    rows = []
    for arm in ARMS:
        for speaker in SOURCES[:-1]:
            for i in range(2):
                if (speaker, arm, i) not in features or ("control", arm, i) not in features:
                    rows.append(dict(arm=arm, source=speaker, sentence=i, status="unavailable"))
                    continue
                edited, stock = (
                    features[speaker, "reference", i],
                    features["control", "reference", i],
                )
                clone, baseline = features[speaker, arm, i], features["control", arm, i]
                matched = spectral_distance(edited, clone) + spectral_distance(stock, baseline)
                exchanged = spectral_distance(edited, baseline) + spectral_distance(stock, clone)
                rows.append(
                    dict(
                        arm=arm,
                        source=speaker,
                        sentence=i,
                        matched=matched,
                        exchanged=exchanged,
                        advantage=exchanged - matched,
                        status="scored",
                    )
                )
    print(json.dumps({"version": 1, "syntheticOnly": True, "rows": rows}, indent=2))


if __name__ == "__main__":
    main()
