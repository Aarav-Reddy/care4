"""Small offline controls for assignment from the compact checkpoint iterator."""

from __future__ import annotations

import unittest
from importlib.util import find_spec
from typing import Any

from scripts.qwen_compact_runtime import assign_weights


@unittest.skipUnless(find_spec("torch"), "Optional torch is installed in the voice runtime")
class CompactRuntimeTests(unittest.TestCase):
    @staticmethod
    def module() -> Any:
        import torch  # type: ignore[import-not-found]

        m = torch.nn.Module()
        m.linear = torch.nn.Linear(2, 2, bias=False, device="meta")
        m.shared = m.linear.weight
        m.register_buffer("count", torch.tensor([0], dtype=torch.int64))
        m.register_buffer("frequency", torch.tensor([0.25]), persistent=False)
        m.original_frequency = m.frequency
        return m

    def test_restore_tied_parameter_buffer_and_local_rotary_state(self) -> None:
        import torch

        model = self.module()
        values = torch.tensor([[1, 2], [3, 4]], dtype=torch.bfloat16)
        assign_weights(model, [("linear.weight", values), ("count", torch.tensor([6]))])
        self.assertIs(model.shared, model.linear.weight)
        self.assertIs(model.frequency, model.original_frequency)
        self.assertEqual(model.frequency.tolist(), [0.25])
        self.assertEqual(model.count.item(), 6)
        self.assertFalse(model.linear.weight.requires_grad)
        self.assertEqual(model.linear(torch.tensor([1.0, 1.0])).tolist(), [3.0, 7.0])

    def test_reject_bad_shapes_dtypes_alias_conflicts_and_missing_keys(self) -> None:
        import torch

        vals = torch.ones(2, 2)
        for pairs in [
            [("linear.weight", torch.ones(2))],
            [("unknown", vals)],
            [("linear.weight", vals), ("linear.weight", vals)],
            [("linear.weight", vals), ("shared", -vals)],
            [("linear.weight", vals), ("count", torch.ones(1))],
            [("count", torch.tensor([1]))],
        ]:
            with self.subTest(keys=[k for k, _ in pairs]), self.assertRaises(ValueError):
                assign_weights(self.module(), pairs)

    def test_bfloat_main_and_float_codec_share_integer_and_rotary_contract(self) -> None:
        import torch

        for dtype in (torch.bfloat16, torch.float32):
            m = self.module()
            assign_weights(
                m,
                [("linear.weight", torch.eye(2)), ("count", torch.tensor([1]))],
                float_dtype=dtype,
            )
            signal = torch.tensor([[0.25, 0.5]], dtype=dtype)
            self.assertTrue(torch.equal(m.linear(signal), signal))
            self.assertEqual(m.count.dtype, torch.int64)
            self.assertEqual(m.frequency.dtype, torch.float32)
        with self.assertRaises(ValueError):
            assign_weights(self.module(), [], float_dtype=torch.int8)
