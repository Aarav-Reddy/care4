"""Provision OpenAI's pinned English tiny model exclusively for synthetic offline evaluation."""

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.pinned_voice_assets import install_assets, read_asset  # noqa: E402

ASSETS = Path(__file__).resolve().parents[1] / ".care4/voice-models/benchmark-whisper"
DIGEST = "d3dd57d32accea0b295c96e26691aa14d8822fac7d9d27d5dc00b4ca2826dd03"
PINS = {"tiny.en.pt": (75571315, DIGEST)}
URL = "https://openaipublic.azureedge.net/main/whisper/models/" + DIGEST + "/tiny.en.pt"


def verified_weights() -> bytes:
    return read_asset(ASSETS, PINS, "tiny.en.pt")


if __name__ == "__main__":
    install_assets(ASSETS, PINS, lambda _: URL)
    print("Verified the optional OpenAI Whisper tiny.en evaluation checkpoint.")
