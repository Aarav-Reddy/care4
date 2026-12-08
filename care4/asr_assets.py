"""Pinned public assets for local English speech recognition in the rehearsal."""

from care4.voice_assets import ASSETS as TTS_ASSETS

MODEL_ROOT = ".care4/voice-models/wav2vec2-base-960h"
MODEL_REVISION = "a19f851b3d42865797e410752b4c570c871e4825"
MODEL_SIZE = 89_834_049
MODEL_DIGEST = "337db946188e4b3d0b4a2641dc30727a4792f70aeb1750f65a20fae471f9f217"
PARTS: dict[str, tuple[str, int, str]] = {
    "model-1.bin": (
        f"{MODEL_ROOT}/q4-model-1.bin",
        33_554_432,
        "cbc4c9f005764c710bace0fcad0f3eb7b83fd9329e68e8375e9047d669bc07f6",
    ),
    "model-2.bin": (
        f"{MODEL_ROOT}/q4-model-2.bin",
        33_554_432,
        "4f78cd1560f6705824e99de105cfa561da49ef88f26accf2edf50db290c084dd",
    ),
    "model-3.bin": (
        f"{MODEL_ROOT}/q4-model-3.bin",
        22_725_185,
        "0861566aa5febebe52bc008593eb007de42afe8c7410032e745e825921ba7659",
    ),
}
ASSETS = {**PARTS, **{name: file for name, file in TTS_ASSETS.items() if name.startswith("ort")}}
