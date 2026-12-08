"""Exact public files for the optional loopback demo speech engine."""

MODEL_ROOT = ".care4/voice-models/kitten-nano-0.8-int8"
RUNTIME_ROOT = ".care4/voice-models/onnxruntime-web"
MODEL_REVISION = "84781d74e29ee25217551556398b42f80593a813"
RUNTIME_VERSION = "1.24.3"

# URL basename -> (repository-relative path, exact byte count, SHA-256).
ASSETS: dict[str, tuple[str, int, str]] = {
    "model.onnx": (
        f"{MODEL_ROOT}/kitten_tts_nano_v0_8.onnx",
        24_369_971,
        "f7b0afcbee92870b32b8e0276d855b954dc25470c9f051b376ac7eee537c76fc",
    ),
    "preset.f32": (
        f"{MODEL_ROOT}/preset.f32",
        409_600,
        "5e0b649453ac74ca91dfc6730fb318567fc34a24bca9e910cdb39f07e611a83f",
    ),
    "ort.wasm.min.mjs": (
        f"{RUNTIME_ROOT}/ort.wasm.min.mjs",
        49_997,
        "d5a6d7bc8ee587648fb3742dde8c0094d17cbd3822a68bbec8ddfcd4f2adb88e",
    ),
    "ort-wasm-simd-threaded.mjs": (
        f"{RUNTIME_ROOT}/ort-wasm-simd-threaded.mjs",
        24_274,
        "5687566b1bc1c8cf628d76c2ddb16b2a3b81a7997273d4666564880495088e57",
    ),
    "ort-wasm-simd-threaded.wasm": (
        f"{RUNTIME_ROOT}/ort-wasm-simd-threaded.wasm",
        12_361_745,
        "be0e129949062ad50290ef94683fac8be5bb6156f709e030b7a5f1661a2f6c17",
    ),
}
