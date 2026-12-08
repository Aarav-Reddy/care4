"""Offline controls for training and restoring a Qwen codec-head update."""

from __future__ import annotations

import unittest
from importlib.util import find_spec
from types import SimpleNamespace
from typing import Any

from scripts.qwen_accent_weights import (
    CODEBOOK_SIZE,
    HEAD_ROWS,
    apply_codec_delta,
    codec_metrics,
    fit_codec_delta,
    teacher_forced_frames,
)


@unittest.skipUnless(find_spec("torch"), "Requires the installed voice runtime")
class QwenAccentWeightTests(unittest.TestCase):
    def test_fits_low_rank_update_and_restores_actual_bfloat16_parameter(self) -> None:
        import torch  # type: ignore[import-not-found]

        head = torch.nn.Linear(4, HEAD_ROWS, bias=False, dtype=torch.bfloat16)
        talker = SimpleNamespace(codec_head=head)
        model = SimpleNamespace(model=SimpleNamespace(talker=talker))
        with torch.no_grad():
            head.weight.zero_()
            head.weight[CODEBOOK_SIZE, 0] = -0.0
        original = head.weight.detach().clone()
        hidden = torch.eye(4).repeat(3, 1)
        target = torch.tensor([12, 12, 28, 28]).repeat(3)
        delta = fit_codec_delta(head.weight, hidden, target, rank=2)
        self.assertEqual(torch.count_nonzero(delta[CODEBOOK_SIZE:]).item(), 0)
        self.assertLessEqual(torch.linalg.matrix_rank(delta).item(), 2)
        initial_metrics = codec_metrics(head.weight, hidden, target)

        with apply_codec_delta(model, delta) as updated:
            self.assertIs(updated, head.weight)
            self.assertTrue(torch.equal(updated, (original.float() + delta).to(original.dtype)))
            self.assertTrue(torch.equal(updated[CODEBOOK_SIZE:], original[CODEBOOK_SIZE:]))
            self.assertTrue(torch.signbit(updated[CODEBOOK_SIZE, 0]))
            self.assertLess(
                codec_metrics(updated, hidden, target)["cross_entropy"],
                initial_metrics["cross_entropy"],
            )
            before = hidden.to(head.weight.dtype) @ original.T
            self.assertFalse(torch.equal(head(hidden.to(head.weight.dtype)), before))
        self.assertTrue(torch.equal(head.weight, original))

        with self.assertRaisesRegex(RuntimeError, "Synthetic failure"):
            with apply_codec_delta(model, delta):
                raise RuntimeError("Synthetic failure")
        self.assertTrue(torch.equal(head.weight, original))

    def test_rejects_invalid_training_tensors_and_updates(self) -> None:
        import torch

        head = torch.nn.Linear(3, HEAD_ROWS, bias=False)
        model = SimpleNamespace(model=SimpleNamespace(talker=SimpleNamespace(codec_head=head)))
        with self.assertRaisesRegex(ValueError, "Invalid Qwen codec fitting tensors"):
            fit_codec_delta(head.weight, torch.ones(1, 3), torch.tensor([CODEBOOK_SIZE]))
        with self.assertRaisesRegex(ValueError, "no fitting signal"):
            fit_codec_delta(head.weight, torch.zeros(1, 3), torch.tensor([1]))
        with self.assertRaisesRegex(ValueError, "rank or strength"):
            fit_codec_delta(head.weight, torch.ones(1, 3), torch.tensor([1]), strength=3)
        original = head.weight.detach().clone()
        delta = torch.zeros_like(original)
        with (
            self.assertRaisesRegex(ValueError, "no finite effect"),
            apply_codec_delta(model, delta),
        ):
            self.fail("A zero update must fail before use")
        delta[CODEBOOK_SIZE, 0] = 1
        with (
            self.assertRaisesRegex(ValueError, "Invalid Qwen codec update"),
            apply_codec_delta(model, delta),
        ):
            self.fail("An update to reserved rows must fail before use")
        self.assertTrue(torch.equal(head.weight, original))

    def test_teacher_forcing_predicts_next_frame_from_known_previous_frames(self) -> None:
        import numpy as np  # type: ignore[import-not-found]
        import torch

        class Talker(torch.nn.Module):
            config = SimpleNamespace(num_code_groups=2)
            code_predictor = SimpleNamespace(
                get_input_embeddings=lambda: [lambda ids: torch.stack((10 * ids, 20 * ids), 1)]
            )

            def get_input_embeddings(self) -> Any:
                return lambda ids: torch.stack((ids, 2 * ids), 1)

            def model(self, *, inputs_embeds: Any, use_cache: bool) -> Any:
                return SimpleNamespace(last_hidden_state=inputs_embeds)

            def forward(self, **_kwargs: Any) -> Any:
                raise AssertionError("Only the publisher prefix is needed")

        talker = Talker()
        pad = torch.tensor([[[7.0, 11.0]]])

        def generate_voice_clone(**kwargs: Any) -> None:
            self.assertTrue(kwargs["non_streaming_mode"])
            talker(
                inputs_embeds=torch.tensor([[[0.0, 1.0], [2.0, 3.0]]]),
                tts_pad_embed=pad,
                trailing_text_hidden=pad,
                attention_mask=torch.ones(1, 2),
            )

        codes = torch.tensor([[4, 5], [1, 2], [3, 4]])
        tokenizer = SimpleNamespace(encode=lambda _pcm, sr: SimpleNamespace(audio_codes=[codes]))
        model = SimpleNamespace(
            model=SimpleNamespace(talker=talker, speech_tokenizer=tokenizer),
            generate_voice_clone=generate_voice_clone,
        )
        prompt = SimpleNamespace(x_vector_only_mode=True, icl_mode=False)
        pcm = np.zeros(6000, dtype=np.float32)
        hidden, targets = teacher_forced_frames(model, "Synthetic reading.", pcm, prompt)
        self.assertEqual(targets.tolist(), [4, 1, 3])
        self.assertEqual(hidden.tolist(), [[2.0, 3.0], [61.0, 119.0], [28.0, 53.0]])
        self.assertFalse(talker._forward_pre_hooks)
        with self.assertRaisesRegex(ValueError, "Expected bounded mono synthetic PCM"):
            teacher_forced_frames(model, "Synthetic reading.", pcm.astype(np.float64), prompt)
