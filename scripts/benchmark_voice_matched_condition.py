"""Compare two fixed speaker conditions on a bounded, synthetic-only input stream."""

from __future__ import annotations

import io
import json
import struct
import sys
from pathlib import Path
from typing import Any, cast

import numpy as np  # type: ignore[import-not-found]
import numpy.typing as npt  # type: ignore[import-not-found]
import torch  # type: ignore[import-not-found]

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.voice_openvoice import (  # noqa: E402
    OUTPUT_RATE,
    SpeakerFlow,
    load_model,
    pool_speaker_references,
    spectrogram,
)

HEADER = struct.Struct("<II")


class MatchedCondition:
    """Regress the target speaker's within-reading variation on the matched source variation."""

    def __init__(self, targets: list[torch.Tensor], sources: list[torch.Tensor]) -> None:
        if len(targets) != len(sources) or not 2 <= len(targets) <= 6:
            raise ValueError("Invalid matched reference bank")
        self.target = pool_speaker_references(targets, "consensus")
        self.source = pool_speaker_references(sources, "consensus")
        residuals_x = torch.stack(sources) - self.source
        residuals_y = torch.stack(targets) - self.target
        # A common scalar avoids estimating a 256-dimensional transformation from five or six pairs.
        energy = residuals_x.square().sum()
        slope = float((residuals_x * residuals_y).sum() / energy.clamp_min(1e-8))
        self.gain = 0.5 * min(1.0, max(0.0, slope))
        lengths = torch.linalg.vector_norm(residuals_y.flatten(1), dim=1)
        self.radius = float(torch.quantile(lengths, 0.5))

    def predict(self, source: torch.Tensor) -> torch.Tensor:
        delta = self.gain * (source - self.source)
        scale = min(1.0, self.radius / max(float(delta.norm()), 1e-8))
        return self.target + scale * delta


def select_condition(
    targets: list[torch.Tensor], sources: list[torch.Tensor]
) -> tuple[MatchedCondition, dict[str, float | int]]:
    if len(targets) != len(sources) or not 3 <= len(targets) <= 6:
        raise ValueError("At least three verified pairs are required")
    baseline_error = 0.0
    corrected_error = 0.0
    wins = 0
    for i in range(len(targets)):
        train = MatchedCondition(targets[:i] + targets[i + 1 :], sources[:i] + sources[i + 1 :])
        baseline = float((train.target - targets[i]).square().sum())
        corrected = float((train.predict(sources[i]) - targets[i]).square().sum())
        baseline_error += baseline
        corrected_error += corrected
        wins += int(corrected < baseline)
    fitted = MatchedCondition(targets, sources)
    ratio = corrected_error / baseline_error if baseline_error > 1e-8 else 1.0
    # Require a majority of held-out enrollment prompts and a 2% reduction in total squared error.
    if 2 * wins <= len(targets) or ratio >= 0.98:
        fitted.gain = 0.0
    return fitted, {
        "pairs": len(targets),
        "gain": fitted.gain,
        "enrollmentErrorRatio": ratio,
        "wins": wins,
    }


def read_exact(count: int) -> bytearray:
    packet = bytearray(count)
    view = memoryview(packet)
    used = 0
    while used < count:
        n = cast(io.BufferedReader, sys.stdin.buffer).readinto(view[used:])
        if not n:
            raise ValueError("Incomplete synthetic fixture")
        used += n
    return packet


def read_audio(max_seconds: int) -> tuple[npt.NDArray[np.float32], int]:
    rate, length = HEADER.unpack(read_exact(HEADER.size))
    if not 8000 <= rate <= 48000 or not rate // 8 <= length <= rate * max_seconds:
        raise ValueError("Invalid synthetic fixture length")
    samples = np.frombuffer(read_exact(length * 4), dtype="<f4")
    if not np.isfinite(samples).all() or np.abs(samples).max() > 1.00001:
        raise ValueError("Invalid synthetic samples")
    return samples, rate


def representation(model: Any, audio: tuple[npt.NDArray[np.float32], int]) -> torch.Tensor:
    spec = spectrogram(*audio)
    return model.ref_enc(spec.transpose(1, 2)).unsqueeze(-1)


def main() -> None:
    if sys.argv[1:] != ["--synthetic-matched-trial"]:
        raise ValueError("This evaluator requires the synthetic fixture runner")
    pairs, count = HEADER.unpack(read_exact(HEADER.size))
    if not 3 <= pairs <= 6 or not 1 <= count <= 8:
        raise ValueError("Invalid synthetic trial dimensions")
    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    torch.manual_seed(0)
    model = load_model()
    with torch.inference_mode():
        targets: list[torch.Tensor] = []
        sources: list[torch.Tensor] = []
        for group in (targets, sources):
            for _ in range(pairs):
                audio = read_audio(6 if group is targets else 15)
                try:
                    group.append(representation(model, audio))
                finally:
                    audio[0].fill(0)
        fitted, summary = select_condition(targets, sources)
        spec = json.dumps(summary, allow_nan=False).encode("ascii")
        sys.stdout.buffer.write(struct.pack("<I", len(spec)))
        sys.stdout.buffer.write(spec)
        static = SpeakerFlow(model, fitted.target)
        for _ in range(count):
            audio = read_audio(15)
            try:
                source = representation(model, audio)
                dynamic = SpeakerFlow(model, fitted.predict(source))
                for flow in (static, dynamic):
                    signal = flow.convert(*audio)
                    if len(signal) > OUTPUT_RATE * 16:
                        raise ValueError("Invalid synthetic output")
                    sys.stdout.buffer.write(HEADER.pack(OUTPUT_RATE, len(signal)))
                    sys.stdout.buffer.write(signal.astype("<f4", copy=False).data)
                    signal.fill(0)
            finally:
                audio[0].fill(0)
        if sys.stdin.buffer.read(1):
            raise ValueError("Unexpected input")
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError):
        sys.exit(1)
