"""Install the 16-class English model from the authors. No audio examples are downloaded."""

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.pinned_voice_assets import install_assets, read_asset  # noqa: E402

ASSETS = Path(__file__).resolve().parents[1] / ".care4/voice-models/commonaccent"
URL = "https://huggingface.co/Jzuluaga/accent-id-commonaccent_ecapa/resolve/14bebf44b7e7a34204d0acc2c897935945fb5c51/"
PINS = {
    "README.md": (7890, "7b619321406c73fc419ac0679da1dbfff47ed9e0b9e55cac198fac8482a0f6c4"),
    "accent_encoder.txt": (297, "a74ac219335687eba66ba1a389a6e48cd83897c7efd4692f5fd36c3e04f4ef6c"),
    "hyperparams.yaml": (1816, "bc8c4171c8b9427dfbe8ab34b25f67289fdcdee94d16510833cc4869d5c4607d"),
    "classifier.ckpt": (13172, "146a2c6cb236e387b24972797ed9aebb3b54b09b33a072bee87eb3576bd88c01"),
    "embedding_model.ckpt": (
        83313275,
        "7ffa5ac9c0ec21fd6677fa8a39b3b045f182236f5c312a8edca385dfa79e7e3c",
    ),
    "normalizer_input.ckpt": (
        1163,
        "7f39c561f5e6e0030621263350a2c079cfcb675fb82b635402f57fdb7e1e21a5",
    ),
}


def verified_asset(name: str) -> bytes:
    return read_asset(ASSETS, PINS, name)


if __name__ == "__main__":
    install_assets(ASSETS, PINS, lambda name: URL + name)
    print("Verified the CommonAccent model, label table and documentation.")
