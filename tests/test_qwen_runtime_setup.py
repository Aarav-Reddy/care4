"""Exercise the bounded wheel installer using an in-memory synthetic wheel."""

import hashlib
import io
import tempfile
import unittest
import zipfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from scripts import prepare_qwen_runtime as setup


class QwenRuntimeSetupTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        work = setup.ROOT / ".care4" / "tmp"
        work.mkdir(exist_ok=True, parents=True)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory(dir=work)))
        self.libs = self.root / "libs"
        self.libs.mkdir()
        self.stack.enter_context(patch.object(setup, "RUNTIME_ROOT", self.root))
        self.stack.enter_context(patch.object(setup, "LIBS", self.libs))

    def wheel(self, members):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            for name, body in members:
                archive.writestr(name, body)
        data = stream.getvalue()
        self.stack.enter_context(
            patch.object(
                setup,
                "asset_for",
                return_value={
                    "filename": "synthetic-1.0-py3-none-any.whl",
                    "size": len(data),
                    "digests": {"sha256": hashlib.sha256(data).hexdigest()},
                    "url": "https://files.pythonhosted.org/unused-test.whl",
                },
            )
        )
        self.stack.enter_context(patch.object(setup, "fetch", return_value=data))

    def test_only_new_members_rollback_after_a_conflict(self):
        self.wheel([("fresh.py", b"data"), ("existing.py", b"other")])
        (self.libs / "existing.py").write_bytes(b"kept")
        with patch.object(setup, "limit"), self.assertRaises(FileExistsError):
            setup.install("synthetic", "1.0")
        self.assertEqual((self.libs / "existing.py").read_bytes(), b"kept")
        self.assertFalse((self.libs / "fresh.py").exists())
        self.assertFalse((self.root / "synthetic.installed.json").exists())

    def test_disk_reserve_is_checked_again_during_a_member_write(self):
        self.wheel([("asset.bin", b"a" * (1024**2 + 20))])
        with (
            patch.object(setup, "limit", side_effect=[None, None, None, OSError("reserve")]),
            self.assertRaises(OSError),
        ):
            setup.install("synthetic", "1.0")
        self.assertEqual(list(self.libs.iterdir()), [])

    def test_invalid_archive_path_never_opens_a_target(self):
        self.wheel([("../outside.py", b"unexpected")])
        with patch.object(setup, "limit"), self.assertRaises(ValueError):
            setup.install("synthetic", "1.0")
        self.assertFalse((self.root / "outside.py").exists())
