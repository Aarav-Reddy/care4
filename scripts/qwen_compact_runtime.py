"""Construct the official Qwen3 TTS Base and 12 Hz codec from local compact weights."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT / ".care4/voice-models/qwen-tts-06b"


def assign_weights(
    module: Any, weights: Iterable[tuple[str, Any]], *, float_dtype: Any = None
) -> None:
    """Assign each decoded CPU tensor immediately and preserve shared parameters and buffers."""
    import torch  # type: ignore[import-not-found]

    if float_dtype is None:
        float_dtype = torch.float32
    if float_dtype not in {torch.bfloat16, torch.float32}:
        raise ValueError("Unsupported compact inference dtype")
    state = module.state_dict(keep_vars=True)
    expected = set(state)
    aliases: dict[int, list[str]] = {}
    for name, value in state.items():
        aliases.setdefault(id(value), []).append(name)
    names = {name: group for group in aliases.values() for name in group}
    del state

    seen: set[str] = set()
    installed: set[str] = set()
    for original, tensor in weights:
        name = original
        if name not in expected and hasattr(module, "_fix_state_dict_key_on_load"):
            name, _ = module._fix_state_dict_key_on_load(original)
        if name not in expected or name in seen:
            raise ValueError(f"Unexpected or duplicate compact tensor: {original}")
        seen.add(name)
        path, _, field = name.rpartition(".")
        owner = module.get_submodule(path)
        old = getattr(owner, field)
        if tensor.device.type != "cpu" or tensor.shape != old.shape:
            raise ValueError(f"Invalid compact tensor device or shape: {name}")
        if old.is_floating_point() != tensor.is_floating_point():
            raise ValueError(f"Invalid compact tensor type: {name}")
        if not old.is_floating_point() and old.dtype != tensor.dtype:
            raise ValueError(f"Invalid compact integer tensor type: {name}")
        # One target tensor is live per source tensor. Never accumulate a second CPU state dict.
        value = tensor.to(dtype=float_dtype) if tensor.is_floating_point() else tensor
        if name in installed:
            if not torch.equal(old, value):
                raise ValueError(f"Conflicting compact values for a shared tensor: {name}")
            continue
        if field in owner._parameters:
            value = torch.nn.Parameter(value, requires_grad=False)
        for alias in names[name]:
            alias_path, _, leaf = alias.rpartition(".")
            target = module.get_submodule(alias_path)
            setattr(target, leaf, value)
            installed.add(alias)

    missing = expected - installed
    if missing:
        raise ValueError(f"Missing compact model tensor: {min(missing)}")
    if any(value.is_meta for value in (*module.parameters(), *module.buffers())):
        raise ValueError("An initialized inference tensor still has no storage")


def load_compact_model(model_dir: Path) -> Any:
    """Return the publisher's inference facade. The caller verifies all pinned text and archives."""
    if model_dir != MODEL_DIR or model_dir.resolve() != model_dir:
        raise ValueError("Unexpected local Qwen model directory")

    import torch
    from accelerate import init_empty_weights  # type: ignore[import-not-found]
    from qwen_tts import Qwen3TTSModel, Qwen3TTSTokenizer  # type: ignore[import-not-found]
    from qwen_tts.core import (  # type: ignore[import-not-found]
        Qwen3TTSTokenizerV2Config,
        Qwen3TTSTokenizerV2Model,
    )
    from qwen_tts.core.models import (  # type: ignore[import-not-found]
        Qwen3TTSConfig,
        Qwen3TTSForConditionalGeneration,
        Qwen3TTSProcessor,
    )
    from transformers import (  # type: ignore[import-not-found]
        AutoFeatureExtractor,
        GenerationConfig,
    )
    from transformers.modeling_utils import no_init_weights  # type: ignore[import-not-found]

    from scripts.qwen_compact_weights import iter_weights

    codec_dir = model_dir / "speech_tokenizer"
    main_config = Qwen3TTSConfig.from_json_file(str(model_dir / "config.json"))
    codec_config = Qwen3TTSTokenizerV2Config.from_json_file(str(codec_dir / "config.json"))
    if (
        main_config.tts_model_type != "base"
        or codec_config.model_type != "qwen3_tts_tokenizer_12hz"
    ):
        raise ValueError("Expected Qwen3 TTS Base with the 12 Hz speech codec")
    main_config._attn_implementation = "eager"
    codec_config._attn_implementation = "eager"

    # Meta parameters skip random initial weights. Real buffers preserve rotary frequencies,
    # including the publisher's original_inv_freq aliases that never appear in a checkpoint.
    with no_init_weights(), init_empty_weights(include_buffers=False):
        main = Qwen3TTSForConditionalGeneration(main_config)
        codec = Qwen3TTSTokenizerV2Model(codec_config)
    # The publisher casts mel features to main.dtype for speaker encoding. Keep both the
    # talker and its speaker encoder in BF16. The separate codec processes waveforms in FP32.
    assign_weights(main, iter_weights(model_dir, "model.safetensors"), float_dtype=torch.bfloat16)
    assign_weights(codec, iter_weights(model_dir, "speech_tokenizer/model.safetensors"))

    tokenizer = Qwen3TTSTokenizer()
    tokenizer.feature_extractor = AutoFeatureExtractor.from_pretrained(
        str(codec_dir), config=codec_config, local_files_only=True, trust_remote_code=False
    )
    tokenizer.model = codec.eval()
    tokenizer.config = codec.config
    tokenizer.device = codec.device
    main.load_speech_tokenizer(tokenizer)
    defaults = json.loads((model_dir / "generation_config.json").read_text(encoding="utf-8"))
    if not isinstance(defaults, dict):
        raise ValueError("Invalid Qwen generation settings")
    main.load_generate_config(defaults)
    if main.can_generate():
        main.generation_config = GenerationConfig.from_pretrained(
            str(model_dir), local_files_only=True
        )
    processor = Qwen3TTSProcessor.from_pretrained(
        str(model_dir), fix_mistral_regex=True, local_files_only=True, trust_remote_code=False
    )
    return Qwen3TTSModel(model=main.eval(), processor=processor, generate_defaults=defaults)
