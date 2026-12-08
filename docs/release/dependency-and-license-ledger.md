# Dependency and license ledger

## Private voice lab and synthetic evaluation

The synthetic benchmark can use SpeechBrain's ECAPA-TDNN model trained on VoxCeleb. The publisher lists it under Apache 2.0.
The optional installer pins revision `0f99f2d0ebe89ac095bcc5903c4dd8f72b367286` and verifies the 83,316,686-byte embedding checkpoint.
It fetches only that checkpoint. Care4's enrollment, fit, accent analysis and playback have no dependency on this evaluator.
The evaluator runs offline on fixed generated voices and compares cosine similarity across texts. [Published model and limitations](https://huggingface.co/speechbrain/spkrec-ecapa-voxceleb/tree/0f99f2d0ebe89ac095bcc5903c4dd8f72b367286)

Private pronunciation analysis uses the CommonAccent authors' English ECAPA weights under MIT. The pinned model revision is `14bebf44b7e7a34204d0acc2c897935945fb5c51`.
The local runtime uses SpeechBrain 1.0.3 and TorchAudio 2.8.0. Setup downloads the weights, label table, configuration and model card.
No demonstration recordings enter the installation. The authors' reported test accuracy concerns their own dataset. [Published model](https://huggingface.co/Jzuluaga/accent-id-commonaccent_ecapa) · [CommonAccent paper](https://arxiv.org/abs/2305.18283)

The integrated page adds MyShell OpenVoice V2 for private, speaker-conditioned conversion. The publisher lists its weights and code under MIT.
The model revision is `f36e7edfe1684461a8343844af60babc2efbb727`. The inference source revision is `74a1d147b17a8c3092dd5430504bd83ef6c7eb23`.
The installer checks the weights, configuration, license and five source files. The local worker loads the verified checkpoint using PyTorch's weights-only reader.
The separate runtime uses PyTorch 2.8.0, NumPy 2.2.6 and SciPy 1.15.3. No audio leaves the device for inference.
The page labels playback as synthetic. The evaluation uses public synthetic voices and fresh sentences. [Model card](https://huggingface.co/myshell-ai/OpenVoiceV2) · [Source and license](https://github.com/myshell-ai/OpenVoice/tree/74a1d147b17a8c3092dd5430504bd83ef6c7eb23)

The December 2026 lab uses the installed KittenTTS and Wav2Vec2 files identified below.
The separately launched Node.js worker runs the models on the same device.
Care4 fits a mixture of publisher presets and can change the pitch projection in a verified memory copy of KittenTTS.
The speaker's sampled audio enters Wav2Vec2 for prompt verification. Only derived settings enter KittenTTS.
The evaluation also uses the installed Kokoro-82M quantized model and its public Isabella preset.
The local model card declares Apache-2.0 and the local metadata identifies revision `1939ad2a8e416c0acfeecc08a694d14ef25f2231`.
The transfer script verifies all three fixture files against fixed hashes before use.
The lab distributes no model assets or recorded voices. Publisher declarations do not establish rights to a person's voice.

Build context: 2026-09-03  
Source index authorized for resolution: `https://pypi.org/simple` with files from `files.pythonhosted.org`.

This is an engineering inventory of the exact environment resolved during the bounded install phase, not legal advice, a source-code audit, a vulnerability scan, or proof of license compatibility. Package metadata may be incomplete or incorrect. The repository checker compares installed metadata and the committed lock/ledger; discrepancies block an unqualified release result.

The optional English interview demo uses two open-weight models and one shared public runtime. The Python lock covers the server environment.

| Asset | Publisher and terms | Local use |
|---|---|---|
| KittenTTS Nano 0.8 INT8, revision `84781d74e29ee25217551556398b42f80593a813` | KittenML lists Apache-2.0 in the model card. | The worker uses the model and one fixed stock preset. Personal audio never enters the model. |
| Wav2Vec2 Base 960h, Xenova Q4 ONNX revision `a19f851b3d42865797e410752b4c570c871e4825` | Meta declares Apache-2.0 for the base weights. Xenova identifies the conversion source. | The browser transcribes up to 12 seconds of mono English speech during each approved rehearsal turn. |
| ONNX Runtime Web 1.24.3 | Microsoft lists MIT. Bundled components retain their third-party terms. | Care4 extracts the WASM-only JavaScript bundle, its loader, and the CPU kernel from the verified npm archive. |

The optional setup uses no npm install scripts, Python SDK, hosted phonemizer, or analytics service. Care4 supplies a pronunciation list for the authored English dialogue. Model inference and audio playback run in the candidate's browser. Public files stay under `.care4/voice-models` until the operator removes them. The source archive omits this directory. The playback manifest pins five served files by size and SHA-256. The recognition manifest pins three Q4 parts and reuses the three runtime files. The offline setup also verifies npm's SHA-512 checksum. These checks establish file identity. KittenML provides limited information about training data. Meta identifies LibriSpeech as the source for the base recognition model.

[KittenML model card](https://huggingface.co/KittenML/kitten-tts-nano-0.8-int8/tree/84781d74e29ee25217551556398b42f80593a813) · [Microsoft release](https://github.com/microsoft/onnxruntime/releases/tag/v1.24.3) · [Browser deployment documentation](https://onnxruntime.ai/docs/tutorials/web/deploy.html) · [Local setup](../operations/local-voice.md)

The local recognition directory includes the Q4 model card, Meta model card, decoding vocabulary, input settings, model settings, and Apache license text. [Xenova conversion](https://huggingface.co/Xenova/wav2vec2-base-960h/commit/a19f851b3d42865797e410752b4c570c871e4825) · [Q4 file checksum](https://huggingface.co/Xenova/wav2vec2-base-960h/blob/main/onnx/model_q4.onnx) · [Meta model card and terms](https://huggingface.co/facebook/wav2vec2-base-960h) · [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0.txt)

Care4 is a repository-run application, not a wheel or PyPI distribution.
`requirements.in` and `requirements-dev.in` are the canonical direct dependency
sources; `requirements.lock.txt` is the canonical exact resolved environment.
`pyproject.toml` contains tool configuration only.

## 2026-09-04 bounded security update

The prior local evidence inventory recorded Django 5.2.16 and cryptography
46.0.7. This remediation changed exactly those two direct pins: Django to
5.2.17 and cryptography to 48.0.1. Comparing the prior inventory with the
current exact lock found no transitive-version change. This is local dependency
metadata evidence, not an independent vulnerability or compatibility audit.

## Direct dependency rationale

| Direct package | Exact resolved | Class | Rationale |
|---|---:|---|---|
| Django | 5.2.17 | Runtime | Server-rendered application, ORM/migrations, authentication, forms, CSRF, templates and test client; patched 5.2 LTS security release |
| cryptography | 48.0.1 | Runtime | AES-256-GCM envelopes, Ed25519 signatures and secure primitives; patched wheel release retained below 49 for Intel and Apple Silicon macOS support |
| jsonschema | 4.26.0 | Runtime | Closed versioned JSON Schema validation |
| argon2-cffi | 25.1.0 | Runtime | Django Argon2 password hashing |
| ruff | 0.16.0 | Development | Formatting and lint verification |
| mypy | 2.3.0 | Development | Static type checking |
| django-stubs | 5.2.9 | Development | Django typing support |
| coverage | 7.15.2 | Development | Test coverage measurement |
| bandit | 1.9.4 | Development | Python security lint |

## Exact resolved environment

License expressions below come from installed `License-Expression`, `License`, or license classifier metadata. “Metadata warning” means the installed distribution did not provide a PEP 639 expression and the scanner must preserve rather than conceal that uncertainty.

| Package | Version | Relationship / class | Declared license evidence | Network behavior | Data behavior | Review |
|---|---:|---|---|---|---|---|
| Django | 5.2.17 | Direct runtime | BSD-3-Clause expression | None required at runtime | Framework processes local application data | Acceptable metadata; source/legal review still required |
| cryptography | 48.0.1 | Direct runtime | Apache-2.0 OR BSD-3-Clause expression | None | Local cryptographic operations | Acceptable metadata; 48.0.1 is the patched wheel line and remains below the macOS x86_64 wheel removal in 49 |
| jsonschema | 4.26.0 | Direct runtime | MIT expression | None | Validates in-process structures | Acceptable metadata |
| argon2-cffi | 25.1.0 | Direct runtime | MIT expression | None | Password hashing wrapper | Acceptable metadata |
| ruff | 0.16.0 | Direct development | MIT expression | None during checks | Reads repository source | Acceptable metadata |
| mypy | 2.3.0 | Direct development | MIT expression | None during checks | Reads source/type metadata | Acceptable metadata |
| django-stubs | 5.2.9 | Direct development | MIT expression | None | Type metadata only | Acceptable metadata |
| coverage | 7.15.2 | Direct development | Apache-2.0 metadata | None | Local coverage data | Acceptable; expression metadata warning |
| bandit | 1.9.4 | Direct development | Apache-2.0 metadata | None | Reads source and reports findings | Acceptable; expression metadata warning |
| argon2-cffi-bindings | 25.1.0 | Transitive runtime | MIT expression | None | Native Argon2 binding | Acceptable metadata |
| asgiref | 3.12.1 | Transitive runtime | BSD-3-Clause / BSD classifier | None | Async/framework support | Acceptable; expression metadata warning |
| attrs | 26.1.0 | Transitive runtime | MIT expression | None | In-process data classes | Acceptable metadata |
| cffi | 2.1.0 | Transitive runtime | MIT-0 expression | None | Native FFI for cryptography/Argon2 | Acceptable metadata |
| jsonschema-specifications | 2025.9.1 | Transitive runtime | MIT expression | None | Local schema vocabulary | Acceptable metadata |
| pycparser | 3.0 | Transitive runtime | BSD-3-Clause expression | None | C parser dependency for CFFI | Acceptable metadata |
| referencing | 0.37.0 | Transitive runtime | MIT expression | None | Local schema references | Acceptable metadata |
| rpds-py | 2026.6.3 | Transitive runtime | MIT expression | None | Data structures for schema stack | Acceptable metadata |
| sqlparse | 0.5.5 | Transitive runtime | BSD classifier | None | SQL token support used by Django | Acceptable; expression metadata warning |
| typing_extensions | 4.16.0 | Transitive runtime/development | PSF-2.0 expression | None | Typing compatibility | Acceptable metadata |
| ast_serialize | 0.6.0 | Transitive development | MIT expression | None | Mypy support | Acceptable metadata |
| django-stubs-ext | 6.0.7 | Transitive development | MIT expression | None | Django typing support | Acceptable metadata |
| librt | 0.13.0 | Transitive development | MIT expression | None | Mypy runtime support | Acceptable metadata |
| mypy_extensions | 1.1.0 | Transitive development | MIT expression | None | Typing support | Acceptable metadata |
| pathspec | 1.1.1 | Transitive development | MPL-2.0 classifier | None | Path matching | Acceptable; expression metadata warning |
| PyYAML | 6.0.3 | Transitive development | MIT license metadata | None | Parses Bandit configuration; no application user data | Acceptable; expression metadata warning |
| Pygments | 2.20.0 | Transitive development | BSD-2-Clause expression | None | Terminal formatting | Acceptable metadata |
| markdown-it-py | 4.2.0 | Transitive development | MIT classifier | None | Terminal Markdown formatting | Acceptable; expression metadata warning |
| mdurl | 0.1.2 | Transitive development | MIT classifier | None | URL parsing for Markdown formatter | Acceptable; expression metadata warning |
| rich | 15.0.0 | Transitive development | MIT license metadata | None | Terminal formatting | Acceptable; expression metadata warning |
| stevedore | 5.9.0 | Transitive development | Apache-2.0 expression | None | Bandit plugin loading | Acceptable metadata |
| types-PyYAML | 6.0.12.20260724 | Transitive development | Apache-2.0 expression | None | Type declarations | Acceptable metadata |

`pip==24.3.1` is the virtual-environment installer present at bootstrap, not an application dependency. Its installed metadata reports MIT/classifier evidence; it must not be upgraded implicitly and is not used for runtime downloads.

## Governance

- Resolution/install is permitted only once through the named PyPI hosts, into `.venv/`, with no cache and noninteractive settings.
- Runtime command network is disabled; no package may download code/models/assets after bootstrap.
- Direct changes require necessity, provenance/maintenance/source/license/transitive review, pin/range update, exact lock regeneration under explicit authority, ledger/check update, data/network assessment, and full verification.
- Missing/ambiguous metadata is a warning requiring source/license-file review, never an invented license.
- GPL, AGPL, SSPL, research-only, non-commercial, unknown/incompatible terms, or an unreviewed asset block acceptance unless a safe approved alternative replaces them.
- A metadata checker is not a legal opinion or supply-chain attestation.
