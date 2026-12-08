"""Provision the optional synthetic evaluation checkpoint. The app never imports it."""

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.pinned_voice_assets import install_assets, read_asset  # noqa: E402

ASSETS = Path(__file__).resolve().parents[1] / ".care4/voice-models/benchmark-ecapa-voxceleb"
URL = "https://huggingface.co/speechbrain/spkrec-ecapa-voxceleb/resolve/0f99f2d0ebe89ac095bcc5903c4dd8f72b367286/"
PINS = {
    "embedding_model.ckpt": (
        83316686,
        "0575cb64845e6b9a10db9bcb74d5ac32b326b8dc90352671d345e2ee3d0126a2",
    )
}


def verified_weights() -> bytes:
    return read_asset(ASSETS, PINS, "embedding_model.ckpt")


if __name__ == "__main__":
    install_assets(ASSETS, PINS, lambda name: URL + name)
    print("Verified the optional synthetic speaker evaluation checkpoint.")
