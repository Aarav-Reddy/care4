"""Shared bounded verification and explicit provisioning for local voice models."""

from __future__ import annotations

import hashlib
import os
import tempfile
from collections.abc import Callable
from pathlib import Path

Pins = dict[str, tuple[int, str]]


def read_asset(root: Path, pins: Pins, name: str) -> bytes:
    import stat

    size, digest = pins[name]
    path = root / name
    if path != path.resolve():
        raise ValueError("Unexpected voice model asset path")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        metadata = os.fstat(handle.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size != size:
            raise ValueError("Unsupported voice model asset")
        data = handle.read(size + 1)
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("voice model asset verification failed")
    return data


def install_assets(root: Path, pins: Pins, asset_url: Callable[[str], str]) -> None:
    import urllib.request

    for name, (size, digest) in pins.items():
        dest = root / name
        if dest != dest.resolve():
            raise ValueError("Unexpected model destination")
        if dest.exists():
            read_asset(root, pins, name)
            continue
        dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        url = asset_url(name)
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as temp:
            part = Path(temp.name)
        try:
            # Both base URLs and all relative names are fixed publisher assets above.
            with urllib.request.urlopen(url, timeout=60) as src, part.open("wb") as out:  # noqa: S310
                if not src.geturl().startswith("https://"):
                    raise ValueError("Expected a secure model download")
                actual = hashlib.sha256()
                count = 0
                while chunk := src.read(1024 * 1024):
                    count += len(chunk)
                    if count > size:
                        raise ValueError("Unexpected download size")
                    actual.update(chunk)
                    out.write(chunk)
                if count != size or actual.hexdigest() != digest:
                    raise ValueError("Unexpected publisher asset")
            # Publish a completed file without replacing an existing concurrent installation.
            try:
                os.link(part, dest)
            except FileExistsError:
                read_asset(root, pins, name)
        finally:
            part.unlink(missing_ok=True)
