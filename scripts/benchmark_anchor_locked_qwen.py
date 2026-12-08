"""Run a post-hoc ablation with a fixed two-reading Qwen prompt and speaker vector.

Register the comparison before scoring. Reuse the primary trial's two synthetic voices,
two sentences, seeds and generation settings. Change only the saved weights: test the
paired token-head and decoder updates fit on two or six readings. Regenerate each base
once and verify it against the sealed first-two baseline. Both base labels use those
same sealed WAV bytes. Render each combined case once, without a score-based retry.
"""

from __future__ import annotations

import json
import os
import signal
import stat
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Any

from scripts.benchmark_voice_weight_adapter import (
    DIR as SOURCE,
)
from scripts.benchmark_voice_weight_adapter import (
    PROTOCOL,
    PROTOCOL_SHA,
    RATE,
    ROOT,
    SPEAKERS,
    TRAINING_SHA,
    digest,
    generate_pcm,
    json_bytes,
    read_bytes,
    read_enrollment,
    speech_context,
)
from scripts.qwen_accent_weights import apply_codec_delta
from scripts.qwen_decoder_accent_trial import TENSOR
from scripts.speak_fitted_qwen import apply_decoder_delta, load_update

OUT = SOURCE.with_name("anchor-adapter-v1")
PRIMARY_SHA = "cbf29fe889ad6dd4d842bf1a64c32a57d81dc22b4e3914f71d7388068afa1e89"
INVENTORY_SHA = "9d1a1b7aa5b11dcd2caccefaa36e24e3e8a1cd4c978b828072d842e1e490621a"
MAX_WAV_BYTES = 44 + 2 * RATE * 12


def registered_clips(manifest: Any, sentences: list[Any]) -> dict[tuple[str, str, int], Any]:
    """Select exactly the frozen first-two controls and the held-out references."""
    if manifest["version"] != 1 or manifest["syntheticOnly"] is not True:
        raise ValueError("Unexpected primary trial manifest")
    expected = {
        (speaker, arm, index)
        for speaker in SPEAKERS
        for arm in ("reference", "base-two")
        for index in range(len(sentences))
    }
    selected = {}
    for row in manifest["clips"]:
        arm = row["arm"]
        if arm not in ("reference", "base-two"):
            continue
        speaker, index = row["speaker"], row["index"]
        key = (speaker, arm, index)
        if (
            key not in expected
            or row["file"] != f"{speaker}-{arm}-{index}.wav"
            or row["text"] != sentences[index]["text"]
        ):
            raise ValueError("Unexpected or duplicate first-two control")
        expected.remove(key)
        selected[key] = row
    if expected:
        raise ValueError("Missing first-two control or held-out reference")
    return selected


def store(filename: str, data: bytes) -> str:
    if Path(filename).name != filename or OUT.resolve() != OUT:
        raise ValueError("Unexpected ablation artifact path")
    with tempfile.NamedTemporaryFile(dir=OUT) as draft:
        draft.write(data)
        draft.flush()
        try:
            os.link(draft.name, OUT / filename)
        except FileExistsError:
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(OUT / filename, flags), "rb") as handle:
                info = os.fstat(handle.fileno())
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_size != len(data)
                    or handle.read(len(data) + 1) != data
                ):
                    raise ValueError("A different ablation artifact exists") from None
    return digest(data)


def tensor_sha(tensor: Any) -> str:
    import torch  # type: ignore[import-not-found]

    return digest(tensor.detach().contiguous().view(torch.uint8).numpy().tobytes())


def render(
    model: Any,
    speaker: str,
    sentences: list[Any],
    source: dict[tuple[str, str, int], Any],
    weights: Any,
) -> tuple[list[Any], dict[str, Any]]:
    import torch

    from scripts.benchmark_qwen_voice import pool_speakers

    head = model.model.talker.codec_head.weight
    decoder = model.model.speech_tokenizer.model.get_parameter(TENSOR)
    base_tensors = (head.detach().clone(), decoder.detach().clone())
    texts, takes = read_enrollment(speaker)
    clips, controls, traces = [], [], []
    with torch.inference_mode():
        prompt, vectors = speech_context(model, texts[:2], takes[:2])
        condition = replace(prompt, ref_spk_embedding=pool_speakers(vectors))
        context = {
            "speakerVectorSha256": tensor_sha(condition.ref_spk_embedding),
            "promptCodesSha256": tensor_sha(condition.ref_code),
            "promptFrames": len(condition.ref_code),
            "speakerReadings": 2,
            "promptReadings": 2,
        }

        for index, item in enumerate(sentences):
            row = source[speaker, "base-two", index]
            original = read_bytes(SOURCE / row["file"], MAX_WAV_BYTES, row["sha256"])
            current = generate_pcm(model, condition, item["text"], item["seed"])
            if original != current:
                raise ValueError("Fixed first-two anchor did not reproduce the sealed baseline")
            controls.append({"index": index, "baseTwoSha256": row["sha256"]})
            for label in ("two", "six"):
                arm = f"base-{label}"
                filename = f"{speaker}-{arm}-{index}.wav"
                clips.append(dict(row, arm=arm, file=filename, sha256=store(filename, original)))
            print(speaker, index, "frozen baseline verified", flush=True)

        for label, count in (("two", 2), ("six", 6)):
            filename = f"{speaker}-{label}.safetensors"
            head_delta = load_update("tokens", speaker, label)
            decoder_delta = load_update("decoder", speaker, label)
            with apply_codec_delta(model, head_delta), apply_decoder_delta(model, decoder_delta):
                edits = {
                    family: {
                        "file": filename,
                        "fileSha256": weights[family][filename]["sha256"],
                        "appliedTensorSha256": tensor_sha(parameter),
                        "changedCoefficients": int(torch.count_nonzero(parameter != original)),
                    }
                    for family, parameter, original in zip(
                        ("tokens", "decoder"), (head, decoder), base_tensors, strict=True
                    )
                }
                for family, edit in edits.items():
                    if (
                        edit["changedCoefficients"]
                        != weights[family][filename]["changedCoefficients"]
                    ):
                        raise ValueError(
                            "Saved update did not reproduce the expected weight change"
                        )
                for index, item in enumerate(sentences):
                    wav = generate_pcm(model, condition, item["text"], item["seed"])
                    arm = f"adapt-{label}"
                    name = f"{speaker}-{arm}-{index}.wav"
                    sha = store(name, wav)
                    clips.append(
                        dict(
                            speaker=speaker,
                            arm=arm,
                            index=index,
                            text=item["text"],
                            file=name,
                            sha256=sha,
                        )
                    )
                    print(speaker, arm, index, "combined render complete", flush=True)
            if (
                tensor_sha(head) != tensor_sha(base_tensors[0])
                or tensor_sha(decoder) != tensor_sha(base_tensors[1])
                or tensor_sha(condition.ref_spk_embedding) != context["speakerVectorSha256"]
                or tensor_sha(condition.ref_code) != context["promptCodesSha256"]
            ):
                raise ValueError(
                    "Ablation failed to preserve the condition or restore base weights"
                )
            traces.append({"arm": f"adapt-{label}", "fitReadings": count, "weights": edits})
    return clips, {
        "speaker": speaker,
        "condition": context,
        "controls": controls,
        "updates": traces,
        "baseWeightsRestored": True,
    }


def main() -> None:
    if len(sys.argv) != 1:
        raise ValueError("Run the fixed post-hoc ablation without arguments")
    from scripts.benchmark_qwen_voice import load_model

    signal.alarm(1800)
    protocol = json.loads(read_bytes(PROTOCOL, 8192, PROTOCOL_SHA))
    manifest = json.loads(read_bytes(SOURCE / "outputs.json", 32000, PRIMARY_SHA))
    inventory = ROOT / "docs/research/voice-weight-adapter-artifacts.json"
    weights = json.loads(read_bytes(inventory, 32768, INVENTORY_SHA))["weights"]
    sentences = protocol["sentences"]
    source = registered_clips(manifest, sentences)
    if OUT.resolve() != OUT:
        raise ValueError("Unexpected fixed-anchor experiment directory")
    OUT.mkdir(mode=0o700, exist_ok=True)
    model = load_model()
    clips, traces = [], []
    for speaker in SPEAKERS:
        rows, trace = render(model, speaker, sentences, source, weights)
        clips.extend(rows)
        traces.append(trace)
    for (_, arm, _), row in source.items():
        if arm == "reference":
            wav = read_bytes(SOURCE / row["file"], MAX_WAV_BYTES, row["sha256"])
            store(row["file"], wav)
            clips.append(row)
    store(
        "trace.json",
        json_bytes(
            dict(
                version=1,
                exploratory=True,
                syntheticOnly=True,
                parentProtocolSha256=PROTOCOL_SHA,
                trainingSha256=TRAINING_SHA,
                primaryManifestSha256=PRIMARY_SHA,
                weightInventorySha256=INVENTORY_SHA,
                baseSixAlias="base-two",
                traces=traces,
            )
        ),
    )
    store("outputs.json", json_bytes(dict(version=1, syntheticOnly=True, clips=clips)))


if __name__ == "__main__":
    main()
