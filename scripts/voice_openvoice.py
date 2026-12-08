"""Single private session. Input and output use length-bounded binary pipes."""

from __future__ import annotations

import io
import json
import linecache
import math
import os
import struct
import sys
import threading
import time
import types
from pathlib import Path
from typing import Any, cast

import numpy as np  # type: ignore[import-not-found]
import numpy.typing as npt  # type: ignore[import-not-found]
import torch  # type: ignore[import-not-found]
from scipy.signal import resample_poly  # type: ignore[import-untyped]

# The isolated interpreter does not include the repository root on its import path.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.prepare_openvoice import verified_asset  # noqa: E402

RATE = 22050
OUTPUT_RATE = 24000
HEADER = struct.Struct("<III")


def load_model() -> Any:
    # Import only verified publisher bytes. Never import code from the model cache by path.
    package = types.ModuleType("openvoice")
    package.__path__ = []
    sys.modules["openvoice"] = package
    for name in ("commons", "transforms", "attentions", "modules", "models"):
        source = verified_asset(f"openvoice/{name}.py")
        module = types.ModuleType("openvoice." + name)
        sys.modules[module.__name__] = module
        setattr(package, name, module)
        filename = f"<openvoice/{name}.py>"
        # TorchScript inspects a decorated helper. Supply the very same verified source.
        linecache.cache[filename] = (len(source), None, source.decode().splitlines(True), filename)
        exec(compile(source, filename, "exec"), module.__dict__)  # noqa: S102 -- pinned vendor module
    config = json.loads(verified_asset("config.json"))
    model = package.models.SynthesizerTrn(0, 513, n_speakers=0, **config["model"])
    weights = torch.load(
        io.BytesIO(verified_asset("checkpoint.pth")), map_location="cpu", weights_only=True
    )
    model.load_state_dict(weights["model"], strict=True)
    return model.eval()


def resample(pcm: npt.NDArray[np.float32], rate: int, wanted: int) -> npt.NDArray[np.float32]:
    if rate == wanted:
        return pcm
    divisor = math.gcd(rate, wanted)
    return resample_poly(pcm, wanted // divisor, rate // divisor).astype(np.float32, copy=False)


def spectrogram(pcm: npt.NDArray[np.float32], rate: int) -> torch.Tensor:
    wave = torch.from_numpy(resample(pcm, rate, RATE)).reshape(1, 1, -1)
    padded = torch.nn.functional.pad(wave, (384, 384), mode="reflect").squeeze(1)
    spectrum = torch.stft(
        padded,
        1024,
        hop_length=256,
        window=torch.hann_window(1024),
        center=False,
        return_complex=True,
    )
    return (spectrum.abs().square() + 1e-6).sqrt()


class SpeakerFlow:
    """Compile each fixed target-speaker projection into the reverse flow's convolution biases."""

    def __init__(self, model: Any, target: torch.Tensor) -> None:
        self.model = model
        self.biases = []
        for coupling in model.flow.flows:
            if not hasattr(coupling, "enc"):
                continue
            network = coupling.enc
            projected = network.cond_layer(target).flatten()
            offsets = projected.split(2 * network.hidden_channels)
            for layer, offset in zip(network.in_layers, offsets, strict=True):
                original = layer.bias.detach().clone()
                self.biases.append((layer.bias, original, original + offset))

    def reverse(self, latent: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
        try:
            for bias, _, adapted in self.biases:
                bias.copy_(adapted)
            return self.model.flow(latent, mask, g=None, reverse=True)
        finally:
            for bias, original, _ in self.biases:
                bias.copy_(original)

    def convert(self, pcm: npt.NDArray[np.float32], rate: int) -> npt.NDArray[np.float32]:
        return self.decode(*encode_content(self.model, pcm, rate))

    def decode(
        self, canonical: torch.Tensor, mask: torch.Tensor, neutral: torch.Tensor
    ) -> npt.NDArray[np.float32]:
        transferred = self.reverse(canonical, mask)
        output = self.model.dec(transferred * mask, g=neutral)[0, 0]
        samples = resample(output.numpy(), RATE, OUTPUT_RATE)
        if not np.isfinite(samples).all():
            raise ValueError("Invalid output")
        samples /= max(1.0, float(np.abs(samples).max()))
        return samples


def encode_content(
    model: Any, pcm: npt.NDArray[np.float32], rate: int
) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
    spec = spectrogram(pcm, rate)
    source = model.ref_enc(spec.transpose(1, 2)).unsqueeze(-1)
    length = torch.tensor([spec.shape[-1]])
    neutral = torch.zeros_like(source)
    # The posterior mean removes sampling variability across calibration conditions.
    latent, _, _, mask = model.enc_q(spec, length, g=neutral, tau=0.0)
    canonical = model.flow(latent, mask, g=source)
    return canonical, mask, neutral


def pool_speaker_references(embeddings: list[torch.Tensor], method: str) -> torch.Tensor:
    """Limit the influence of isolated reference readings in the learned condition space."""
    if not 2 <= len(embeddings) <= 6 or method not in {"mean", "consensus"}:
        raise ValueError("Invalid reference set")
    stack = torch.stack(embeddings)
    if not torch.isfinite(stack).all():
        raise ValueError("Invalid reference representation")
    if method == "mean" or len(embeddings) < 4:
        return stack.mean(0)
    vectors = stack.flatten(1)
    # Distance to the closest half of the other readings. One unusual pronunciation
    # or microphone can change a single reading without changing the speaker.
    distances = torch.cdist(vectors, vectors)
    neighbors = (len(embeddings) - 1) // 2 + 1
    isolation = distances.sort(dim=1).values[:, 1 : neighbors + 1].mean(1)
    median = torch.quantile(isolation, 0.5)
    deviation = torch.quantile((isolation - median).abs(), 0.5)
    cutoff = (median + torch.maximum(3 * 1.4826 * deviation, 0.5 * median)).clamp_min(1e-6)
    weights = (cutoff / isolation.clamp_min(1e-6)).clamp_max(1).pow(3)
    # Preserving the unmodified mean on ordinary readings makes the two modes exactly comparable.
    if torch.all(weights == 1):
        return stack.mean(0)
    return torch.tensordot(weights / weights.sum(), stack, dims=([0], [0]))


SpeechContent = tuple[torch.Tensor, torch.Tensor, torch.Tensor]


def encode_conversion(flow: SpeakerFlow, content: SpeechContent, capture_rate: int) -> torch.Tensor:
    """Score through the encoder at the actual enrollment microphone's bandwidth."""
    wave = flow.decode(*content)
    captured = resample(wave, OUTPUT_RATE, capture_rate)
    try:
        spec = spectrogram(captured, capture_rate)
        return flow.model.ref_enc(spec.transpose(1, 2)).unsqueeze(-1)
    finally:
        captured.fill(0)
        wave.fill(0)


def fit_inverse_condition(
    model: Any,
    target: torch.Tensor,
    goals: list[torch.Tensor],
    capture_rates: list[int],
    prompts: list[SpeechContent],
    baseline: list[torch.Tensor],
) -> tuple[SpeakerFlow, bool]:
    """Use a measured directional derivative and separate validation prompts to fit one speaker."""
    default = SpeakerFlow(model, target)
    if not 4 <= len(goals) <= 6:
        return default, False
    training = range(0, len(goals), 2)
    validation = range(1, len(goals), 2)
    residuals = torch.stack([goals[i] - baseline[i] for i in training])
    norms = residuals.flatten(1).norm(dim=1).clamp_min(1e-8)
    weights = (torch.quantile(norms, 0.5) / norms).clamp_max(1)
    direction = torch.tensordot(weights / weights.sum(), residuals, dims=([0], [0]))
    spread = torch.stack([(goals[i] - target).norm() for i in training])
    radius = min(float(1.2 * torch.quantile(spread, 0.5)), 0.3 * float(target.norm()))
    direction *= min(1.0, radius / max(float(direction.norm()), 1e-8))
    if float(direction.norm()) < 1e-6:
        return default, False
    probe = SpeakerFlow(model, target + direction)
    covariance, energy = 0.0, 0.0
    for i in training:
        movement = encode_conversion(probe, prompts[i], capture_rates[i]) - baseline[i]
        covariance += float(((goals[i] - baseline[i]) * movement).sum())
        energy += float(movement.square().sum())
    step = 0.9 * min(1.5, max(0.0, covariance / max(energy, 1e-8)))
    step = min(step, radius / max(float(direction.norm()), 1e-8))
    if step <= 0.05:
        return default, False
    candidate = SpeakerFlow(model, target + step * direction)
    before, after, wins = 0.0, 0.0, 0
    for i in validation:
        expected = goals[i]
        base_loss = float((expected - baseline[i]).square().sum())
        actual = encode_conversion(candidate, prompts[i], capture_rates[i])
        loss = float((expected - actual).square().sum())
        if loss > 1.2 * base_loss:
            return default, False
        before += base_loss
        after += loss
        wins += int(loss < base_loss)
    if before <= 1e-8 or after >= 0.99 * before or 2 * wins < len(validation):
        return default, False
    return candidate, True


def serve(required: int, pooling: str, inverse: bool, comparison: bool = False) -> None:
    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    model = load_model()
    embeddings = []
    rates = []
    prompts: list[SpeechContent] = []
    baseline: list[torch.Tensor] = []
    target = None
    adapter = None
    standard = None
    calibrated = False
    while header := sys.stdin.buffer.read(HEADER.size):
        if len(header) != HEADER.size:
            raise ValueError("Invalid framing")
        op, rate, count = HEADER.unpack(header)
        if op not in (1, 2, 3, 4) or rate < 8000 or rate > 48000:
            raise ValueError("Invalid request")
        if count < rate // 8 or count > rate * {1: 6, 2: 30, 3: 15, 4: 30}[op]:
            raise ValueError("Invalid length")
        buf = bytearray(count * 4)
        if cast(io.BufferedReader, sys.stdin.buffer).readinto(buf) != len(buf):
            raise ValueError("Incomplete input")
        pcm = np.frombuffer(buf, dtype="<f4")
        try:
            if not np.isfinite(pcm).all() or np.abs(pcm).max() > 1.00001:
                raise ValueError("Invalid samples")
            if op == 1 and adapter is None:
                spec = spectrogram(pcm, rate)
                embeddings.append(model.ref_enc(spec.transpose(1, 2)).unsqueeze(-1))
                rates.append(rate)
                del spec
                if comparison and len(embeddings) == 2:
                    first_two = pool_speaker_references(embeddings, pooling)
                    standard = SpeakerFlow(model, first_two)
                    first_two.zero_()
                if len(embeddings) == required:
                    target = pool_speaker_references(embeddings, pooling)
                    adapter = SpeakerFlow(model, target)
                sys.stdout.buffer.write(struct.pack("<I", 0))
            elif (
                op == 3
                and inverse
                and adapter is not None
                and target is not None
                and len(prompts) < required
            ):
                content = encode_content(model, pcm, rate)
                baseline.append(encode_conversion(adapter, content, rates[len(prompts)]))
                prompts.append(content)
                if len(prompts) == required:
                    adapter, calibrated = fit_inverse_condition(
                        model, target, embeddings, rates, prompts, baseline
                    )
                    for content in prompts:
                        for tensor in content:
                            tensor.zero_()
                    prompts.clear()
                    for value in baseline:
                        value.zero_()
                    baseline.clear()
                    for embedding in embeddings:
                        embedding.zero_()
                    embeddings.clear()
                    target.zero_()
                    target = None
                # Report only whether the local enrollment validation selected the correction.
                if target is None:
                    sys.stdout.buffer.write(struct.pack("<If", 4, float(calibrated)))
                else:
                    sys.stdout.buffer.write(struct.pack("<I", 0))
            elif op in (2, 4) and adapter is not None and (not inverse or target is None):
                selected = standard if op == 4 else adapter
                if selected is None:
                    raise ValueError("A comparison was not requested")
                result = selected.convert(pcm, rate)
                sys.stdout.buffer.write(struct.pack("<I", result.nbytes))
                sys.stdout.buffer.write(result.astype("<f4", copy=False).data)
                result.fill(0)
            else:
                raise ValueError("Invalid operation")
            if not inverse and target is not None:
                for embedding in embeddings:
                    embedding.zero_()
                embeddings.clear()
                target.zero_()
                target = None
            sys.stdout.buffer.flush()
        finally:
            pcm.fill(0)


def stop_with_parent(parent: int) -> None:
    while os.getppid() == parent:
        time.sleep(0.2)
    os._exit(0)


if __name__ == "__main__":
    # The Node worker supplies its PID. Also catch its death during Python startup.
    if (
        len(sys.argv) not in {4, 5}
        or os.getppid() != int(sys.argv[1])
        or sys.argv[2] not in {"2", "3", "4", "5", "6"}
        or sys.argv[3] not in {"mean", "consensus"}
        or (
            len(sys.argv) == 5
            and sys.argv[4] not in {"fixed", "inverse", "fixed-pair", "inverse-pair"}
        )
    ):
        sys.exit(1)
    threading.Thread(target=stop_with_parent, args=(int(sys.argv[1]),), daemon=True).start()
    try:
        with torch.inference_mode():
            mode = sys.argv[4] if len(sys.argv) == 5 else "fixed"
            serve(int(sys.argv[2]), sys.argv[3], mode.startswith("inverse"), mode.endswith("-pair"))
    except Exception:
        sys.exit(1)
