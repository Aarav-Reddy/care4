"""Refresh reproducible Care4 build-manifest evidence from repository state."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import sys
import tempfile
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING or __package__:
    from scripts._check_common import (
        REPO_ROOT,
        CheckInputError,
        JsonValue,
        assert_no_symlink,
        read_bytes,
        require_mapping,
        selected_data_root,
        sha256_hex,
        strict_json_load,
    )
    from scripts.check_source_archive import (
        MAX_ARCHIVE_FILES,
        MAX_ARCHIVE_UNCOMPRESSED_BYTES,
        MAX_DIRECTORY_ENTRIES,
        SourceArchiveError,
        SourceArchiveMember,
        validate_member_names,
    )
    from scripts.check_source_hygiene import (
        EXCLUDED_CACHE_NAMES,
        MAX_SOURCE_FILE_BYTES,
        SOURCE_DIRECTORIES,
        SOURCE_ROOT_FILES,
        TEXT_NAMES,
        TEXT_SUFFIXES,
    )
else:
    from _check_common import (
        REPO_ROOT,
        CheckInputError,
        JsonValue,
        assert_no_symlink,
        read_bytes,
        require_mapping,
        selected_data_root,
        sha256_hex,
        strict_json_load,
    )
    from check_source_archive import (
        MAX_ARCHIVE_FILES,
        MAX_ARCHIVE_UNCOMPRESSED_BYTES,
        MAX_DIRECTORY_ENTRIES,
        SourceArchiveError,
        SourceArchiveMember,
        validate_member_names,
    )
    from check_source_hygiene import (
        EXCLUDED_CACHE_NAMES,
        MAX_SOURCE_FILE_BYTES,
        SOURCE_DIRECTORIES,
        SOURCE_ROOT_FILES,
        TEXT_NAMES,
        TEXT_SUFFIXES,
    )

MANIFEST_PATH = REPO_ROOT / "policies/build_manifest.v1.json"
REPORT_PATH = selected_data_root() / "reports" / "verification-latest.json"
REPORT_LABEL = REPORT_PATH.relative_to(REPO_ROOT).as_posix()
ROOT_AGENTS_PATH = REPO_ROOT / "AGENTS.md"
TEMP_ROOT = REPO_ROOT / ".care4/tmp"
SCHEMA_ROOT = REPO_ROOT / "schemas/v1"
ONTOLOGY_PATH = REPO_ROOT / "ontology/v1/scenario_ontology.json"
RUBRIC_PATH = REPO_ROOT / "ontology/v1/rubric.json"
SPEECH_PRESENTATION_CATALOG_PATH = REPO_ROOT / "ontology/v1/speech_presentation_variants.json"
SPEECH_PRESENTATION_SAFETY_POLICY_PATH = REPO_ROOT / "policies/speech-presentation-safety.v1.json"
CAPABILITY_PATH = REPO_ROOT / "policies/capabilities.v1.json"
RUNTIME_SUPPORT_POLICY_PATH = REPO_ROOT / "policies/runtime-support.v1.json"
LOCK_PATH = REPO_ROOT / "requirements.lock.txt"
MAX_ARTIFACT_BYTES = 8 * 1024 * 1024
VERIFICATION_STATUSES = frozenset(
    {"PASS", "FAIL", "SKIPPED", "UNAVAILABLE", "TIMED_OUT", "NOT_RUN"}
)
SELF_REFERENTIAL_CHECK_SUFFIX = "scripts/check_schemas.py"
SOURCE_TREE_FINGERPRINT_ALGORITHM = "CARE4_SOURCE_TREE_SHA256_V1"
SOURCE_TREE_FINGERPRINT_SCOPE = "DISTRIBUTABLE_SOURCE_ALLOWLIST_EXCLUDING_MANIFEST"
SOURCE_TREE_EXCLUDED_PATHS = frozenset({"policies/build_manifest.v1.json"})


def _digest(path: Path) -> str:
    return sha256_hex(read_bytes(path, maximum_bytes=MAX_ARTIFACT_BYTES))


def _schema_digests() -> list[dict[str, JsonValue]]:
    files = sorted(SCHEMA_ROOT.glob("*.schema.json"), key=lambda path: path.name)
    return [
        {
            "path": path.relative_to(REPO_ROOT).as_posix(),
            "sha256": _digest(path),
        }
        for path in files
    ]


def _source_tree_digest(members: Iterable[SourceArchiveMember]) -> str:
    """Hash stable source names and contents with an explicit domain separator."""

    digest = hashlib.sha256(usedforsecurity=True)
    digest.update(f"{SOURCE_TREE_FINGERPRINT_ALGORITHM}\n".encode("ascii"))
    for member in sorted(members, key=lambda item: item.name):
        encoded_name = member.name.encode("utf-8", errors="strict")
        digest.update(len(encoded_name).to_bytes(4, "big"))
        digest.update(encoded_name)
        digest.update(len(member.content).to_bytes(8, "big"))
        digest.update(hashlib.sha256(member.content, usedforsecurity=True).digest())
    return digest.hexdigest()


def _source_tree_members() -> tuple[SourceArchiveMember, ...]:
    """Read bounded allowlisted source without traversing runtime cache directories."""

    pending = [REPO_ROOT / name for name in sorted(SOURCE_DIRECTORIES, reverse=True)]
    paths = [REPO_ROOT / name for name in sorted(SOURCE_ROOT_FILES)]
    directory_count = 0
    while pending:
        directory = pending.pop()
        directory_count += 1
        if directory_count > MAX_ARCHIVE_FILES:
            raise CheckInputError("the source-tree fingerprint has too many directories")
        try:
            metadata = directory.lstat()
        except OSError as exc:
            raise CheckInputError("an allowlisted source directory is unavailable") from exc
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
            raise CheckInputError("an allowlisted source directory is unsafe")
        children: list[Path] = []
        try:
            with os.scandir(directory) as entries:
                for index, entry in enumerate(entries):
                    if index >= MAX_DIRECTORY_ENTRIES:
                        raise CheckInputError(
                            "an allowlisted source directory exceeds its entry limit"
                        )
                    children.append(Path(entry.path))
        except OSError as exc:
            raise CheckInputError("an allowlisted source directory cannot be inspected") from exc
        for child in sorted(children, key=lambda item: item.name, reverse=True):
            try:
                child_metadata = child.lstat()
            except OSError as exc:
                raise CheckInputError("an allowlisted source path cannot be inspected") from exc
            if stat.S_ISLNK(child_metadata.st_mode):
                raise CheckInputError("an allowlisted source path is a symlink")
            if stat.S_ISDIR(child_metadata.st_mode):
                if child.name not in EXCLUDED_CACHE_NAMES:
                    pending.append(child)
                continue
            if not stat.S_ISREG(child_metadata.st_mode):
                raise CheckInputError("an allowlisted source path is not a regular file")
            paths.append(child)

    members: list[SourceArchiveMember] = []
    total_bytes = 0
    for path in sorted(paths, key=lambda item: item.relative_to(REPO_ROOT).as_posix()):
        relative = path.relative_to(REPO_ROOT).as_posix()
        if path.suffix.casefold() not in TEXT_SUFFIXES and path.name not in TEXT_NAMES:
            raise CheckInputError("an allowlisted source path has an unsupported file type")
        try:
            initial_metadata = path.lstat()
        except OSError as exc:
            raise CheckInputError("an allowlisted source file is unavailable") from exc
        if stat.S_ISLNK(initial_metadata.st_mode) or not stat.S_ISREG(initial_metadata.st_mode):
            raise CheckInputError("an allowlisted source file is unsafe")
        content = read_bytes(path, maximum_bytes=MAX_SOURCE_FILE_BYTES)
        try:
            final_metadata = path.lstat()
        except OSError as exc:
            raise CheckInputError("an allowlisted source file changed while read") from exc
        initial_identity = (
            initial_metadata.st_dev,
            initial_metadata.st_ino,
            initial_metadata.st_mode,
            initial_metadata.st_size,
            initial_metadata.st_mtime_ns,
            initial_metadata.st_ctime_ns,
        )
        final_identity = (
            final_metadata.st_dev,
            final_metadata.st_ino,
            final_metadata.st_mode,
            final_metadata.st_size,
            final_metadata.st_mtime_ns,
            final_metadata.st_ctime_ns,
        )
        if initial_identity != final_identity:
            raise CheckInputError("an allowlisted source file changed while read")
        total_bytes += len(content)
        if len(members) >= MAX_ARCHIVE_FILES or total_bytes > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
            raise CheckInputError("the source-tree fingerprint exceeds its bounded inventory")
        members.append(
            SourceArchiveMember(
                name=relative,
                content=content,
                source_mode=stat.S_IMODE(final_metadata.st_mode),
            )
        )
    try:
        validate_member_names(member.name for member in members)
    except SourceArchiveError as exc:
        raise CheckInputError("the source-tree fingerprint contains an unsafe path") from exc
    return tuple(members)


def _source_tree_fingerprint() -> dict[str, JsonValue]:
    """Fingerprint the bounded source allowlist without hashing the manifest itself."""

    inventory = _source_tree_members()
    members = tuple(member for member in inventory if member.name not in SOURCE_TREE_EXCLUDED_PATHS)
    if len(members) != len(inventory) - len(SOURCE_TREE_EXCLUDED_PATHS):
        raise CheckInputError("source-tree fingerprint manifest exclusion is unavailable")
    return {
        "algorithm": SOURCE_TREE_FINGERPRINT_ALGORITHM,
        "scope": SOURCE_TREE_FINGERPRINT_SCOPE,
        "excluded_paths": cast(JsonValue, sorted(SOURCE_TREE_EXCLUDED_PATHS)),
        "file_count": len(members),
        "uncompressed_bytes": sum(len(member.content) for member in members),
        "sha256": _source_tree_digest(members),
    }


def _migration_names() -> list[str]:
    names: list[str] = []
    for path in sorted(
        (REPO_ROOT / "apps").glob("*/migrations/[0-9][0-9][0-9][0-9]_*.py"),
        key=lambda item: item.as_posix(),
    ):
        assert_no_symlink(path)
        names.append(f"{path.parents[1].name}.{path.stem}")
    return names


def _is_self_referential_result(value: JsonValue) -> bool:
    if not isinstance(value, dict):
        return False
    command = value.get("command")
    return isinstance(command, str) and command.endswith(SELF_REFERENTIAL_CHECK_SUFFIX)


def _verification_results() -> list[dict[str, JsonValue]] | None:
    if REPORT_PATH.is_symlink():
        raise CheckInputError("latest verification report must not be a symlink")
    if not REPORT_PATH.exists():
        return None
    report = require_mapping(
        strict_json_load(REPORT_PATH, maximum_bytes=4 * 1024 * 1024),
        context=REPORT_LABEL,
    )
    commands = report.get("commands")
    if not isinstance(commands, list):
        raise CheckInputError("verification report commands must be an array")
    if not commands or len(commands) > 128:
        raise CheckInputError("verification report must contain between 1 and 128 commands")
    results: list[dict[str, JsonValue]] = []
    for index, value in enumerate(commands):
        if not isinstance(value, dict):
            raise CheckInputError(f"verification report command {index} must be an object")
        command = value.get("command")
        status = value.get("status")
        if not isinstance(command, str) or not command or len(command) > 1_000:
            raise CheckInputError(f"verification report command {index} has an invalid command")
        if not isinstance(status, str) or status not in VERIFICATION_STATUSES:
            raise CheckInputError(f"verification report command {index} has an invalid status")
        if command.endswith(SELF_REFERENTIAL_CHECK_SUFFIX):
            # The schema checker validates this manifest. Recording its own result
            # would make the report and manifest recursively invalidate one another.
            continue
        results.append({"command": command, "status": status})
    return results


def refresh_manifest() -> dict[str, JsonValue]:
    manifest = require_mapping(
        strict_json_load(MANIFEST_PATH),
        context="policies/build_manifest.v1.json",
    )
    if manifest.get("root_agents_sha256") != _digest(ROOT_AGENTS_PATH):
        raise CheckInputError(
            "AGENTS.md differs from the root_agents_sha256 recorded before work; "
            "refusing to refresh the build manifest"
        )
    manifest["dependency_lock_sha256"] = _digest(LOCK_PATH)
    manifest["schema_digests"] = cast(JsonValue, _schema_digests())
    manifest["ontology_sha256"] = _digest(ONTOLOGY_PATH)
    manifest["rubric_sha256"] = _digest(RUBRIC_PATH)
    manifest["capability_manifest_sha256"] = _digest(CAPABILITY_PATH)
    manifest["runtime_support_policy_sha256"] = _digest(RUNTIME_SUPPORT_POLICY_PATH)
    manifest["speech_presentation_catalog_sha256"] = _digest(SPEECH_PRESENTATION_CATALOG_PATH)
    manifest["speech_presentation_safety_policy_sha256"] = _digest(
        SPEECH_PRESENTATION_SAFETY_POLICY_PATH
    )
    manifest["source_tree_fingerprint"] = cast(JsonValue, _source_tree_fingerprint())
    manifest["migrations"] = cast(JsonValue, _migration_names())
    results = _verification_results()
    if results is not None:
        manifest["verification_results"] = cast(JsonValue, results)
        if all(result["status"] == "PASS" for result in results):
            limitations = manifest.get("known_limitations")
            if isinstance(limitations, list):
                manifest["known_limitations"] = [
                    item
                    for item in limitations
                    if item != "The verification result set must be refreshed after the complete "
                    "final repository verification run."
                ]
    else:
        # Archive/bootstrap checkouts may not have a local verification report
        # yet. Still remove the historical self-reference so check mode is
        # deterministic and does not preserve a recursively stale contract.
        existing_results = manifest.get("verification_results")
        if isinstance(existing_results, list):
            manifest["verification_results"] = cast(
                JsonValue,
                [item for item in existing_results if not _is_self_referential_result(item)],
            )
    return manifest


def _atomic_write(manifest: dict[str, JsonValue]) -> None:
    TEMP_ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        TEMP_ROOT.chmod(0o700)
    content = (
        json.dumps(manifest, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix="build-manifest-",
        suffix=".json",
        dir=TEMP_ROOT,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, MANIFEST_PATH)
    except Exception:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise


def main(argv: Sequence[str] = ()) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify freshness without writing the manifest or creating a temp directory.",
    )
    arguments = parser.parse_args(list(argv))
    try:
        refreshed = refresh_manifest()
        if arguments.check:
            current = require_mapping(
                strict_json_load(MANIFEST_PATH),
                context="policies/build_manifest.v1.json",
            )
            if current != refreshed:
                print("FAIL build manifest is stale; run update_build_manifest.py")
                return 1
        else:
            _atomic_write(refreshed)
    except CheckInputError as exc:
        print(f"FAIL build manifest refresh: {exc}")
        return 1
    if arguments.check:
        print("PASS build manifest is current; no files were written")
    else:
        print("PASS build manifest refreshed from repository evidence")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
