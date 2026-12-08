"""Fit and audition two bounded Qwen head updates on fixed synthetic sources."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import signal
import stat
import sys
import tempfile
import wave
from dataclasses import replace
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / ".care4/voice-evaluation/weight-adapter-v1"
PROTOCOL = ROOT / "docs/research/voice-weight-adapter-protocol.json"
PROTOCOL_SHA = "77c8a01312e6aee7bc3713c8de66f948fa198d3f6c44b81f1518d8a9b0698281"
TRAINING_SHA = "5d8994b7bdef4dfe2c8fc04957a867c25f979473a3fdac4ee3c459268e3911f8"
REFERENCES_SHA = "473a48ae8c89124f4e09029d2a1b528c4113c62a8a580792539a248a07a14bf0"
SPEAKERS = ("kokoro", "kitten")
ARMS = ("base-two", "adapt-two", "base-six", "adapt-six")
RATE = 24000


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_bytes(path: Path, limit: int, expected: str | None = None) -> bytes:
    if path.resolve() != path or path.parent not in (DIR, PROTOCOL.parent):
        raise ValueError("Unexpected experiment path")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise ValueError("Invalid experiment artifact")
        data = handle.read(info.st_size + 1)
    if len(data) != info.st_size or (expected is not None and digest(data) != expected):
        raise ValueError("Experiment artifact differs from its frozen digest")
    return data


def store(name: str, data: bytes) -> str:
    if Path(name).name != name or DIR.resolve() != DIR:
        raise ValueError("Invalid experiment destination")
    with tempfile.NamedTemporaryFile(dir=DIR) as draft:
        draft.write(data)
        draft.flush()
        try:
            os.link(draft.name, DIR / name)
        except FileExistsError:
            if read_bytes(DIR / name, len(data)) != data:
                raise ValueError("A different experiment file exists") from None
    return digest(data)


def json_bytes(value: Any) -> bytes:
    return (json.dumps(value, indent=2, allow_nan=False) + "\n").encode()


def read_enrollment(speaker: str) -> tuple[list[str], list[Any]]:
    import numpy as np  # type: ignore[import-not-found]

    rows = json.loads(read_bytes(DIR / "training.json", 16000, TRAINING_SHA))["clips"]
    selected = [row for row in rows if row["speaker"] == speaker]
    if len(selected) != 6:
        raise ValueError("Expected six enrollment readings")
    texts, recordings = [], []
    for i, row in enumerate(selected):
        file = f"{speaker}-enroll-{i}.wav"
        if (row["arm"], row["index"], row["file"]) != ("enroll", i, file):
            raise ValueError("Invalid synthetic enrollment order")
        data = read_bytes(DIR / file, 44 + 2 * RATE * 8, row["sha256"])
        with wave.open(io.BytesIO(data)) as source:
            frames = source.getnframes()
            if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (
                1,
                2,
                RATE,
            ):
                raise ValueError("Expected mono PCM16 enrollment at 24 kHz")
            if not RATE // 4 <= frames <= 8 * RATE:
                raise ValueError("Invalid enrollment length")
            pcm = np.frombuffer(source.readframes(frames), dtype="<i2").astype("float32") / 32768
            if len(pcm) != frames:
                raise ValueError("Truncated enrollment")
            recordings.append(pcm)
            texts.append(row["text"])
    return texts, recordings


def wav_bytes(pcm: Any, rate: int) -> bytes:
    import numpy as np

    if (
        rate != RATE
        or pcm.ndim != 1
        or not RATE // 4 <= len(pcm) <= 12 * RATE
        or not np.isfinite(pcm).all()
        or np.abs(pcm).max() <= 0.001
    ):
        raise ValueError("Invalid Qwen output")
    scaled = pcm / max(1.0, float(np.abs(pcm).max()))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as destination:
        destination.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        destination.writeframes(np.rint(scaled * 32767).astype("<i2").tobytes())
    return buffer.getvalue()


def speech_context(model: Any, texts: list[str], takes: list[Any]) -> tuple[Any, list[Any]]:
    import numpy as np

    prompt = model.create_voice_clone_prompt(
        ref_audio=(np.concatenate([takes[0], np.zeros(3840, np.float32), takes[1]]), RATE),
        ref_text=" ".join(texts[:2]),
    )[0]
    vectors = [model.model.extract_speaker_embedding(audio=t, sr=RATE) for t in takes]
    return prompt, vectors


def generate_pcm(model: Any, condition: Any, text: str, seed: int, token_limit: int = 96) -> bytes:
    import numpy as np
    import torch  # type: ignore[import-not-found]

    torch.manual_seed(seed)
    outputs, rate = model.generate_voice_clone(
        text=text,
        language="English",
        voice_clone_prompt=[condition],
        do_sample=True,
        top_p=0.9,
        top_k=50,
        temperature=0.9,
        subtalker_dosample=True,
        subtalker_top_k=50,
        subtalker_top_p=0.9,
        subtalker_temperature=0.9,
        max_new_tokens=token_limit,
        non_streaming_mode=True,
    )
    return wav_bytes(np.asarray(outputs[0]), rate)


def render(model: Any, speaker: str, protocol: Any) -> None:
    import torch
    from safetensors.torch import save  # type: ignore[import-not-found]

    from scripts.benchmark_qwen_voice import pool_speakers
    from scripts.qwen_accent_weights import (
        apply_codec_delta,
        codec_metrics,
        fit_codec_delta,
        teacher_forced_frames,
    )

    texts, takes = read_enrollment(speaker)
    if any(item["text"] in texts for item in protocol["sentences"]):
        raise ValueError("Test text overlaps enrollment")
    clips, updates = [], []
    weight = model.model.talker.codec_head.weight
    with torch.inference_mode():
        anchor = model.create_voice_clone_prompt(
            ref_audio=(takes[0], RATE), x_vector_only_mode=True
        )[0]
        prompt, vectors = speech_context(model, texts, takes)
        states = [
            teacher_forced_frames(model, text, pcm, anchor)
            for text, pcm in zip(texts, takes, strict=True)
        ]
        for count, label in ((2, "two"), (6, "six")):
            condition = replace(prompt, ref_spk_embedding=pool_speakers(vectors[:count]))
            hidden = torch.cat([h for h, _ in states[:count]])
            targets = torch.cat([y for _, y in states[:count]])
            delta = fit_codec_delta(weight, hidden, targets, rank=16, strength=1.0)
            name = f"{speaker}-{label}.safetensors"
            # Safetensors metadata order is unspecified. Serialize the fixed tensor key alone.
            # The external manifest binds the weight bytes to model, speaker and source data.
            blob = save({"talker.codec_head.delta": delta.contiguous()})
            update = {
                "readings": count,
                "file": name,
                "sha256": store(name, blob),
                "tensor": "talker.codec_head.weight",
                "rankLimit": 16,
                "shape": list(weight.shape),
                "changedWeights": int(
                    torch.count_nonzero((weight.float() + delta).to(weight.dtype) != weight)
                ),
                "baseFit": codec_metrics(weight, hidden, targets),
            }
            for adjusted in (False, True):
                arm = ("adapt-" if adjusted else "base-") + label
                context = apply_codec_delta(model, delta) if adjusted else contextlib.nullcontext()
                with context:
                    if adjusted:
                        update["adaptedFit"] = codec_metrics(weight, hidden, targets)
                    for index, item in enumerate(protocol["sentences"]):
                        file = f"{speaker}-{arm}-{index}.wav"
                        sha = store(
                            file, generate_pcm(model, condition, item["text"], item["seed"])
                        )
                        clips.append(
                            dict(
                                speaker=speaker,
                                arm=arm,
                                index=index,
                                text=item["text"],
                                file=file,
                                sha256=sha,
                            )
                        )
                print(speaker, arm, "complete", flush=True)
            updates.append(update)
    store(
        speaker + "-fit.json",
        json_bytes(
            {
                "version": 1,
                "syntheticOnly": True,
                "protocolSha256": PROTOCOL_SHA,
                "sourceSha256": TRAINING_SHA,
                "updates": updates,
                "clips": clips,
            }
        ),
    )


def seal(protocol: Any) -> None:
    refs = json.loads(read_bytes(DIR / "references.json", 10000, REFERENCES_SHA))["clips"]
    rows = list(refs)
    for speaker in SPEAKERS:
        record = json.loads(read_bytes(DIR / (speaker + "-fit.json"), 64000))
        if (record["protocolSha256"], record["sourceSha256"]) != (PROTOCOL_SHA, TRAINING_SHA):
            raise ValueError("Mismatched model trial")
        rows.extend(record["clips"])
    expected = {(s, a, i) for s in SPEAKERS for a in ("reference", *ARMS) for i in (0, 1)}
    for row in rows:
        s, a, i = row["speaker"], row["arm"], row["index"]
        if (s, a, i) not in expected or row["text"] != protocol["sentences"][i]["text"]:
            raise ValueError("Duplicate or unexpected test recording")
        expected.remove((s, a, i))
        if row["file"] != f"{s}-{a}-{i}.wav":
            raise ValueError("Unexpected output name")
        read_bytes(DIR / row["file"], 44 + 2 * RATE * 12, row["sha256"])
    if expected:
        raise ValueError("Incomplete speaker comparison")
    store("outputs.json", json_bytes({"version": 1, "syntheticOnly": True, "clips": rows}))
    print("Sealed 20 hash-checked evaluation recordings.")


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in (*SPEAKERS, "seal"):
        raise ValueError("Select one synthetic speaker or seal")
    protocol = json.loads(read_bytes(PROTOCOL, 8192, PROTOCOL_SHA))
    if sys.argv[1] == "seal":
        seal(protocol)
        return
    sys.path.insert(0, str(ROOT))
    from scripts.benchmark_qwen_voice import load_model

    signal.alarm(1800)
    render(load_model(), sys.argv[1], protocol)


if __name__ == "__main__":
    main()
