"""Speak new English text with one of the fixed synthetic Care4 research voices."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import signal
import stat
import sys
import unicodedata
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any, BinaryIO

ROOT = Path(__file__).resolve().parents[1]
FAMILIES = {"tokens": "weight-adapter-v1", "decoder": "decoder-adapter-v1"}
SEED = 71003


def read_sentence(stream: BinaryIO) -> str:
    data = stream.read(723)
    if len(data) > 722:
        raise ValueError("Use one sentence of up to 180 characters")
    text = unicodedata.normalize("NFC", data.removesuffix(b"\n").removesuffix(b"\r").decode())
    text = text.strip(" ")
    if not 1 <= len(text) <= 180 or any(
        unicodedata.category(c)[0] not in "LMN" and c not in """ ,.!?'":()-‘’“”–—""" for c in text
    ):
        raise ValueError("Use one English sentence with ordinary punctuation")
    if not any(c.isalpha() for c in text) or len(text.split()) > 22:
        raise ValueError("Use a sentence with one to twenty-two words")
    return text


def load_update(family: str, speaker: str, readings: str) -> Any:
    from safetensors.torch import load  # type: ignore[import-not-found]

    from scripts.benchmark_qwen_voice import REVISION
    from scripts.benchmark_voice_weight_adapter import TRAINING_SHA, digest, read_bytes

    inventory = json.loads(
        read_bytes(ROOT / "docs/research/voice-weight-adapter-artifacts.json", 32768)
    )
    if (
        inventory.get("version") != 1
        or inventory.get("revision") != REVISION
        or inventory.get("enrollmentSha256") != TRAINING_SHA
    ):
        raise ValueError("Fitted weights require the registered checkpoint and enrollment")
    if (
        family not in FAMILIES
        or speaker not in ("kokoro", "kitten")
        or readings not in ("two", "six")
    ):
        raise ValueError("Unknown fitted research voice")
    filename = f"{speaker}-{readings}.safetensors"
    item = inventory["weights"][family][filename]
    path = ROOT / ".care4/voice-evaluation" / FAMILIES[family] / filename
    if path.resolve() != path:
        raise ValueError("Invalid fitted weight path")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size == item["bytes"] <= 16 << 20:
            raise ValueError("Invalid fitted weight size")
        raw = f.read(info.st_size + 1)
    if len(raw) != info.st_size or digest(raw) != item["sha256"]:
        raise ValueError("Fitted weights differ from the trial")
    key = "talker.codec_head.delta" if family == "tokens" else "decoder.decoder.6.conv.weight.delta"
    tensors = load(raw)
    if set(tensors) != {key}:
        raise ValueError("Unexpected tensor in fitted weights")
    return tensors[key]


@contextlib.contextmanager
def apply_decoder_delta(model: Any, delta: Any) -> Iterator[None]:
    import torch  # type: ignore[import-not-found]

    from scripts.qwen_decoder_accent_trial import TENSOR, WEIGHT_SHAPE

    weight = model.model.speech_tokenizer.model.get_parameter(TENSOR)
    if (
        tuple(weight.shape) != WEIGHT_SHAPE
        or delta.shape != weight.shape
        or delta.dtype != weight.dtype
        or not torch.isfinite(delta).all()
    ):
        raise ValueError("Unexpected decoder weights")
    original = weight.detach().clone()
    with torch.no_grad():
        try:
            weight.copy_(original + delta)
            yield
        finally:
            weight.copy_(original)


def audition(speaker: str, family: str, readings: str, text: str, seed: int = SEED) -> bytes:
    from scripts.benchmark_qwen_voice import load_model, pool_speakers
    from scripts.benchmark_voice_weight_adapter import generate_pcm, read_enrollment, speech_context
    from scripts.qwen_accent_weights import apply_codec_delta

    model = load_model()
    import torch

    count = {"two": 2, "six": 6}[readings]
    texts, takes = read_enrollment(speaker)
    with torch.inference_mode():
        prompt, vectors = speech_context(model, texts[:count], takes[:count])
        condition = replace(prompt, ref_spk_embedding=pool_speakers(vectors))
        limit = min(140, max(96, 7 * len(text.split())))
        if family == "base":
            return generate_pcm(model, condition, text, seed, limit)
        delta = load_update(family, speaker, readings)
        update = apply_codec_delta if family == "tokens" else apply_decoder_delta
        with update(model, delta):
            return generate_pcm(model, condition, text, seed, limit)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Read English text from stdin and write a synthetic WAV to stdout."
    )
    parser.add_argument("speaker", choices=("kokoro", "kitten"))
    parser.add_argument("model", choices=("base", *FAMILIES))
    parser.add_argument("readings", choices=("two", "six"))
    args = parser.parse_args()
    if sys.stdout.isatty():
        raise ValueError("Redirect WAV output to a new file")
    text = read_sentence(sys.stdin.buffer)
    sys.path.insert(0, str(ROOT))
    signal.alarm(300)
    # Some native wrappers print status on stdout. Keep all model diagnostics out of the WAV.
    with contextlib.redirect_stdout(io.StringIO()):
        wav = audition(args.speaker, args.model, args.readings, text)
    sys.stdout.buffer.write(wav)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(
            "Local speech failed. Check the text, voice assets and fitted weights.", file=sys.stderr
        )
        raise SystemExit(1) from error
