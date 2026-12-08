"""Test a final-convolution weight update on fixed synthetic Qwen speech codes."""

from __future__ import annotations

import contextlib
import json
import os
import signal
import sys
import tempfile
from collections.abc import Iterator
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
    REFERENCES_SHA,
    ROOT,
    SPEAKERS,
    TRAINING_SHA,
    digest,
    json_bytes,
    read_bytes,
    read_enrollment,
    wav_bytes,
)

OUT = SOURCE.with_name("decoder-adapter-v1")
DECODER_PROTOCOL = ROOT / "docs/research/voice-decoder-adapter-protocol.json"
DECODER_SHA = "171c461281ab5c0854daa176ac839123d57088156e7c3c1393a1fa6416c43883"
TENSOR = "decoder.decoder.6.conv.weight"
WEIGHT_SHAPE = (1, 96, 7)
NFFT = 1024
HOP = 512
GAIN_LIMIT = 0.12


def spectral_rows(source: Any, reconstruction: Any, channels: Any) -> tuple[Any, Any]:
    """Calculate training targets and their local derivative with respect to channel gain."""
    import numpy as np  # type: ignore[import-not-found]
    from scipy.fft import rfft  # type: ignore[import-untyped]

    length = min(len(source), len(reconstruction))
    if length < NFFT or channels.ndim != 2 or channels.shape[1] != len(reconstruction):
        raise ValueError("Invalid enrollment spectrum input")
    window = np.hanning(NFFT).astype(np.float32)
    frequencies = np.fft.rfftfreq(NFFT, 1 / RATE)
    edges = np.geomspace(125, 9000, 19)
    bands = (frequencies[:, None] >= edges[:-1]) & (frequencies[:, None] < edges[1:])

    def spectrum(signal: Any) -> Any:
        frames = np.lib.stride_tricks.sliding_window_view(signal[..., :length], NFFT, axis=-1)
        return rfft(frames[..., ::HOP, :] * window, axis=-1)

    baseline = spectrum(reconstruction)
    base_power = np.square(np.abs(baseline)).sum(axis=0) @ bands
    target_power = np.square(np.abs(spectrum(source))).sum(axis=0) @ bands
    floor = max(float(max(base_power.max(), target_power.max())) * 1e-6, 1e-12)
    difference = 5 * np.log10((target_power + floor) / (base_power + floor))
    correction = np.convolve(np.pad(difference, 1, mode="edge"), [1 / 3] * 3, mode="valid")
    correction = np.clip(correction, -2, 2)
    derivatives = []
    for block in range(0, len(channels), 12):
        components = spectrum(channels[block : block + 12])
        cross_power = np.einsum("ktf,tf->kf", components, baseline.conj()).real
        derivatives.append((cross_power @ bands) * (20 / np.log(10)) / (base_power + floor))
    features = np.concatenate(derivatives, axis=0).T.astype(np.float64)
    if not np.isfinite(features).all() or not np.isfinite(correction).all():
        raise ValueError("Non-finite enrollment spectra")
    return features, correction


def fit_channel_gains(rows: list[tuple[Any, Any]]) -> tuple[Any, dict[str, float]]:
    """Fit deterministic ridge gains and report enrollment-only residuals."""
    import numpy as np

    if len(rows) not in (2, 6):
        raise ValueError("Expected two or six synthetic reconstructions")
    design = np.vstack([x for x, _ in rows])
    target = np.concatenate([y for _, y in rows])
    if not np.isfinite(design).all() or not np.isfinite(target).all():
        raise ValueError("Invalid decoder fitting rows")
    matrix = design.T @ design / len(target) + 0.05 * np.eye(design.shape[1])
    gains = np.linalg.solve(matrix, design.T @ target / len(target))
    gains = np.clip(gains, -GAIN_LIMIT, GAIN_LIMIT).astype(np.float32)
    return gains, {
        "targetRmsDb": float(np.sqrt(np.mean(target**2))),
        "linearFitResidualRmsDb": float(np.sqrt(np.mean((design @ gains - target) ** 2))),
    }


@contextlib.contextmanager
def apply_channel_gains(layer: Any, gains: Any) -> Iterator[Any]:
    """Multiply actual pretrained output weights and restore their original bytes."""
    import numpy as np
    import torch  # type: ignore[import-not-found]

    weight = layer.weight
    if (
        weight.ndim != 3
        or weight.shape[0] != 1
        or weight.dtype != torch.float32
        or weight.device.type != "cpu"
        or gains.shape != (weight.shape[1],)
        or gains.dtype != np.float32
        or not np.isfinite(gains).all()
        or np.abs(gains).max() > GAIN_LIMIT
    ):
        raise ValueError("Invalid bounded decoder gains")
    original = weight.detach().clone()
    changed = original * (1 + torch.from_numpy(gains)[None, :, None])
    if not torch.isfinite(changed).all() or torch.equal(changed, original):
        raise ValueError("Decoder gains have no finite effect")
    try:
        with torch.inference_mode():
            weight.copy_(changed)
        yield weight
    finally:
        with torch.inference_mode():
            weight.copy_(original)


def enrollment_rows(tokenizer: Any, layer: Any, pcm: Any) -> tuple[Any, Any]:
    import torch

    captured = []

    def capture(_module: Any, args: tuple[Any, ...], output: Any) -> None:
        contributions = torch.nn.functional.conv1d(
            args[0], layer.weight.transpose(0, 1).contiguous(), groups=layer.in_channels
        )
        if not torch.allclose(contributions.sum(1) + layer.bias, output[:, 0], atol=5e-5):
            raise ValueError("Decoder portions do not reconstruct the pretrained output")
        captured.append(contributions[0].numpy())

    codes = tokenizer.encode(pcm, sr=RATE).audio_codes[0]
    hook = layer.register_forward_hook(capture)
    try:
        waves, rate = tokenizer.decode([{"audio_codes": codes}])
    finally:
        hook.remove()
    if rate != RATE or len(waves) != 1 or len(captured) != 1:
        raise ValueError("Unexpected enrollment reconstruction")
    return spectral_rows(pcm, waves[0], captured[0])


def hash_tensor(tensor: Any) -> str:
    return digest(tensor.detach().contiguous().numpy().tobytes())


def baseline_codes(model: Any, condition: Any, item: Any) -> tuple[Any, Any]:
    import torch

    captured = []

    def capture(_module: Any, args: tuple[Any, ...]) -> None:
        captured.append(args[0].clone())

    decoder = model.model.speech_tokenizer.model.decoder
    hook = decoder.register_forward_pre_hook(capture)
    try:
        torch.manual_seed(item["seed"])
        waves, rate = model.generate_voice_clone(
            text=item["text"],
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
    finally:
        hook.remove()
    if rate != RATE or len(waves) != 1 or len(captured) != 1:
        raise ValueError("Expected one complete baseline code sequence")
    codes = captured[0][0].T.contiguous()
    prefix = condition.ref_code
    if prefix is None or not torch.equal(codes[: len(prefix)], prefix):
        raise ValueError("Generated decoder input lost original prompt codes")
    return waves[0], codes


def store(name: str, payload: bytes) -> str:
    if Path(name).name != name or OUT.resolve() != OUT:
        raise ValueError("Invalid decoder artifact destination")
    with tempfile.NamedTemporaryFile(dir=OUT) as draft:
        draft.write(payload)
        draft.flush()
        try:
            os.link(draft.name, OUT / name)
        except FileExistsError:
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(OUT / name, flags), "rb") as old:
                if old.read(len(payload) + 1) != payload:
                    raise ValueError("A different decoder artifact already exists") from None
    return digest(payload)


def render(model: Any, speaker: str, protocol: Any) -> tuple[list[Any], list[Any]]:
    import numpy as np
    import torch
    from safetensors.torch import save  # type: ignore[import-not-found]

    from scripts.benchmark_qwen_voice import pool_speakers

    tokenizer = model.model.speech_tokenizer
    layer = tokenizer.model.decoder.decoder[-1].conv
    weight = tokenizer.model.get_parameter(TENSOR)
    if weight is not layer.weight or weight.shape != WEIGHT_SHAPE:
        raise ValueError("Unexpected pretrained decoder output layer")
    original = layer.weight.detach().clone()
    base_hash = hash_tensor(original)
    bias_hash = hash_tensor(layer.bias)
    texts, takes = read_enrollment(speaker)
    if any(item["text"] in texts for item in protocol["sentences"]):
        raise ValueError("Decoder test text overlaps enrollment")
    clips, updates = [], []
    with torch.inference_mode():
        training = [enrollment_rows(tokenizer, layer, pcm) for pcm in takes]
        prompt = model.create_voice_clone_prompt(
            ref_audio=(np.concatenate([takes[0], np.zeros(3840, np.float32), takes[1]]), RATE),
            ref_text=" ".join(texts[:2]),
        )[0]
        vectors = [model.model.extract_speaker_embedding(audio=pcm, sr=RATE) for pcm in takes]
        for count, label in ((2, "two"), (6, "six")):
            gains, fit = fit_channel_gains(training[:count])
            condition = replace(prompt, ref_spk_embedding=pool_speakers(vectors[:count]))
            proof: dict[str, Any] = {
                "speaker": speaker,
                "readings": count,
                "baseWeightSha256": base_hash,
                "biasSha256": bias_hash,
                "maxChannelGain": float(np.abs(gains).max()),
                "fit": fit,
                "cases": [],
            }
            for index, item in enumerate(protocol["sentences"]):
                base, codes = baseline_codes(model, condition, item)
                code_hash = hash_tensor(codes)
                with apply_channel_gains(layer, gains) as changed:
                    if index == 0:
                        delta = changed - original
                        name = f"{speaker}-{label}.safetensors"
                        proof.update(
                            adaptedWeightSha256=hash_tensor(changed),
                            changedWeights=int(torch.count_nonzero(delta)),
                            file=name,
                            sha256=store(name, save({TENSOR + ".delta": delta.contiguous()})),
                        )
                    waves, rate = tokenizer.decode([{"audio_codes": codes}])
                full = waves[0]
                cut = int(len(condition.ref_code) / len(codes) * len(full))
                adapted = full[cut:]
                if (
                    rate != RATE
                    or len(waves) != 1
                    or len(adapted) != len(base)
                    or hash_tensor(codes) != code_hash
                    or hash_tensor(layer.weight) != base_hash
                    or hash_tensor(layer.bias) != bias_hash
                ):
                    raise ValueError("Decoder experiment changed timing, tokens or base parameters")
                base_wav = wav_bytes(base, RATE)
                adapted_wav = wav_bytes(adapted, RATE)
                if base_wav == adapted_wav:
                    raise ValueError("Decoder update did not change the rendered waveform")
                primary = SOURCE / f"{speaker}-base-{label}-{index}.wav"
                read_bytes(primary, 44 + 2 * RATE * 12, digest(base_wav))
                proof["cases"].append(
                    dict(
                        index=index,
                        codesSha256=code_hash,
                        codeFrames=len(codes),
                        promptFrames=len(condition.ref_code),
                        samples=len(base),
                        baseMatchesPrimary=True,
                        weightsRestored=True,
                    )
                )
                for side, data in (("base", base_wav), ("adapt", adapted_wav)):
                    arm = f"{side}-{label}"
                    filename = f"{speaker}-{arm}-{index}.wav"
                    clips.append(
                        dict(
                            speaker=speaker,
                            arm=arm,
                            index=index,
                            text=item["text"],
                            file=filename,
                            sha256=store(filename, data),
                        )
                    )
                print(speaker, label, index, "matched decoder pair complete", flush=True)
            updates.append(proof)
    return clips, updates


def main() -> None:
    if len(sys.argv) != 1:
        raise ValueError("Run the fixed synthetic decoder experiment without arguments")
    from scripts.benchmark_qwen_voice import load_model

    signal.alarm(1800)
    protocol = json.loads(read_bytes(PROTOCOL, 8192, PROTOCOL_SHA))
    read_bytes(DECODER_PROTOCOL, 8192, DECODER_SHA)
    if OUT.resolve() != OUT:
        raise ValueError("Unexpected decoder experiment directory")
    OUT.mkdir(mode=0o700, exist_ok=True)
    model = load_model()
    clips, updates = [], []
    for speaker in SPEAKERS:
        rows, checks = render(model, speaker, protocol)
        clips.extend(rows)
        updates.extend(checks)
    # The fitting and rendering phases end before any held-out reference is opened.
    references = json.loads(read_bytes(SOURCE / "references.json", 10000, REFERENCES_SHA))["clips"]
    for row in references:
        data = read_bytes(SOURCE / row["file"], 44 + 2 * RATE * 12, row["sha256"])
        store(row["file"], data)
    store("outputs.json", json_bytes(dict(version=1, syntheticOnly=True, clips=references + clips)))
    store(
        "fit.json",
        json_bytes(
            dict(
                version=1,
                syntheticOnly=True,
                protocolSha256=DECODER_SHA,
                trainingSha256=TRAINING_SHA,
                tensor=TENSOR,
                shape=WEIGHT_SHAPE,
                dtype="float32",
                updates=updates,
            )
        ),
    )


if __name__ == "__main__":
    main()
