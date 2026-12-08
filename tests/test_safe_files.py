"""Bounded no-follow file-read boundary tests."""

from __future__ import annotations

import os
import socket
import stat
import tempfile
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from apps.simulations.services import (
    ScenarioError,
    SyntheticSpeechUnavailableError,
    load_ontology,
    load_speech_presentation_catalog,
)
from care4.json_tools import StrictJsonError, validate_schema
from care4.safe_files import (
    SafeFileError,
    SafeFileMissingError,
    list_bounded_directory_names,
    read_bounded_regular_file,
)


class BoundedRegularFileTests(SimpleTestCase):
    def setUp(self) -> None:
        super().setUp()
        temporary_root = Path(settings.DATA_ROOT) / "tmp"
        temporary_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.temporary = tempfile.TemporaryDirectory(
            prefix="safe-file-tests-",
            dir=temporary_root,
        )
        self.root = Path(self.temporary.name)

    def tearDown(self) -> None:
        self.temporary.cleanup()
        super().tearDown()

    def read(
        self,
        relative_path: str,
        *,
        maximum_bytes: int = 128,
        allow_empty: bool = True,
    ) -> bytes:
        return read_bounded_regular_file(
            trusted_root=self.root,
            relative_path=relative_path,
            maximum_bytes=maximum_bytes,
            purpose="Synthetic bounded test file",
            allow_empty=allow_empty,
        )

    def test_regular_empty_exact_limit_and_multilingual_files(self) -> None:
        value = "مرحبا — नमस्ते — שלום\n".encode()
        path = self.root / "multilingual.txt"
        path.write_bytes(value)
        self.assertEqual(self.read(path.name, maximum_bytes=len(value)), value)

        empty = self.root / "empty.txt"
        empty.write_bytes(b"")
        self.assertEqual(self.read(empty.name, maximum_bytes=0), b"")
        with self.assertRaisesRegex(SafeFileError, "must not be empty"):
            self.read(empty.name, maximum_bytes=1, allow_empty=False)

        over = self.root / "over.txt"
        over.write_bytes(b"1234")
        with self.assertRaisesRegex(SafeFileError, "bounded size"):
            self.read(over.name, maximum_bytes=3)

    def test_rejects_missing_absolute_traversal_nul_and_malformed_paths(self) -> None:
        with self.assertRaises(SafeFileMissingError):
            self.read("missing.txt")
        for value in (
            "",
            "/absolute.txt",
            "../escape.txt",
            "nested/../escape.txt",
            "./file.txt",
            "nested//file.txt",
            "nested\\file.txt",
            "nul\x00.txt",
            "C:/absolute.txt",
        ):
            with self.subTest(value=value):
                with self.assertRaises(SafeFileError):
                    self.read(value)

    def test_final_and_parent_symlinks_fail_for_inside_and_outside_targets(self) -> None:
        outside = self.root.parent / f"{self.root.name}-outside.txt"
        outside.write_bytes(b"outside synthetic data")
        inside = self.root / "inside.txt"
        inside.write_bytes(b"inside synthetic data")
        final_inside = self.root / "final-inside.txt"
        final_outside = self.root / "final-outside.txt"
        real_parent = self.root / "real-parent"
        real_parent.mkdir()
        (real_parent / "child.txt").write_bytes(b"child")
        parent_link = self.root / "linked-parent"
        try:
            final_inside.symlink_to(inside.name)
            final_outside.symlink_to(outside)
            parent_link.symlink_to(real_parent.name, target_is_directory=True)
        except (NotImplementedError, OSError):
            outside.unlink(missing_ok=True)
            self.skipTest("symlinks are unavailable on this platform")
        try:
            for relative in (
                final_inside.name,
                final_outside.name,
                f"{parent_link.name}/child.txt",
            ):
                with self.subTest(relative=relative):
                    with self.assertRaises(SafeFileError):
                        self.read(relative)
        finally:
            outside.unlink(missing_ok=True)

    def test_rejects_directory_and_fifo(self) -> None:
        directory = self.root / "directory"
        directory.mkdir()
        with self.assertRaises(SafeFileError):
            self.read(directory.name)

        if os.name != "posix":
            self.skipTest("FIFO creation requires POSIX")
        fifo = self.root / "synthetic.fifo"
        os.mkfifo(fifo)
        with self.assertRaises(SafeFileError):
            self.read(fifo.name)

    def test_rejects_unix_socket_where_sandbox_permits_creation(self) -> None:
        if os.name != "posix":
            self.skipTest("Unix-domain sockets require POSIX")
        socket_path = self.root / "synthetic.sock"
        unix_socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            try:
                unix_socket.bind(str(socket_path))
            except OSError:
                self.skipTest(
                    "runtime does not permit a Unix-domain socket at the isolated test path"
                )
            with self.assertRaises(SafeFileError):
                self.read(socket_path.name)
        finally:
            unix_socket.close()

    def test_growth_shrink_and_injected_identity_change_fail_closed(self) -> None:
        growth = self.root / "growth.bin"
        growth.write_bytes(b"A")
        real_read = os.read
        did_grow = False

        def read_then_grow(descriptor: int, count: int) -> bytes:
            nonlocal did_grow
            content = real_read(descriptor, count)
            if content and not did_grow:
                did_grow = True
                with growth.open("ab") as destination:
                    destination.write(b"B")
            return content

        with mock.patch("care4.safe_files.os.read", side_effect=read_then_grow):
            with self.assertRaisesRegex(SafeFileError, "changed"):
                self.read(growth.name)

        shrink = self.root / "shrink.bin"
        shrink.write_bytes(b"AB")
        did_shrink = False

        def read_then_shrink(descriptor: int, count: int) -> bytes:
            nonlocal did_shrink
            content = real_read(descriptor, count)
            if content and not did_shrink:
                did_shrink = True
                shrink.write_bytes(b"")
            return content

        with mock.patch("care4.safe_files.os.read", side_effect=read_then_shrink):
            with self.assertRaisesRegex(SafeFileError, "changed"):
                self.read(shrink.name)

        identity = self.root / "identity.bin"
        identity.write_bytes(b"A")
        real_fstat = os.fstat
        regular_calls = 0

        def changed_identity(descriptor: int) -> os.stat_result:
            nonlocal regular_calls
            metadata = real_fstat(descriptor)
            if stat.S_ISREG(metadata.st_mode):
                regular_calls += 1
                if regular_calls == 2:
                    values = list(metadata)
                    values[1] += 1
                    return os.stat_result(values)
            return metadata

        with mock.patch("care4.safe_files.os.fstat", side_effect=changed_identity):
            with self.assertRaisesRegex(SafeFileError, "changed"):
                self.read(identity.name)

    def test_final_descriptor_closes_when_read_fails(self) -> None:
        path = self.root / "failure.bin"
        path.write_bytes(b"failure")
        captured_descriptor: list[int] = []

        def fail_read(descriptor: int, count: int) -> bytes:
            del count
            captured_descriptor.append(descriptor)
            raise OSError("synthetic read failure")

        with mock.patch("care4.safe_files.os.read", side_effect=fail_read):
            with self.assertRaises(OSError):
                self.read(path.name)
        self.assertEqual(len(captured_descriptor), 1)
        with self.assertRaises(OSError):
            os.fstat(captured_descriptor[0])

    def test_secure_directory_listing_rejects_a_symlinked_directory(self) -> None:
        schema_directory = self.root / "schemas"
        schema_directory.mkdir()
        (schema_directory / "one.schema.json").write_text("{}\n", encoding="utf-8")
        self.assertEqual(
            list_bounded_directory_names(
                trusted_root=self.root,
                relative_directory="schemas",
                purpose="Synthetic schema directory",
            ),
            ("one.schema.json",),
        )

        linked = self.root / "linked-schemas"
        try:
            linked.symlink_to(schema_directory.name, target_is_directory=True)
        except (NotImplementedError, OSError):
            self.skipTest("symlinks are unavailable on this platform")
        with self.assertRaises(SafeFileError):
            list_bounded_directory_names(
                trusted_root=self.root,
                relative_directory=linked.name,
                purpose="Synthetic schema directory",
            )

    def test_schema_catalog_and_ontology_loaders_reject_symlink_paths(self) -> None:
        target = self.root / "synthetic.json"
        target.write_text("{}\n", encoding="utf-8")
        schema_parent = self.root / "schemas"
        ontology_parent = self.root / "ontology"
        real_schemas = self.root / "real-schemas"
        real_schemas.mkdir()
        try:
            schema_parent.symlink_to(real_schemas.name, target_is_directory=True)
            (ontology_parent / "v1").mkdir(parents=True)
            catalog_path = ontology_parent / "v1" / "speech_presentation_variants.json"
            catalog_path.symlink_to(target)
            ontology_path = ontology_parent / "v1" / "scenario_ontology.json"
            ontology_path.symlink_to(target)
        except (NotImplementedError, OSError):
            self.skipTest("symlinks are unavailable on this platform")

        with override_settings(BASE_DIR=self.root):
            with self.assertRaises(StrictJsonError):
                validate_schema({}, "common")
            with mock.patch(
                "apps.simulations.services.SPEECH_PRESENTATION_CATALOG_PATH",
                catalog_path,
            ):
                with self.assertRaises(SyntheticSpeechUnavailableError):
                    load_speech_presentation_catalog()
            with self.assertRaises(ScenarioError):
                load_ontology()
