"""Extract the one public KittenTTS Nano 0.8 stock voice used by Care4."""

from __future__ import annotations

import hashlib
import io
import zipfile

ARCHIVE_HASH = "8aa7cee235abb0739cb51e6559685f65a4dacd95568833d05699b1633f519b3f"


def preset_from_archive(content: bytes) -> bytes:
    """Read a pinned publisher archive and return the stock little-endian float matrix."""
    if len(content) != 3_278_902 or hashlib.sha256(content).hexdigest() != ARCHIVE_HASH:
        raise ValueError("Unexpected voice archive")
    with zipfile.ZipFile(io.BytesIO(content)) as package:
        preset = package.read("expr-voice-2-m.npy")
    if not preset.startswith(b"\x93NUMPY\x01\x00"):
        raise ValueError("Unexpected voice matrix format")
    offset = 10 + int.from_bytes(preset[8:10], "little")
    data = preset[offset:]
    if len(data) != 400 * 256 * 4:
        raise ValueError("Unexpected voice matrix dimensions")
    return data
