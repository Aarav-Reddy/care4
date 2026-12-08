"""Compare two verified readings against the fixed CommonAccent reference groups."""

from __future__ import annotations

import io
import math
import os
import select
import struct
import sys
import threading
import time
from pathlib import Path
from typing import cast

# Indices correspond to the authors' encoder. The original table contains "southatlandtic".
LABELS = (
    "england",
    "us",
    "canada",
    "australia",
    "indian",
    "scotland",
    "ireland",
    "african",
    "malaysia",
    "newzealand",
    "southatlandtic",
    "bermuda",
    "philippines",
    "hongkong",
    "wales",
    "singapore",
)
WEAK = 255


def offline(event: str, _args: tuple[object, ...]) -> None:
    if event in {"socket.connect", "socket.bind", "socket.getaddrinfo", "socket.sendto"}:
        raise PermissionError("Network access disabled for this worker")


def keep_owner(parent: int, deadline: float) -> None:
    # The caller keeps the input pipe open. Revocation or worker termination closes it.
    while os.getppid() == parent and time.monotonic() < deadline:
        if select.select([sys.stdin.buffer], [], [], 0.10)[0]:
            break
    os._exit(1)


def exact_bytes(count: int) -> bytearray:
    out = bytearray(count)
    used = 0
    while used < count:
        added = cast(io.BufferedReader, sys.stdin.buffer).readinto(memoryview(out)[used:])
        if not added:
            raise ValueError("Incomplete audio input")
        used += added
    return out


def run() -> None:
    if len(sys.argv) != 2 or os.getppid() != int(sys.argv[1]):
        raise ValueError("Missing parent")
    sys.addaudithook(offline)
    # Read and validate the bounded frame headers before loading large libraries.
    recordings = []
    for _ in range(2):
        rate, count = struct.unpack("<II", exact_bytes(8))
        if not 8000 <= rate <= 48000 or not rate // 2 <= count <= rate * 6:
            raise ValueError("Invalid sample count")
        recordings.append((rate, exact_bytes(count * 4)))
    threading.Thread(
        target=keep_owner, args=(int(sys.argv[1]), time.monotonic() + 45), daemon=True
    ).start()

    # The isolated model runtime supplies these libraries.
    import numpy as np  # type: ignore[import-not-found]
    import torch  # type: ignore[import-not-found]
    from scipy.signal import resample_poly  # type: ignore[import-untyped]
    from speechbrain.lobes.features import Fbank  # type: ignore[import-not-found]
    from speechbrain.lobes.models.ECAPA_TDNN import (  # type: ignore[import-not-found]
        ECAPA_TDNN,
        Classifier,
    )
    from speechbrain.processing.features import InputNormalization  # type: ignore[import-not-found]

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts.prepare_commonaccent import verified_asset

    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    torch.manual_seed(0)
    pairs = [f"'{key}' => {i}" for i, key in enumerate(LABELS)]
    if verified_asset("accent_encoder.txt").decode().splitlines() != pairs + [
        "================",
        "'starting_index' => 0",
    ]:
        raise ValueError("Unsupported label order")
    # Recreate only the published module types. No YAML constructor or downloaded code executes.
    fbank = Fbank(n_mels=80).eval()
    norm = InputNormalization(norm_type="sentence", std_norm=False).eval()
    encoder = ECAPA_TDNN(
        input_size=80,
        activation=torch.nn.LeakyReLU,
        channels=[1024, 1024, 1024, 1024, 3072],
        kernel_sizes=[5, 3, 3, 3, 1],
        dilations=[1, 2, 3, 4, 1],
        attention_channels=128,
        lin_neurons=192,
    ).eval()
    head = Classifier(input_size=192, out_neurons=len(LABELS)).eval()
    for module, filename in ((encoder, "embedding_model.ckpt"), (head, "classifier.ckpt")):
        state = torch.load(
            io.BytesIO(verified_asset(filename)), map_location="cpu", weights_only=True
        )
        module.load_state_dict(state, strict=True)

    winners = []
    with torch.inference_mode():
        for rate, buf in recordings:
            signal = np.frombuffer(buf, dtype="<f4")
            if not np.isfinite(signal).all() or np.max(np.abs(signal)) > 1:
                raise ValueError("Invalid samples")
            if rate != 16000:
                factor = math.gcd(rate, 16000)
                signal = resample_poly(signal, 16000 // factor, rate // factor)
            if np.max(np.abs(signal)) < 0.012 or np.mean(signal * signal) < 1e-6:
                winners.append(WEAK)
                signal.fill(0)
                buf[:] = bytes(len(buf))
                continue
            wave = torch.from_numpy(signal).reshape(1, -1)
            lengths = torch.ones(1)
            feat = norm(fbank(wave), lengths)
            scores = head(encoder(feat, lengths)).reshape(-1)
            if scores.shape != (len(LABELS),) or not bool(torch.isfinite(scores).all()):
                raise ValueError("Invalid model result")
            values, indices = scores.topk(2)
            # The head returns cosines. These cutoffs are abstention heuristics, not probabilities.
            strong = float(values[0]) >= 0.15 and float(values[0] - values[1]) >= 0.035
            winners.append(int(indices[0]) if strong else WEAK)
            signal.fill(0)
            buf[:] = bytes(len(buf))
    sys.stdout.buffer.write(bytes(winners))
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    try:
        run()
    except Exception:
        sys.exit(1)
