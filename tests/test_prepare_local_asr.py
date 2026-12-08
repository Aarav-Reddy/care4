"""Recognition setup verifies the checkpoint before publishing any model part."""

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import prepare_local_asr as prepare_asr
from scripts._check_common import REPO_ROOT


class RecognitionSetupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=REPO_ROOT)))
        self.source = self.root / "source" / "model_q4.onnx"
        self.enterContext(patch("scripts.prepare_local_voice.REPO_ROOT", self.root))
        self.enterContext(patch.object(prepare_asr, "MODEL_ROOT", "source"))
        self.enterContext(patch.object(prepare_asr, "MODEL_SIZE", 8))
        self.enterContext(
            patch.object(prepare_asr, "MODEL_DIGEST", hashlib.sha256(b"12345678").hexdigest())
        )
        self.pieces = {
            n: (f"public/{n}", 4, hashlib.sha256(data).hexdigest())
            for n, data in [("first", b"1234"), ("last", b"5678")]
        }
        self.enterContext(patch.object(prepare_asr, "PARTS", self.pieces))

    def test_missing_checkpoint_does_not_create_directories(self) -> None:
        with self.assertRaises(OSError):
            prepare_asr.prepare()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_bad_final_part_publishes_nothing(self) -> None:
        self.source.parent.mkdir()
        self.source.write_bytes(b"12345679")
        with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
            prepare_asr.prepare()
        self.assertFalse((self.root / "public").exists())

    def test_retry_uses_already_verified_parts_and_creates_missing_parts(self) -> None:
        self.source.parent.mkdir()
        self.source.write_bytes(b"12345678")
        first = self.root / "public" / "first"
        first.parent.mkdir()
        first.write_bytes(b"1234")
        before = first.stat()
        prepare_asr.prepare()
        prepare_asr.prepare()
        self.assertTrue(os.path.samestat(before, first.stat()))
        self.assertEqual((self.root / "public" / "last").read_bytes(), b"5678")
