"""The offline installer verifies public inputs and publishes complete assets."""

import hashlib
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from care4.voice_assets import ASSETS
from scripts import prepare_local_voice as setup
from scripts._check_common import REPO_ROOT
from scripts.prepare_voice_preset import preset_from_archive


class LocalVoiceSetupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=REPO_ROOT)))
        self.enterContext(patch.object(setup, "REPO_ROOT", self.root))
        self.target = self.root / ".care4" / "fixture" / "public.bin"
        self.content = b"public test fixture"
        entry = (
            self.target.relative_to(self.root).as_posix(),
            len(self.content),
            hashlib.sha256(self.content).hexdigest(),
        )
        self.enterContext(patch.dict(ASSETS, {"public.bin": entry}))

    def test_rejects_wrong_archives_before_unpacking(self) -> None:
        with self.assertRaisesRegex(ValueError, "Incorrect ONNX"):
            setup.runtime_files(b"not a runtime")
        with self.assertRaisesRegex(ValueError, "Unexpected voice archive"):
            preset_from_archive(b"not a voice")

    def test_missing_source_fails_without_creating_runtime_directory(self) -> None:
        with redirect_stdout(io.StringIO()):
            self.assertEqual(setup.main(), 1)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_publication_is_repeatable_and_preserves_wrong_existing_files(self) -> None:
        setup.publish("public.bin", self.content)
        previous = self.target.stat()
        setup.publish("public.bin", self.content)
        self.assertEqual(self.target.read_bytes(), self.content)
        self.assertTrue(os.path.samestat(previous, self.target.stat()))
        self.target.write_bytes(b"x" * len(self.content))
        with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
            setup.publish("public.bin", self.content)
        self.assertEqual(self.target.read_bytes(), b"x" * len(self.content))

    def test_invalid_source_never_creates_output_directories(self) -> None:
        with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
            setup.publish("public.bin", b"wrong")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_changed_directory_cannot_redirect_publication_or_cleanup(self) -> None:
        saved = self.root / "original"
        alternate = self.root / "alternate"
        alternate.mkdir()
        link = os.link

        def publish_during_directory_change(
            src: str, dst: str, *, src_dir_fd: int, dst_dir_fd: int, follow_symlinks: bool
        ) -> None:
            self.target.parent.rename(saved)
            self.target.parent.symlink_to(alternate, target_is_directory=True)
            link(
                src,
                dst,
                src_dir_fd=src_dir_fd,
                dst_dir_fd=dst_dir_fd,
                follow_symlinks=follow_symlinks,
            )

        with patch.object(os, "link", side_effect=publish_during_directory_change):
            with self.assertRaises(OSError):
                setup.publish("public.bin", self.content)
        self.assertEqual(list(alternate.iterdir()), [])
        self.assertEqual([path.name for path in saved.iterdir()], ["public.bin"])
        self.assertEqual((saved / "public.bin").read_bytes(), self.content)
