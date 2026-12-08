"""Install the pinned public converter assets. The application never invokes this command."""

from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.pinned_voice_assets import install_assets, read_asset  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / ".care4/voice-models/openvoice-v2"
SOURCE = "https://raw.githubusercontent.com/myshell-ai/OpenVoice/74a1d147b17a8c3092dd5430504bd83ef6c7eb23/"
WEIGHTS = "https://huggingface.co/myshell-ai/OpenVoiceV2/resolve/f36e7edfe1684461a8343844af60babc2efbb727/converter/"
PINS = {
    "config.json": (838, "9dfff60350b8c63f2c664efd92a61b2516efb22671466960f0e5dfebd881fa47"),
    "checkpoint.pth": (
        131320490,
        "9652c27e92b6b2a91632590ac9962ef7ae2b712e5c5b7f4c34ec55ee2b37ab9e",
    ),
    "LICENSE": (1057, "bb3541f421e6273d3a3e3dd5bdba2bd3b79a3c2eadca65cde9c62c2467903ac0"),
    "openvoice/attentions.py": (
        16360,
        "6a392057838e6051afc8beed43c2d1279d75de8c8b600552e7232ad930b356c3",
    ),
    "openvoice/commons.py": (
        4956,
        "046943d265635c3d9c99195562e703564a26300981a7db5b87d4cd3fd180ae0d",
    ),
    "openvoice/models.py": (
        16801,
        "54f9e8284a0e9a89c75cb3163d2694cf34d90a5d05cfbcbf12ccd4f0b1ba2dc8",
    ),
    "openvoice/modules.py": (
        19010,
        "b2376049141934eb63bb4d905920c486a286bec65f0735b78ba52b2fb54564d0",
    ),
    "openvoice/transforms.py": (
        7253,
        "e6798989a0d75cbec45e7e24e3697e1c4886b3664c6a80a452645ef1d2a93f9c",
    ),
}


def verified_asset(name: str) -> bytes:
    return read_asset(ASSETS, PINS, name)


def install() -> None:
    def asset_url(name: str) -> str:
        return (WEIGHTS if name in {"config.json", "checkpoint.pth"} else SOURCE) + name

    install_assets(ASSETS, PINS, asset_url)
    print("Verified the OpenVoice V2 checkpoint, converter sources and license.")


if __name__ == "__main__":
    install()
