"""Decode bounded synthetic PCM with a pinned local, plain English Whisper model."""

from __future__ import annotations

import io
import json
import struct
import sys
from importlib.metadata import version
from pathlib import Path
from typing import cast

import numpy as np  # type: ignore[import-not-found]
import torch  # type: ignore[import-not-found]
import whisper  # type: ignore[import-not-found]

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.prepare_benchmark_whisper import verified_weights  # noqa: E402


def block_network(event: str, _: tuple[object, ...]) -> None:
    if event in {"socket.connect", "socket.getaddrinfo"}:
        raise RuntimeError("Network access is disabled in the synthetic decoder")


def read_exact(size: int) -> bytearray:
    data = bytearray(size)
    used = 0
    while used < size:
        n = cast(io.BufferedReader, sys.stdin.buffer).readinto(memoryview(data)[used:])
        if not n:
            raise ValueError("Incomplete synthetic fixture")
        used += n
    return data


def main() -> None:
    mode = sys.argv[1:]
    timestamps = mode == ["--synthetic-english-timestamps"]
    if mode != ["--synthetic-english"] and not timestamps:
        raise ValueError("Expected a bounded synthetic benchmark")
    count = struct.unpack("<I", read_exact(4))[0]
    if not 1 <= count <= 64:
        raise ValueError("Unsupported clip count")
    sys.addaudithook(block_network)
    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    torch.manual_seed(0)
    checkpoint = torch.load(io.BytesIO(verified_weights()), map_location="cpu", weights_only=True)
    model = whisper.Whisper(whisper.ModelDimensions(**checkpoint["dims"]))
    model.load_state_dict(checkpoint["model_state_dict"], strict=True)
    del checkpoint
    if timestamps:
        model.set_alignment_heads(whisper._ALIGNMENT_HEADS["tiny.en"])
    model = model.float().eval()
    words = []
    times = []
    options = {"word_timestamps": True} if timestamps else {}
    with torch.inference_mode():
        for _ in range(count):
            length = struct.unpack("<I", read_exact(4))[0]
            if not 4000 <= length <= 240000:
                raise ValueError("Invalid synthetic clip length")
            data = read_exact(length * 4)
            pcm = np.frombuffer(data, dtype="<f4")
            try:
                if not np.isfinite(pcm).all() or float(np.max(np.abs(pcm))) > 1.001:
                    raise ValueError("Invalid synthetic sample")
                # Decode each clip without an initial prompt or context from earlier clips.
                output = model.transcribe(
                    pcm,
                    language="en",
                    task="transcribe",
                    temperature=0.0,
                    fp16=False,
                    condition_on_previous_text=False,
                    verbose=None,
                    **options,
                )
                text = output["text"].strip()
                if not isinstance(text, str) or len(text) > 1024:
                    raise ValueError("Unsupported decoder response")
                words.append(text)
                if timestamps:
                    aligned = [
                        word for segment in output["segments"] for word in segment.get("words", [])
                    ]
                    if len(aligned) > 128:
                        raise ValueError("Unsupported decoder word count")
                    times.append(aligned)
            finally:
                pcm.fill(0)
    if sys.stdin.buffer.read(1):
        raise ValueError("Unexpected synthetic fixture data")
    output = {"transcripts": words, "runtime": version("openai-whisper"), "torch": version("torch")}
    if timestamps:
        output["wordTimestamps"] = times
    print(json.dumps(output, allow_nan=False))


if __name__ == "__main__":
    main()
