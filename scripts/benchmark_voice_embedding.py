"""Score bounded synthetic clips with the selected frozen evaluation checkpoint."""

from __future__ import annotations

import io
import struct
import sys
from pathlib import Path
from typing import cast

import numpy as np  # type: ignore[import-not-found]
import torch  # type: ignore[import-not-found]
from speechbrain.lobes.features import Fbank  # type: ignore[import-not-found]
from speechbrain.lobes.models.ECAPA_TDNN import ECAPA_TDNN  # type: ignore[import-not-found]
from speechbrain.processing.features import InputNormalization  # type: ignore[import-not-found]

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.prepare_benchmark_speaker import verified_weights  # noqa: E402
from scripts.prepare_commonaccent import verified_asset  # noqa: E402


def read_exact(count: int) -> bytearray:
    result = bytearray(count)
    used = 0
    while used < count:
        n = cast(io.BufferedReader, sys.stdin.buffer).readinto(memoryview(result)[used:])
        if not n:
            raise ValueError("Truncated synthetic fixture")
        used += n
    return result


def main() -> None:
    speaker = sys.argv[1:] == ["--synthetic-speaker-verification"]
    if not speaker and sys.argv[1:] != ["--synthetic-benchmark"]:
        raise ValueError("Expected synthetic benchmark input")
    count = struct.unpack("<I", read_exact(4))[0]
    if count not in range(16, 41, 4):
        raise ValueError("Invalid fixture count")
    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    torch.manual_seed(0)
    fbank = Fbank(n_mels=80).eval()
    normalize = InputNormalization(norm_type="sentence", std_norm=False).eval()
    encoder = ECAPA_TDNN(
        input_size=80,
        # Use the architecture in each model's published hyperparameters.
        activation=torch.nn.ReLU if speaker else torch.nn.LeakyReLU,
        channels=[1024, 1024, 1024, 1024, 3072],
        kernel_sizes=[5, 3, 3, 3, 1],
        dilations=[1, 2, 3, 4, 1],
        attention_channels=128,
        lin_neurons=192,
    ).eval()
    state = torch.load(
        io.BytesIO(verified_weights() if speaker else verified_asset("embedding_model.ckpt")),
        map_location="cpu",
        weights_only=True,
    )
    encoder.load_state_dict(state, strict=True)
    embedding = []
    with torch.inference_mode():
        for _ in range(count):
            n = struct.unpack("<I", read_exact(4))[0]
            if not 4000 <= n <= 16000 * 15:
                raise ValueError("Invalid synthetic fixture length")
            raw = read_exact(4 * n)
            pcm = np.frombuffer(raw, dtype="<f4")
            if not np.isfinite(pcm).all() or np.max(np.abs(pcm)) > 1.001:
                raise ValueError("Invalid synthetic sample")
            wave = torch.from_numpy(pcm).reshape(1, -1)
            lengths = torch.ones(1)
            vec = encoder(normalize(fbank(wave), lengths), lengths).reshape(1, -1)
            if vec.shape != (1, 192) or not bool(torch.isfinite(vec).all()):
                raise ValueError("Invalid synthetic representation")
            embedding.append(torch.nn.functional.normalize(vec))
            pcm.fill(0)
        if sys.stdin.buffer.read(1):
            raise ValueError("Unexpected benchmark data")
        bank = torch.cat(embedding, dim=0)
        # Only pairwise cosine similarities leave this process.
        matrix = bank @ bank.T
        sys.stdout.buffer.write(matrix.numpy().astype("<f4", copy=False).tobytes())
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit(1)
