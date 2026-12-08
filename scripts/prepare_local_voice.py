"""Install verified public speech assets from files already in the local demo folder.

Run from the repository root with python -m scripts.prepare_local_voice.
"""

from __future__ import annotations

import base64
import hashlib
import io
import os
import secrets
import tarfile
from collections.abc import Iterator, Mapping
from contextlib import ExitStack, contextmanager, suppress

from care4.safe_files import (
    SafeFileMissingError,
    _directory_flags,
    _open_posix_directory,
    _relative_parts,
    read_bounded_regular_file,
)
from care4.voice_assets import ASSETS, MODEL_ROOT, RUNTIME_ROOT, RUNTIME_VERSION
from scripts._check_common import REPO_ROOT
from scripts.prepare_voice_preset import preset_from_archive

PACKAGE_PATH = f".care4/voice-models/setup-work/onnxruntime-web-{RUNTIME_VERSION}.tgz"
PACKAGE_SIZE = 30_848_838
PACKAGE_SHA512 = (
    "41dDq7fxtTm0XzGE7N0d6m8FcOY8EWtUA65GkOixJPB/G7DGzBmiDAnVVXHznRw9bgUZpb+4/1lQK/PNxGpbrQ=="
)


def read_local(path: str, size: int) -> bytes:
    return read_bounded_regular_file(
        trusted_root=REPO_ROOT,
        relative_path=path,
        maximum_bytes=size,
        purpose="Local speech setup",
        allow_empty=False,
    )


def check_asset(
    name: str, data: bytes, *, manifest: Mapping[str, tuple[str, int, str]] = ASSETS
) -> None:
    _, size, digest = manifest[name]
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Checksum mismatch for {name}")


def runtime_files(archive: bytes) -> dict[str, bytes]:
    if len(archive) != PACKAGE_SIZE or hashlib.sha512(archive).digest() != base64.b64decode(
        PACKAGE_SHA512
    ):
        raise ValueError("Incorrect ONNX Runtime Web archive")
    result = {}
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as package:
        for name, (path, size, _) in ASSETS.items():
            if not path.startswith(f"{RUNTIME_ROOT}/"):
                continue
            member = package.getmember(f"package/dist/{name}")
            if not member.isfile() or member.size != size:
                raise ValueError(f"Invalid runtime archive member {name}")
            handle = package.extractfile(member)
            if handle is None:
                raise ValueError(f"Missing runtime archive member {name}")
            with handle:
                result[name] = handle.read(size + 1)
            check_asset(name, result[name])
    return result


@contextmanager
def asset_parent(relative: str, *, create: bool = True) -> Iterator[tuple[int, str]]:
    """Open or create each bounded directory relative to its verified parent."""
    if os.name != "posix":
        raise OSError("Local voice installation requires POSIX directory handles")
    purpose = "Local speech setup"
    parts = _relative_parts(relative, purpose=purpose)
    with ExitStack() as handles:
        parent = _open_posix_directory(REPO_ROOT, purpose=purpose)
        handles.callback(os.close, parent)
        for component in parts[:-1]:
            try:
                child = os.open(component, _directory_flags(), dir_fd=parent)
            except FileNotFoundError:
                if not create:
                    raise
                with suppress(FileExistsError):
                    os.mkdir(component, mode=0o700, dir_fd=parent)
                child = os.open(component, _directory_flags(), dir_fd=parent)
            handles.callback(os.close, child)
            parent = child
        yield parent, parts[-1]


def publish(
    name: str, data: bytes, *, manifest: Mapping[str, tuple[str, int, str]] = ASSETS
) -> None:
    relative, size, _ = manifest[name]
    check_asset(name, data, manifest=manifest)
    try:
        existing = read_local(relative, size)
    except SafeFileMissingError:
        pass
    else:
        check_asset(name, existing, manifest=manifest)
        return
    with asset_parent(relative) as (parent, basename):
        staged = f".voice-{secrets.token_hex(16)}"
        descriptor = os.open(
            staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=parent
        )
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            # Publish a complete file. A concurrent install can only win the first link.
            with suppress(FileExistsError):
                os.link(
                    staged, basename, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False
                )
        finally:
            os.unlink(staged, dir_fd=parent)
    # Reopen from the repository to catch a changed parent and verify the winning file.
    check_asset(name, read_local(relative, size), manifest=manifest)


def main() -> int:
    try:
        path, size, _ = ASSETS["model.onnx"]
        check_asset("model.onnx", read_local(path, size))
        preset = preset_from_archive(read_local(f"{MODEL_ROOT}/voices.npz", 3_278_902))
        check_asset("preset.f32", preset)
        files = runtime_files(read_local(PACKAGE_PATH, PACKAGE_SIZE))
        for name, data in {**files, "preset.f32": preset}.items():
            publish(name, data)
    except (ValueError, OSError, KeyError, tarfile.TarError) as error:
        print(f"FAIL local voice preparation: {error}")
        return 1
    print("PASS local voice preparation: five public playback assets verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
