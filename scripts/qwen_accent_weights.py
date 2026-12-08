"""Fit a temporary Qwen codec-head update for the offline synthetic experiment."""

from __future__ import annotations

import math
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

CODEBOOK_SIZE = 2048
HEAD_ROWS = CODEBOOK_SIZE + 1024
SAMPLE_RATE = 24000


def _nonstreaming_prefix(model: Any, text: str, anchor_prompt: Any) -> tuple[Any, Any]:
    """Capture the actual publisher prefill before the first generated frame."""
    import torch  # type: ignore[import-not-found]

    class PrefillReady(Exception):
        pass

    prefix = None
    pad = None

    def capture(_module: Any, _args: tuple[Any, ...], kwargs: dict[str, Any]) -> None:
        nonlocal prefix, pad
        prefix = kwargs["inputs_embeds"]
        pad = kwargs["tts_pad_embed"]
        if (
            prefix.ndim != 3
            or prefix.shape[0] != 1
            or not torch.all(kwargs["attention_mask"] == 1)
            or not torch.equal(kwargs["trailing_text_hidden"], pad)
        ):
            raise ValueError("Unexpected Qwen non-streaming prefill")
        raise PrefillReady

    handle = model.model.talker.register_forward_pre_hook(capture, with_kwargs=True)
    try:
        model.generate_voice_clone(
            text=text,
            language="English",
            voice_clone_prompt=[anchor_prompt],
            non_streaming_mode=True,
            do_sample=False,
            subtalker_dosample=False,
            max_new_tokens=2,
        )
    except PrefillReady:
        return prefix, pad
    finally:
        handle.remove()
    raise RuntimeError("Qwen codec prefill hook did not run")


def teacher_forced_frames(
    model: Any, text: str, pcm_24k: Any, anchor_prompt: Any
) -> tuple[Any, Any]:
    """Pair hidden states with the next acoustic token from one synthetic reading."""
    import numpy as np  # type: ignore[import-not-found]
    import torch

    if (
        not isinstance(text, str)
        or not 1 <= len(text) <= 180
        or not text.isascii()
        or not text.isprintable()
        or not text.strip()
    ):
        raise ValueError("Invalid synthetic transcript")
    if (
        not isinstance(pcm_24k, np.ndarray)
        or pcm_24k.dtype != np.float32
        or pcm_24k.ndim != 1
        or not SAMPLE_RATE // 4 <= len(pcm_24k) <= 8 * SAMPLE_RATE
        or not np.isfinite(pcm_24k).all()
        or np.abs(pcm_24k).max() > 1.00001
    ):
        raise ValueError("Expected bounded mono synthetic PCM at 24 kHz")
    if not anchor_prompt.x_vector_only_mode or anchor_prompt.icl_mode:
        raise ValueError("Expected one fixed speaker-only synthetic condition")

    talker = model.model.talker
    with torch.inference_mode():
        codes = model.model.speech_tokenizer.encode(pcm_24k, sr=SAMPLE_RATE).audio_codes[0]
        if (
            codes.ndim != 2
            or codes.shape[1] != talker.config.num_code_groups
            or not 1 <= len(codes) <= 128
            or codes.dtype != torch.long
            or (codes < 0).any()
            or (codes >= CODEBOOK_SIZE).any()
        ):
            raise ValueError("Invalid synthetic speech codec frames")

        prefix, pad = _nonstreaming_prefix(model, text, anchor_prompt)
        previous = codes[:-1]
        embeddings = [talker.get_input_embeddings()(previous[:, 0])]
        embeddings.extend(
            layer(previous[:, group])
            for group, layer in enumerate(talker.code_predictor.get_input_embeddings(), start=1)
        )
        # Match the publisher's sum across codec groups for each prior frame.
        frames = torch.stack(embeddings, dim=1).sum(1).unsqueeze(0) + pad
        inputs = torch.cat((prefix, frames), dim=1)
        decoded = talker.model(inputs_embeds=inputs, use_cache=False).last_hidden_state
        hidden = decoded[0, -len(codes) :].float().cpu()
    return hidden, codes[:, 0].cpu()


def _acoustic_logits(head_weight: Any, hidden: Any, targets: Any) -> Any:
    import torch

    if (
        head_weight.ndim != 2
        or head_weight.shape[0] != HEAD_ROWS
        or head_weight.device.type != "cpu"
        or head_weight.dtype not in (torch.float32, torch.bfloat16)
        or hidden.ndim != 2
        or hidden.shape[1] != head_weight.shape[1]
        or hidden.dtype != torch.float32
        or hidden.device.type != "cpu"
        or not 1 <= len(hidden) <= 2048
        or targets.shape != (len(hidden),)
        or targets.device.type != "cpu"
        or targets.dtype != torch.long
        or not torch.isfinite(hidden).all()
        or (targets < 0).any()
        or (targets >= CODEBOOK_SIZE).any()
    ):
        raise ValueError("Invalid Qwen codec fitting tensors")
    logits = torch.nn.functional.linear(hidden.to(head_weight.dtype), head_weight.detach())
    logits = logits[:, :CODEBOOK_SIZE].float()
    if not torch.isfinite(logits).all():
        raise ValueError("Non-finite Qwen codec logits")
    return logits


def fit_codec_delta(
    head_weight: Any, hidden: Any, targets: Any, *, rank: int = 16, strength: float = 1.0
) -> Any:
    """Fit a low-rank ridge update towards observed next-token margins."""
    import torch

    if type(rank) is not int or not 1 <= rank <= 64 or not 0 < strength <= 2:
        raise ValueError("Invalid codec update rank or strength")
    logits = _acoustic_logits(head_weight, hidden, targets)

    # Regress target-only logit corrections in the leading hidden-state subspace.
    _, _, axes = torch.linalg.svd(hidden, full_matrices=False)
    basis = axes[:rank]
    design = hidden @ basis.T
    gram = design.T @ design
    ridge = 0.1 * gram.diag().mean()
    if float(ridge) <= 0:
        raise ValueError("Synthetic teacher states contain no fitting signal")
    desired = torch.zeros_like(logits)
    target_logits = logits.gather(1, targets[:, None])
    margin = (1 + logits.amax(1, keepdim=True) - target_logits).clamp(max=8)
    desired.scatter_(1, targets[:, None], margin)
    rows = torch.linalg.solve(gram + ridge * torch.eye(len(basis)), design.T @ desired).T
    delta = torch.zeros_like(head_weight, dtype=torch.float32)
    delta[:CODEBOOK_SIZE] = strength * (rows @ basis)
    if not torch.isfinite(delta).all():
        raise ValueError("Non-finite fitted codec update")
    return delta


def codec_metrics(head_weight: Any, hidden: Any, targets: Any) -> dict[str, int | float]:
    """Measure teacher-forced prediction over the acoustic codebook."""
    import torch

    logits = _acoustic_logits(head_weight, hidden, targets)
    return {
        "frames": len(targets),
        "cross_entropy": float(torch.nn.functional.cross_entropy(logits, targets)),
        "top1_accuracy": float((logits.argmax(1) == targets).float().mean()),
    }


@contextmanager
def apply_codec_delta(model: Any, delta: Any) -> Iterator[Any]:
    """Replace actual codec weight values for one exclusive local inference scope."""
    import torch

    weight = model.model.talker.codec_head.weight
    if (
        delta.shape != weight.shape
        or delta.ndim != 2
        or delta.shape[0] != HEAD_ROWS
        or delta.device.type != "cpu"
        or weight.device.type != "cpu"
        or delta.dtype != torch.float32
        or not torch.isfinite(delta).all()
        or torch.count_nonzero(delta[CODEBOOK_SIZE:])
        or not math.isfinite(float(delta.norm()))
    ):
        raise ValueError("Invalid Qwen codec update")

    with torch.no_grad():
        original = weight.detach().clone()
        updated = original.clone()
        updated[:CODEBOOK_SIZE] = (original[:CODEBOOK_SIZE].float() + delta[:CODEBOOK_SIZE]).to(
            weight.dtype
        )
        if not torch.isfinite(updated).all() or torch.equal(updated, original):
            raise ValueError("Codec update has no finite effect at the model dtype")
    try:
        with torch.no_grad():
            weight.copy_(updated)
        yield weight
    finally:
        with torch.no_grad():
            weight.copy_(original)
