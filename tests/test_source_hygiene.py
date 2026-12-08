from __future__ import annotations

import os
import stat
import tempfile
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
from pathlib import Path
from unittest import TestCase, mock

from scripts import check_source_hygiene
from scripts._check_common import Findings


class SourceHygieneTests(TestCase):
    def setUp(self) -> None:
        (check_source_hygiene.REPO_ROOT / ".care4" / "tmp").mkdir(
            parents=True,
            exist_ok=True,
            mode=0o700,
        )
        self.temporary = tempfile.TemporaryDirectory(
            dir=check_source_hygiene.REPO_ROOT / ".care4" / "tmp"
        )
        self.root = Path(self.temporary.name)
        (self.root / "scripts").mkdir()
        for name in check_source_hygiene.SOURCE_ROOT_FILES:
            (self.root / name).write_text("safe\n", encoding="utf-8")
        for name in check_source_hygiene.SOURCE_DIRECTORIES - {"scripts"}:
            (self.root / name).mkdir()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def findings(self) -> Findings:
        findings = Findings()
        check_source_hygiene.check_source_tree(self.root, findings)
        return findings

    def snapshot(self) -> tuple[tuple[str, str, int, str], ...]:
        entries: list[tuple[str, str, int, str]] = []
        pending = [self.root]
        while pending:
            directory = pending.pop()
            for path in sorted(directory.iterdir(), key=lambda item: item.name):
                relative = path.relative_to(self.root).as_posix()
                metadata = path.lstat()
                mode = stat.S_IMODE(metadata.st_mode)
                if stat.S_ISLNK(metadata.st_mode):
                    entries.append((relative, "symlink", mode, os.readlink(path)))
                elif stat.S_ISDIR(metadata.st_mode):
                    entries.append((relative, "directory", mode, ""))
                    pending.append(path)
                elif stat.S_ISREG(metadata.st_mode):
                    entries.append(
                        (
                            relative,
                            "regular",
                            mode,
                            sha256(path.read_bytes(), usedforsecurity=True).hexdigest(),
                        )
                    )
                else:
                    entries.append((relative, "special", mode, ""))
        return tuple(sorted(entries))

    def test_clean_text_tree_passes_and_markdown_hard_break_is_allowed(self) -> None:
        (self.root / "README.md").write_text("deliberate break  \nnext\n", encoding="utf-8")
        (self.root / "scripts" / "safe.py").write_text("value = 1\n", encoding="utf-8")
        (self.root / ".ruff_cache").mkdir()
        with mock.patch.object(
            Path,
            "read_bytes",
            side_effect=AssertionError("ordinary Path.read_bytes must not be used"),
        ):
            self.assertEqual(self.findings().errors, [])

    def test_nested_cache_directory_fails_while_top_level_runtime_cache_is_excluded(
        self,
    ) -> None:
        nested_cache = self.root / "care4" / "__pycache__"
        nested_cache.mkdir()
        (nested_cache / "module.cpython-313.pyc").write_bytes(b"compiled")
        findings = self.findings()
        self.assertTrue(
            any(
                "care4/__pycache__ is a forbidden cache directory" in error
                for error in findings.errors
            )
        )

    def test_binary_cache_media_and_whitespace_fail(self) -> None:
        (self.root / "apps" / "Archive.zip").write_bytes(b"PK\x03\x04")
        (self.root / "scripts" / "compiled.pyc").write_bytes(b"compiled")
        (self.root / "static" / "generated.wav").write_bytes(b"RIFF")
        (self.root / "care4" / "nul.py").write_bytes(b"x\x00\n")
        (self.root / "care4" / "bootstrap-credentials.txt").write_text(
            "synthetic-secret\n",
            encoding="utf-8",
        )
        (self.root / "docs" / "bad.md").write_text("bad \n", encoding="utf-8")
        (self.root / "tests" / "no-newline.py").write_text("value = 1", encoding="utf-8")
        findings = self.findings()
        self.assertGreaterEqual(len(findings.errors), 7)

    def test_unrelated_root_entries_warn_without_inspection_or_mutation(self) -> None:
        archive = self.root / "Archive.zip"
        archive.write_bytes(b"PK\x03\x04synthetic archive bytes")
        (self.root / "operator-notes.txt").write_text(
            "unrelated synthetic note\n",
            encoding="utf-8",
        )
        unrelated = self.root / "operator-backup"
        unrelated.mkdir()
        (unrelated / "opaque.bin").write_bytes(b"\x00\xff")
        before = self.snapshot()

        findings = self.findings()

        self.assertEqual(findings.errors, [])
        self.assertEqual(
            findings.warnings,
            ["3 unrelated top-level entries were ignored without inspection"],
        )
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(archive.exists())
        self.assertTrue(unrelated.exists())

    def test_main_reports_bounded_warning_count_without_unrelated_names(self) -> None:
        sensitive_name = "recipient-secret-archive.zip"
        (self.root / sensitive_name).write_bytes(b"opaque synthetic bytes")
        output = StringIO()

        with (
            mock.patch.object(check_source_hygiene, "REPO_ROOT", self.root),
            redirect_stdout(output),
        ):
            result = check_source_hygiene.main()

        rendered = output.getvalue()
        self.assertEqual(result, 0)
        self.assertIn("1 unrelated top-level entry was ignored without inspection", rendered)
        self.assertIn("1 unrelated root warning(s)", rendered)
        self.assertNotIn(sensitive_name, rendered)

    def test_sensitive_artifacts_inside_intended_sources_still_fail(self) -> None:
        (self.root / "apps" / "Archive.zip").write_bytes(b"PK\x03\x04")
        (self.root / "docs" / ".DS_Store").write_bytes(b"metadata")
        cache = self.root / "tests" / "__pycache__"
        cache.mkdir()
        (cache / "test.cpython-313.pyc").write_bytes(b"compiled")

        findings = self.findings()

        self.assertTrue(any("apps/Archive.zip" in error for error in findings.errors))
        self.assertTrue(any(".DS_Store" in error for error in findings.errors))
        self.assertTrue(any("__pycache__" in error for error in findings.errors))

    def test_symlink_and_unexpected_executable_fail(self) -> None:
        target = self.root / "scripts" / "target.py"
        target.write_text("value = 1\n", encoding="utf-8")
        link = self.root / "scripts" / "link.py"
        try:
            os.symlink(target.name, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        target.chmod(0o755)
        findings = self.findings()
        self.assertTrue(any("symlink" in error for error in findings.errors))
        self.assertTrue(any("executable" in error for error in findings.errors))

    def test_source_symlink_target_is_never_resolved_or_read(self) -> None:
        outside = self.root.parent / f"{self.root.name}-outside.txt"
        outside.write_text("outside synthetic marker\n", encoding="utf-8")
        link = self.root / "care4" / "outside.py"
        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError):
            outside.unlink(missing_ok=True)
            self.skipTest("symlinks unavailable")
        try:
            with (
                mock.patch.object(
                    Path,
                    "resolve",
                    side_effect=AssertionError("symlink target must not be resolved"),
                ),
                mock.patch.object(
                    Path,
                    "read_bytes",
                    side_effect=AssertionError("symlink target must not be read"),
                ),
            ):
                findings = self.findings()
            self.assertTrue(any("unexpected source symlink" in item for item in findings.errors))
        finally:
            outside.unlink(missing_ok=True)
