"""Positive-allowlist source archive gate and explicit builder tests."""

from __future__ import annotations

import os
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
from pathlib import Path
from unittest import TestCase, mock

from care4.safe_files import read_bounded_regular_file
from scripts import check_source_archive, check_source_hygiene
from scripts._check_common import REPO_ROOT, Findings


class SourceArchiveGateTests(TestCase):
    def setUp(self) -> None:
        private_temp = REPO_ROOT / ".care4" / "tmp"
        private_temp.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.temporary = tempfile.TemporaryDirectory(dir=private_temp)
        self.root = Path(self.temporary.name).absolute()
        for directory in check_source_hygiene.SOURCE_DIRECTORIES:
            (self.root / directory).mkdir()
        for name in check_source_hygiene.SOURCE_ROOT_FILES:
            (self.root / name).write_text(f"synthetic source {name}\n", encoding="utf-8")
        script = self.root / "scripts" / "care4.py"
        script.write_text("print('synthetic source')\n", encoding="utf-8")
        launcher = self.root / "Start Care4 Demo.command"
        launcher.chmod(0o755)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def inventory(self) -> tuple[check_source_archive.SourceArchiveInventory, Findings]:
        findings = Findings()
        inventory = check_source_archive.collect_source_inventory(self.root, findings)
        return inventory, findings

    def test_check_mode_is_read_only_and_does_not_create_an_archive_directory(self) -> None:
        output = StringIO()
        self.assertFalse((self.root / ".care4").exists())
        with redirect_stdout(output):
            result = check_source_archive.main(["check"], repository_root=self.root)
        self.assertEqual(result, 0, output.getvalue())
        self.assertIn("no archive created", output.getvalue())
        self.assertFalse((self.root / ".care4").exists())

    def test_inventory_never_enumerates_root_or_inspects_excluded_and_unrelated_entries(
        self,
    ) -> None:
        excluded = self.root / ".care4"
        excluded.mkdir(mode=0o700)
        (excluded / "bootstrap-credentials.txt").write_text(
            "opaque synthetic marker\n", encoding="utf-8"
        )
        virtual_environment = self.root / ".venv"
        virtual_environment.mkdir()
        unrelated = self.root / "operator-archive.zip"
        unrelated.write_bytes(b"PK\x03\x04opaque")
        original_iterdir = Path.iterdir
        original_lstat = Path.lstat

        def guarded_iterdir(path: Path) -> Iterator[Path]:
            if path == self.root:
                raise AssertionError("positive inventory must not enumerate the repository root")
            return original_iterdir(path)

        def guarded_lstat(path: Path) -> os.stat_result:
            if path in {excluded, virtual_environment, unrelated}:
                raise AssertionError("excluded and unrelated entries must not be inspected")
            return original_lstat(path)

        with (
            mock.patch.object(Path, "iterdir", guarded_iterdir),
            mock.patch.object(Path, "lstat", guarded_lstat),
        ):
            inventory, findings = self.inventory()
        self.assertEqual(findings.errors, [])
        self.assertTrue(inventory.members)
        self.assertNotIn("bootstrap-credentials.txt", repr(inventory))
        self.assertTrue(unrelated.exists())

    def test_forbidden_subtree_and_nested_archive_are_rejected_before_inspection(self) -> None:
        forbidden_directory = self.root / "apps" / "exports"
        forbidden_directory.mkdir()
        (forbidden_directory / "private.json").write_text("{}\n", encoding="utf-8")
        nested_archive = self.root / "apps" / "nested-source.zip"
        nested_archive.write_bytes(b"PK\x03\x04opaque")
        original_iterdir = Path.iterdir
        original_lstat = Path.lstat

        def guarded_iterdir(path: Path) -> Iterator[Path]:
            if path == forbidden_directory:
                raise AssertionError("forbidden subtree must not be enumerated")
            return original_iterdir(path)

        def guarded_lstat(path: Path) -> os.stat_result:
            if path in {forbidden_directory, nested_archive}:
                raise AssertionError("forbidden member must be rejected before lstat")
            return original_lstat(path)

        with (
            mock.patch.object(Path, "iterdir", guarded_iterdir),
            mock.patch.object(Path, "lstat", guarded_lstat),
        ):
            _inventory, findings = self.inventory()
        self.assertTrue(any("apps/exports" in item for item in findings.errors))
        self.assertTrue(any("apps/nested-source.zip" in item for item in findings.errors))

    def test_symlink_is_rejected_without_resolving_or_reading_its_target(self) -> None:
        target = self.root / "opaque-operator-file"
        target.write_text("not source\n", encoding="utf-8")
        link = self.root / "apps" / "linked.py"
        try:
            os.symlink(target, link)
        except (NotImplementedError, OSError):
            self.skipTest("symlink creation is unavailable")
        with (
            mock.patch.object(
                Path,
                "resolve",
                side_effect=AssertionError("source archive inventory must not resolve links"),
            ),
            mock.patch.object(
                check_source_archive,
                "read_bounded_regular_file",
                wraps=read_bounded_regular_file,
            ) as bounded_read,
        ):
            _inventory, findings = self.inventory()
        self.assertTrue(any("apps/linked.py" in item for item in findings.errors))
        self.assertFalse(
            any(
                call.kwargs.get("relative_path") == Path("apps/linked.py")
                for call in bounded_read.mock_calls
            )
        )

    def test_member_policy_rejects_escape_runtime_backup_secret_and_archive_names(
        self,
    ) -> None:
        forbidden = (
            "/absolute.py",
            "../escape.py",
            "apps/../escape.py",
            "C:\\absolute.py",
            "apps//empty.py",
            ".care4/secrets.env",
            "apps/__pycache__/compiled.pyc",
            "docs/__MACOSX/readme.md",
            "apps/runtime.sqlite3",
            "docs/nested.tar.gz",
            "docs/source.whl",
            "docs/._README.md",
            "docs/.DS_Store",
            "docs/notes.bak",
            "docs/credentials.json",
            "docs/interview_credentials.txt",
            "docs/coverage/index.html",
            "docs/.coverage.worker",
            "apps/runtime.sqlite3-wal",
            "docs/file.txt~",
        )
        for name in forbidden:
            with (
                self.subTest(name=name),
                self.assertRaises(check_source_archive.SourceArchiveError),
            ):
                check_source_archive.validate_member_name(name)

    def test_member_policy_rejects_exact_casefold_and_unicode_duplicates(self) -> None:
        for names in (
            ("docs/readme.md", "docs/readme.md"),
            ("docs/README.md", "docs/readme.md"),
            (
                "docs/caf\N{LATIN SMALL LETTER E WITH ACUTE}.md",
                "docs/cafe\N{COMBINING ACUTE ACCENT}.md",
            ),
        ):
            with (
                self.subTest(names=names),
                self.assertRaises(check_source_archive.SourceArchiveError),
            ):
                check_source_archive.validate_member_names(names)

    def test_builder_revalidates_untrusted_inventory_before_creating_output(self) -> None:
        member = check_source_archive.SourceArchiveMember(
            name="../escape.py",
            content=b"print('synthetic')\n",
            source_mode=0o644,
        )
        inventory = check_source_archive.SourceArchiveInventory(
            members=(member,),
            uncompressed_bytes=len(member.content),
            manifest_sha256="0" * 64,
        )
        self.assertFalse((self.root / ".care4").exists())
        with self.assertRaises(check_source_archive.SourceArchiveError):
            check_source_archive.build_source_archive(
                repository_root=self.root,
                inventory=inventory,
                output=Path(".care4/release/malicious.zip"),
            )
        self.assertFalse((self.root / ".care4").exists())

    def test_builder_rejects_duplicate_and_tampered_inventory(self) -> None:
        inventory, findings = self.inventory()
        self.assertEqual(findings.errors, [])
        first = inventory.members[0]
        duplicate = check_source_archive.SourceArchiveInventory(
            members=(first, first),
            uncompressed_bytes=len(first.content) * 2,
            manifest_sha256=inventory.manifest_sha256,
        )
        tampered = check_source_archive.SourceArchiveInventory(
            members=inventory.members,
            uncompressed_bytes=inventory.uncompressed_bytes,
            manifest_sha256="0" * 64,
        )
        for label, invalid in (("duplicate", duplicate), ("tampered", tampered)):
            with (
                self.subTest(label=label),
                self.assertRaises(check_source_archive.SourceArchiveError),
            ):
                check_source_archive.build_source_archive(
                    repository_root=self.root,
                    inventory=invalid,
                    output=Path(f".care4/release/{label}.zip"),
                )

    def test_builder_is_deterministic_bounded_and_refuses_overwrite(self) -> None:
        inventory, findings = self.inventory()
        self.assertEqual(findings.errors, [])
        first = Path(".care4/release/care4-source-one.zip")
        second = Path(".care4/release/care4-source-two.zip")
        first_path, first_digest = check_source_archive.build_source_archive(
            repository_root=self.root,
            inventory=inventory,
            output=first,
        )
        second_path, second_digest = check_source_archive.build_source_archive(
            repository_root=self.root,
            inventory=inventory,
            output=second,
        )
        self.assertEqual(first_digest, second_digest)
        self.assertEqual(first_path.read_bytes(), second_path.read_bytes())
        self.assertEqual(
            first_digest,
            sha256(first_path.read_bytes(), usedforsecurity=True).hexdigest(),
        )
        before = first_path.read_bytes()
        with self.assertRaises(check_source_archive.SourceArchiveError):
            check_source_archive.build_source_archive(
                repository_root=self.root,
                inventory=inventory,
                output=first,
            )
        self.assertEqual(first_path.read_bytes(), before)

        with zipfile.ZipFile(first_path, "r") as archive:
            names = archive.namelist()
            self.assertEqual(names, sorted(names))
            self.assertEqual(len(names), len(set(names)))
            self.assertEqual(names, [member.name for member in inventory.members])
            self.assertTrue(all(not name.startswith((".care4/", ".venv/")) for name in names))
            self.assertTrue(all(not information.is_dir() for information in archive.infolist()))
            self.assertTrue(
                all(
                    information.date_time == check_source_archive.ARCHIVE_TIMESTAMP
                    for information in archive.infolist()
                )
            )
            self.assertIsNone(archive.testzip())

    def test_builder_accepts_only_private_in_repository_destination_and_no_overwrite(
        self,
    ) -> None:
        inventory, findings = self.inventory()
        self.assertEqual(findings.errors, [])
        invalid_outputs = (
            Path("source.zip"),
            Path(".care4/source.zip"),
            Path(".care4/release/nested/source.zip"),
            Path(".care4/release/../escape.zip"),
            self.root.parent / "outside.zip",
        )
        for output in invalid_outputs:
            with (
                self.subTest(output=output),
                self.assertRaises(check_source_archive.SourceArchiveError),
            ):
                check_source_archive.build_source_archive(
                    repository_root=self.root,
                    inventory=inventory,
                    output=output,
                )
