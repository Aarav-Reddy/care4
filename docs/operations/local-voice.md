# Local English voice

The interview demo can speak its authorized English dialogue with KittenTTS Nano 0.8 INT8.
The worker uses one stock voice and the pronunciation list for the published scenarios.
Text remains available throughout the interview.

## Play a turn

1. Open **Start Care4 Interview Demo NOW.command**. Use the loopback address in the launcher.
2. Sign in as the fictional C-201 candidate. Open **Sessions** and resume **Ordinary routine support**.
3. Expand **Optional non-identifying local synthetic speech**.
4. Choose **Local English voice model**. Clear **Use text only** and select **Play current synthetic turn**.
5. Listen for the simulation disclosure first. Use **Pause**, **Resume**, or **Stop** as needed.

The first Play loads about 37 MB from the local server. Internet access is unnecessary during the interview.
The model requires WebAssembly SIMD, module workers, browser audio output, and a loopback origin.
The browser creates temporary audio samples in memory.
A missing file, unsupported word, or browser error leaves the full dialogue available as text.
You can choose a compatible installed device voice.

## Prepare a fresh checkout on macOS

Use a clean, repository-local voice directory. The installed demo already has these files.
Run the following commands from the repository root during an authorized setup.
These downloads contain only public model and runtime files.

```sh
mkdir -p -m 700 .care4/voice-models/kitten-nano-0.8-int8 .care4/voice-models/setup-work
model_source=https://huggingface.co/KittenML/kitten-tts-nano-0.8-int8/resolve/84781d74e29ee25217551556398b42f80593a813
curl --disable --fail --location --proto '=https' --proto-redir '=https' --max-time 150 \
  --max-filesize 24369971 --remote-name-all --output-dir .care4/voice-models/kitten-nano-0.8-int8 \
  "$model_source/{kitten_tts_nano_v0_8.onnx,voices.npz,config.json,README.md}"
curl --disable --fail --proto '=https' --max-time 150 --max-filesize 30848838 \
  --output .care4/voice-models/setup-work/onnxruntime-web-1.24.3.tgz \
  https://registry.npmjs.org/onnxruntime-web/-/onnxruntime-web-1.24.3.tgz
.venv/bin/python -m scripts.prepare_local_voice
node scripts/smoke_local_voice.js
```

The runtime license and third-party notices accompany this installation.
For a fresh copy, save the release notices beside the runtime.
[MIT license](https://cdn.jsdelivr.net/gh/microsoft/onnxruntime@v1.24.3/LICENSE) · [Third-party notices](https://cdn.jsdelivr.net/gh/microsoft/onnxruntime@v1.24.3/ThirdPartyNotices.txt)

The preparation command checks the pinned npm archive and publisher voice archive.
It extracts only the fixed CPU runtime and stock preset. Existing files must match their pins.
The smoke test exercises the real worker and reports sample counts without writing audio.
The normal launcher never downloads assets. See the [dependency and license ledger](../release/dependency-and-license-ledger.md).

## Prepare local English dictation

First complete the KittenTTS and ONNX Runtime setup above.
The recognition worker shares the verified CPU runtime. Its separate Wav2Vec2 checkpoint uses the Q4 ONNX format.

Run these commands from the repository root during an authorized download.
Use a fresh recognition directory for the downloads.
For an existing installation, use the two offline verification commands at the end.

```sh
(
  set -e
  asr_dir=.care4/voice-models/wav2vec2-base-960h
  mkdir -m 700 "$asr_dir"
  asr_source=https://huggingface.co/Xenova/wav2vec2-base-960h/resolve/a19f851b3d42865797e410752b4c570c871e4825
  base_source=https://huggingface.co/facebook/wav2vec2-base-960h/resolve/22aad52d435eb6dbaf354bdad9b0da84ce7d6156
  curl --disable --fail --location --proto '=https' --proto-redir '=https' --max-time 180 \
    --max-filesize 89834049 --output "$asr_dir/model_q4.onnx" "$asr_source/onnx/model_q4.onnx"
  curl --disable --fail-early --fail --location --proto '=https' --proto-redir '=https' --max-time 45 \
    --max-filesize 262144 --remote-name-all --output-dir "$asr_dir" \
    "$asr_source/{README.md,config.json,preprocessor_config.json,vocab.json}"
  curl --disable --fail-early --fail --location --proto '=https' --proto-redir '=https' --max-time 45 \
    --max-filesize 65536 --output "$asr_dir/BASE-MODEL-CARD.md" "$base_source/README.md" \
    --output "$asr_dir/LICENSE" https://www.apache.org/licenses/LICENSE-2.0.txt
)
```

The installer checks the entire 89,834,049-byte checkpoint against SHA-256 `337db946188e4b3d0b4a2641dc30727a4792f70aeb1750f65a20fae471f9f217`.
It publishes three verified model parts of up to 32 MiB each. It checks existing parts on repeat runs.

```sh
.venv/bin/python -B -m scripts.prepare_local_asr
node scripts/smoke_local_asr.js
```

The second command generates two fictional phrases, transcribes them, and checks their words, including a negation.
It also checks silence rejection and audio buffer clearing.
Both models run locally. A physical microphone and speaker require a separate device check. [Q4 file and checksum](https://huggingface.co/Xenova/wav2vec2-base-960h/blob/main/onnx/model_q4.onnx) · [Xenova conversion revision](https://huggingface.co/Xenova/wav2vec2-base-960h/commit/a19f851b3d42865797e410752b4c570c871e4825) · [Meta base model](https://huggingface.co/facebook/wav2vec2-base-960h) · [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0.txt)

## Disable or remove the model

Select **Use text only** to stop playback. Use the organization speech control to disable speech for the tenant.
To remove only the model backend, stop the demo and move `.care4/voice-models` out of its configured location.
Restart the demo. The existing device voice remains available on supported browsers.
The public assets have no personal content, database records, retention schedule, or user export.
The operator controls backup and removal of the local public files.
