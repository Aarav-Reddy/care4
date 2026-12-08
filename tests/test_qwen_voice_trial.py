"""Only synthetic arrays and a spy generator. The real Qwen checkpoint is optional."""

import dataclasses
import importlib.util
import io
import json
import struct
import unittest
from pathlib import Path

from scripts.benchmark_qwen_voice import generate, pool_speakers, read_trial, verify_model

present = all(importlib.util.find_spec(n) for n in ("numpy", "torch", "scipy"))
if present:
    import numpy as np
    import torch


class QwenArchiveTests(unittest.TestCase):
    def test_missing_private_cache_is_actionable(self):
        with self.assertRaisesRegex(FileNotFoundError, "Missing local Qwen"):
            verify_model(Path(__file__).resolve().parent / "absent-qwen-test-cache")


@unittest.skipUnless(present, "Requires the local voice numeric runtime")
class QwenTrialTests(unittest.TestCase):
    def setUp(self):
        self.header = {
            "referenceTexts": ["Please stop."] * 6,
            "sentences": ["Bring water.", "Please wait."],
            "seeds": [63000, 63001],
        }
        self.body = (struct.pack("<II", 16000, 4000) + np.zeros(4000, dtype="<f4").tobytes()) * 6

    def payload(self, header):
        data = json.dumps(header).encode()
        return struct.pack("<I", len(data)) + data + self.body

    def test_bounded_input_and_size_mismatch(self):
        header, waves = read_trial(io.BytesIO(self.payload(self.header)))
        self.assertEqual(header, self.header)
        self.assertEqual([len(a) for a in waves], [4000] * 6)
        for count in (1, 3, 4):
            expanded = {
                **header,
                "sentences": ["Set the cup here."] * count,
                "seeds": list(range(count)),
            }
            self.assertEqual(read_trial(io.BytesIO(self.payload(expanded)))[0], expanded)
        for bad in (
            self.payload(header) + b"x",
            self.payload(header)[:-1],
            struct.pack("<I", 65536),
            self.payload({**header, "seeds": [True, 1]}),
            self.payload({**header, "extra": 0}),
        ):
            with self.assertRaises(ValueError):
                read_trial(io.BytesIO(bad))

    def test_speaker_pool_preserves_mean_norm_and_normalizes_each_direction(self):
        a, b = torch.tensor([4.0, 0.0]), torch.tensor([0.0, 2.0])
        result = pool_speakers([a, b])
        self.assertAlmostEqual(float(result.norm()), 3, places=5)
        torch.testing.assert_close(result, torch.full((2,), 3 / (2**0.5)))
        with self.assertRaises(ValueError):
            pool_speakers([a, -a])

    def test_context_receiver_restricts_each_pair_to_two_distinct_enrollment_readings(self):
        header = {**self.header, "contextPairs": [[0, 1], [3, 5]]}
        parsed, _ = read_trial(io.BytesIO(self.payload(header)), with_context=True)
        self.assertEqual(parsed, header)
        for pairs in ([[0, 6], [3, 5]], [[2, 2], [3, 5]], [[3, 5]], [[False, 1], [4, 5]]):
            with self.assertRaisesRegex(ValueError, "context"):
                read_trial(
                    io.BytesIO(self.payload({**header, "contextPairs": pairs})), with_context=True
                )
        with self.assertRaisesRegex(ValueError, "header"):
            read_trial(io.BytesIO(self.payload(header)))

    def test_both_arms_share_the_first_prompt_and_seed_but_receive_distinct_speaker_vectors(self):
        @dataclasses.dataclass
        class Item:
            ref_spk_embedding: object
            ref_code: object
            ref_text: str

        class Spy:
            calls = []
            model = None
            index = 0

            def extract_speaker_embedding(self, audio, sr):
                self.index += 1
                self_outer.assertEqual(sr, 24000)
                return torch.tensor([1.0, float(self.index)])

            def create_voice_clone_prompt(self, ref_audio, ref_text):
                self_outer.assertEqual(ref_audio[1], 24000)
                return [Item(torch.tensor([1.0, 0.0]), torch.tensor([19]), ref_text)]

            def generate_voice_clone(self, **kwargs):
                prompt = kwargs["voice_clone_prompt"][0]
                self.calls.append(
                    (
                        kwargs["text"],
                        prompt.ref_text,
                        int(prompt.ref_code[0]),
                        prompt.ref_spk_embedding.clone(),
                        torch.initial_seed(),
                    )
                )
                self_outer.assertEqual(kwargs["max_new_tokens"], 96)
                return [np.zeros(6000, dtype=np.float32)], 24000

        self_outer = self
        spy = Spy()
        spy.model = spy
        original = [np.ones(4000, np.float32) * 0.1 for _ in range(6)]
        outputs = list(generate(spy, self.header, original))
        self.assertEqual(len(outputs), 4)
        self.assertTrue(all(np.count_nonzero(w) == 0 for w in original))
        self.assertEqual([call[-1] for call in spy.calls], [63000, 63000, 63001, 63001])
        self.assertEqual(
            [call[0] for call in spy.calls], ["Bring water."] * 2 + ["Please wait."] * 2
        )
        self.assertTrue(all(call[1:3] == ("Please stop.", 19) for call in spy.calls))
        self.assertFalse(torch.equal(spy.calls[0][3], spy.calls[1][3]))
        script = ["One.", "Two.", "Three.", "Four.", "Five.", "Six."]
        alternate = {**self.header, "referenceTexts": script, "contextPairs": [[2, 4], [3, 5]]}
        spy.index = 0
        spy.calls.clear()
        list(generate(spy, alternate, [np.ones(4000, np.float32) * 0.1 for _ in script]))
        self.assertEqual(
            [call[1] for call in spy.calls],
            [
                "One. Two.",
                "Three. Five.",
                "One. Two.",
                "Four. Six.",
            ],
        )
        self.assertEqual([call[-1] for call in spy.calls], [63000, 63000, 63001, 63001])
        both = spy.calls.copy()
        for arm in (0, 1):
            spy.index = 0
            spy.calls.clear()
            seeded = {**alternate, "seeds": [73000, 73001]}
            waves = [np.ones(4000, np.float32) * 0.1 for _ in script]
            outputs = list(generate(spy, seeded, waves, selected_arm=arm))
            self.assertEqual(len(outputs), 2)
            self.assertTrue(all(np.count_nonzero(w) == 0 for w in waves))
            for call, first in zip(spy.calls, both[arm::2], strict=True):
                self.assertEqual(call[:3], first[:3])
                torch.testing.assert_close(call[3], first[3])
                self.assertEqual(call[-1], first[-1] + 10000)
