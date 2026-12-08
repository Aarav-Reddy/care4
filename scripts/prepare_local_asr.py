"""Verify and split the public Wav2Vec2 checkpoint for bounded offline serving."""

from __future__ import annotations

import hashlib
import os
import stat

from care4.asr_assets import MODEL_DIGEST, MODEL_ROOT, MODEL_SIZE, PARTS
from scripts.prepare_local_voice import asset_parent, check_asset, publish


def prepare() -> None:
    with asset_parent(f"{MODEL_ROOT}/model_q4.onnx", create=False) as (parent, name):
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(name, flags, dir_fd=parent), "rb") as source:
            metadata = os.fstat(source.fileno())
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_size != MODEL_SIZE:
                raise ValueError("Unexpected speech recognition model file")
            digest = hashlib.sha256()
            for part, (_, size, _) in PARTS.items():
                data = source.read(size)
                check_asset(part, data, manifest=PARTS)
                digest.update(data)
            if source.read(1) or digest.hexdigest() != MODEL_DIGEST:
                raise ValueError("Unexpected speech recognition model checksum")
            source.seek(0)
            for part, (_, size, _) in PARTS.items():
                publish(part, source.read(size), manifest=PARTS)


if __name__ == "__main__":
    try:
        prepare()
    except (OSError, ValueError) as error:
        raise SystemExit(f"FAIL local speech recognition preparation: {error}") from error
    print("PASS local speech recognition preparation: three model parts verified")
