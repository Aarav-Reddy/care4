"""Run one bounded offline comparison with six synthetic enrollment recordings."""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import signal
import struct
import sys
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any, BinaryIO

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / ".care4/voice-models/qwen-tts-06b"
OVERLAY = ROOT / ".care4/voice-models/qwen-tts-runtime/libs"
REVISION = "5d83992436eae1d760afd27aff78a71d676296fc"
WEIGHTS = {
    "model.safetensors": (
        1829344272,
        "180b3b10eb1c9f1b4db7806d5475bae3071c0243c299d49926bab1da3b6946f6",
    ),
    "speech_tokenizer/model.safetensors": (
        682293092,
        "836b7b357f5ea43e889936a3709af68dfe3751881acefe4ecf0dbd30ba571258",
    ),
}
TEXT_ASSETS = {
    "config.json": (4494, "4e923f500f5c3eeb78d44072e7049b28817c2e04"),
    "generation_config.json": (245, "1872b16d4535564abf2db5d6debe6cddd82b7f2e"),
    "merges.txt": (1671839, "20024bfe7c83998e9aeaf98a0cd6a2ce6306c2f0"),
    "preprocessor_config.json": (127, "0525dd953bb9241912f7147666f0d535165d5d4f"),
    "tokenizer_config.json": (7344, "6ff9fd60cc623bb54bbd603cbd418c97a11528d7"),
    "vocab.json": (2776833, "4783fe10ac3adce15ac8f358ef5462739852c569"),
    "speech_tokenizer/config.json": (2336, "06cc8dc4c5ec8a1929086b71b98c313020d9268b"),
    "speech_tokenizer/configuration.json": (76, "ab58e2eaf53cd14a1a2a7527d9261ceea93a24cd"),
    "speech_tokenizer/preprocessor_config.json": (234, "ba40914f4f49ab98a8ca545d4892ef7291a39592"),
}


def verify_model(directory: Path) -> bool:
    compact = any((directory / (name + ".care4q")).exists() for name in WEIGHTS)
    if compact:
        from scripts.qwen_compact_weights import verify_compact

        for name in WEIGHTS:
            if not (directory / (name + ".care4q")).is_file():
                raise FileNotFoundError("Missing local Qwen compact talker or speech codec.")
            verify_compact(directory, name)
    assets = TEXT_ASSETS if compact else {**WEIGHTS, **TEXT_ASSETS}
    for name, (size, digest) in assets.items():
        asset = directory / name
        if not asset.is_file():
            raise FileNotFoundError(
                "Missing local Qwen Base weights or tokenizer in .care4/voice-models/qwen-tts-06b."
            )
        if asset.resolve() != asset or asset.stat().st_size != size:
            raise ValueError("Invalid local Qwen asset")
        with asset.open("rb") as file:
            if name in WEIGHTS:
                actual = hashlib.file_digest(file, "sha256").hexdigest()
            else:
                actual = hashlib.sha1(
                    f"blob {size}\0".encode() + file.read(), usedforsecurity=False
                ).hexdigest()
        if actual != digest:
            raise ValueError("Local Qwen asset verification failed")
    return compact


def exact(stream: BinaryIO, n: int) -> bytes:
    data = stream.read(n)
    if len(data) != n:
        raise ValueError("Incomplete synthetic trial")
    return data


def unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("Duplicate trial header field")
    return values


def read_trial(stream: BinaryIO, *, with_context: bool = False) -> tuple[dict[str, Any], list[Any]]:
    import numpy as np  # type: ignore[import-not-found]

    size = struct.unpack("<I", exact(stream, 4))[0]
    if size < 2 or size > 8192:
        raise ValueError("Invalid trial header size")
    header = json.loads(exact(stream, size).decode("utf-8"), object_pairs_hook=unique_keys)
    fields = {"referenceTexts", "sentences", "seeds"}
    if with_context:
        fields.add("contextPairs")
    if not isinstance(header, dict) or set(header) != fields:
        raise ValueError("Invalid trial header")
    for key, minimum, maximum in (("referenceTexts", 6, 6), ("sentences", 1, 4)):
        values = header[key]
        if (
            not isinstance(values, list)
            or not minimum <= len(values) <= maximum
            or any(
                not isinstance(v, str)
                or not 1 <= len(v) <= 180
                or not v.isascii()
                or not v.isprintable()
                or not v.strip()
                for v in values
            )
        ):
            raise ValueError("Invalid trial text")
    seeds = header["seeds"]
    if (
        not isinstance(seeds, list)
        or len(seeds) != len(header["sentences"])
        or any(type(s) is not int or not 0 <= s < 2**31 for s in seeds)
    ):
        raise ValueError("Invalid trial seeds")
    if with_context:
        pairs = header["contextPairs"]
        if not isinstance(pairs, list) or len(pairs) != len(seeds):
            raise ValueError("Invalid number of context pairs")
        for pair in pairs:
            if (
                not isinstance(pair, list)
                or len(pair) != 2
                or any(type(i) is not int for i in pair)
                or not 0 <= pair[0] < pair[1] <= 5
            ):
                raise ValueError("Invalid context readings")
    takes = []
    try:
        for _ in range(6):
            rate, count = struct.unpack("<II", exact(stream, 8))
            if rate != 16000 or not 4000 <= count <= 6 * rate:
                raise ValueError("Invalid enrollment format")
            wave = np.frombuffer(bytearray(exact(stream, count * 4)), dtype="<f4")
            takes.append(wave)
            if not np.isfinite(wave).all() or np.abs(wave).max() > 1.00001:
                raise ValueError("Invalid enrollment samples")
        if stream.read(1):
            raise ValueError("Unexpected trial input")
        return header, takes
    except Exception:
        for wave in takes:
            wave.fill(0)
        raise


def pool_speakers(vectors: list[Any]) -> Any:
    import torch  # type: ignore[import-not-found]

    if len(vectors) not in (2, 6):
        raise ValueError("Unexpected number of speaker conditions")
    stack = torch.stack(vectors).float()
    flat = stack.reshape(len(vectors), -1)
    norms = flat.norm(dim=1)
    if not torch.isfinite(flat).all() or torch.any(norms <= 1e-8):
        raise ValueError("Invalid speaker condition")
    direction = (flat / norms[:, None]).mean(0)
    length = float(direction.norm())
    if not math.isfinite(length) or length <= 1e-8:
        raise ValueError("Speaker conditions cancel")
    return (direction * (norms.mean() / length)).reshape_as(vectors[0]).to(vectors[0].dtype)


def load_model() -> Any:
    compact = verify_model(MODEL)
    if OVERLAY.resolve() != OVERLAY:
        raise ValueError("Invalid Qwen runtime path")
    if OVERLAY.is_dir():
        sys.path.insert(0, str(OVERLAY))
    for key in (
        "HF_HUB_OFFLINE",
        "TRANSFORMERS_OFFLINE",
        "HF_HUB_DISABLE_TELEMETRY",
        "HF_HUB_DISABLE_PROGRESS_BARS",
    ):
        os.environ[key] = "1"
    os.environ["TOKENIZERS_PARALLELISM"] = "false"
    os.environ["HF_HOME"] = str(OVERLAY.parent / "cache")
    os.environ["NUMBA_CACHE_DIR"] = str(OVERLAY.parent / "cache" / "numba")
    try:
        import torch
        from qwen_tts import Qwen3TTSModel  # type: ignore[import-not-found]
    except ImportError as error:
        raise RuntimeError(
            "Missing local Qwen inference libraries in qwen-tts-runtime/libs."
        ) from error
    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    if compact:
        from scripts.qwen_compact_runtime import load_compact_model

        return load_compact_model(MODEL)
    return Qwen3TTSModel.from_pretrained(
        str(MODEL), dtype=torch.float32, attn_implementation="eager", local_files_only=True
    )


def generate(
    model: Any, header: dict[str, Any], takes: list[Any], selected_arm: int | None = None
) -> Iterator[tuple[int, Any]]:
    import numpy as np
    import torch
    from scipy.signal import resample_poly  # type: ignore[import-untyped]

    vectors = []
    prompt = None
    conditions = []
    contexts: dict[tuple[int, int], Any] = {}
    try:
        with torch.inference_mode():
            if "contextPairs" in header:
                # Both arms supply exactly two genuine readings as the acoustic example.
                pairs = {(0, 1), *(tuple(pair) for pair in header["contextPairs"])}
                for left, right in sorted(pairs):
                    at_16k = np.concatenate((takes[left], np.zeros(2560, np.float32), takes[right]))
                    at_24k = resample_poly(at_16k, 3, 2).astype("float32")
                    reference_text = (
                        header["referenceTexts"][left] + " " + header["referenceTexts"][right]
                    )
                    try:
                        contexts[left, right] = model.create_voice_clone_prompt(
                            ref_audio=(at_24k, 24000), ref_text=reference_text
                        )[0]
                    finally:
                        at_16k.fill(0)
                        at_24k.fill(0)
            for i, wave in enumerate(takes):
                pcm = resample_poly(wave, 3, 2).astype("float32")
                try:
                    if i == 0:
                        prompt = model.create_voice_clone_prompt(
                            ref_audio=(pcm, 24000), ref_text=header["referenceTexts"][0]
                        )[0]
                        vectors.append(prompt.ref_spk_embedding)
                    else:
                        vectors.append(model.model.extract_speaker_embedding(audio=pcm, sr=24000))
                finally:
                    wave.fill(0)
                    pcm.fill(0)
            if prompt is None:
                raise ValueError("Missing in-context reference")
            for group in (vectors[:2], vectors):
                conditions.append(replace(prompt, ref_spk_embedding=pool_speakers(group)))
            for i, (text, seed) in enumerate(
                zip(header["sentences"], header["seeds"], strict=True)
            ):
                for arm, condition in enumerate(conditions):
                    if selected_arm is not None and arm != selected_arm:
                        continue
                    if contexts:
                        pair = (0, 1) if arm == 0 else tuple(header["contextPairs"][i])
                        condition = replace(
                            contexts[pair], ref_spk_embedding=condition.ref_spk_embedding
                        )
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
                        max_new_tokens=96,
                        non_streaming_mode=True,
                    )
                    audio = np.asarray(outputs[0], dtype="<f4").reshape(-1)
                    if (
                        rate != 24000
                        or not 6000 <= len(audio) <= rate * 12
                        or not np.isfinite(audio).all()
                    ):
                        raise ValueError("Invalid Qwen speech output")
                    audio /= max(1.0, float(np.abs(audio).max()))
                    yield rate, audio
    finally:
        for wave in takes:
            wave.fill(0)
        with torch.inference_mode():
            for vector in vectors:
                vector.zero_()
            for item in conditions:
                item.ref_spk_embedding.zero_()
            if prompt is not None and prompt.ref_code is not None:
                prompt.ref_code.zero_()
            for context in contexts.values():
                context.ref_spk_embedding.zero_()
                context.ref_code.zero_()


def main() -> None:
    modes = {
        "--synthetic-trial": (False, None),
        "--synthetic-context-trial": (True, None),
        "--synthetic-context-retry-two": (True, 0),
        "--synthetic-context-retry-six": (True, 1),
    }
    if len(sys.argv) != 2 or sys.argv[1] not in modes:
        raise ValueError("Expected a synthetic trial")
    with_context, selected_arm = modes[sys.argv[1]]
    signal.alarm(600)
    # Isolated Python excludes the package root. Resolve only this repository's helpers.
    sys.path.insert(0, str(ROOT))
    out = sys.stdout.buffer
    with contextlib.redirect_stdout(sys.stderr):
        model = load_model()
        header, takes = read_trial(sys.stdin.buffer, with_context=with_context)
        for rate, pcm in generate(model, header, takes, selected_arm):
            out.write(struct.pack("<II", rate, len(pcm)))
            out.write(pcm.data)
            out.flush()
            pcm.fill(0)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        if str(error).startswith("Missing local Qwen"):
            print(str(error), file=sys.stderr)
        # Source locations help diagnose a failed run without recording its text or audio.
        traceback = error.__traceback__
        while traceback and traceback.tb_next:
            traceback = traceback.tb_next
        if traceback is not None:
            location = traceback.tb_frame.f_code
            origin = f"{Path(location.co_filename).name}:{traceback.tb_lineno}"
            print(
                f"Qwen failure {type(error).__name__} {origin}",
                file=sys.stderr,
            )
        sys.exit(1)
