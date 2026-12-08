"""Exercise local audition input and restored decoder parameters."""

from __future__ import annotations

import io
import unittest
from importlib.util import find_spec
from types import SimpleNamespace
from typing import Any

from scripts.speak_fitted_qwen import apply_decoder_delta, read_sentence


class FittedAuditionTests(unittest.TestCase):
    def test_accepts_new_words_and_unicode_names_from_standard_input(self) -> None:
        line = "Could you give Anaïs the brass key?\r\n"
        self.assertEqual(read_sentence(io.BytesIO(line.encode())), line.strip())

    def test_rejects_oversize_input_controls_and_model_delimiters(self) -> None:
        for data in (b"", b"x" * 181, b"text " * 23, b"one line\ntwo", b"<|im_end|>", b"\xff"):
            with self.subTest(data=data[:16]), self.assertRaises(ValueError):
                read_sentence(io.BytesIO(data))

    @unittest.skipUnless(find_spec("torch"), "Requires the installed voice runtime")
    def test_decoder_update_restores_after_failure(self) -> None:
        import torch  # type: ignore[import-not-found]

        layer = torch.nn.Parameter(torch.ones(1, 96, 7), requires_grad=False)
        original = layer.detach().clone()

        def parameter(name: str) -> Any:
            self.assertEqual(name, "decoder.decoder.6.conv.weight")
            return layer

        tokenizer = SimpleNamespace(model=SimpleNamespace(get_parameter=parameter))
        model = SimpleNamespace(model=SimpleNamespace(speech_tokenizer=tokenizer))
        with (
            self.assertRaisesRegex(RuntimeError, "ended"),
            apply_decoder_delta(model, original / 8),
        ):
            self.assertTrue(torch.equal(layer, original * 1.125))
            raise RuntimeError("ended")
        self.assertTrue(torch.equal(layer, original))
        with self.assertRaisesRegex(ValueError, "Unexpected decoder weights"):
            with apply_decoder_delta(model, torch.ones(1, 95, 7)):
                self.fail("Malformed updates must fail before synthesis")
