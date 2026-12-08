# Selected English pronunciation features in Care4

The listener reported that the examples did not sound like the requested accents.
All four sources used one Kitten voice. Only the pronunciations of selected words changed.
The player now labels the edits by sound and puts the stock voice first.
The geographic names in this report identify the original test targets. The recordings failed that listening check.
The [subsequent model-weight trial](voice-weight-adapter.md) uses two separate synthetic speakers with held-out reference recordings.

### Listening review correction

The review changed the player generator, its focused test, this report, the build manifest, and the generated local player.
It created, deleted, or renamed no persistent files. The source audio, model weights, and application data stayed unchanged.
The local inventory contains no published preset for the three requested English varieties.
The replacement comparison needs a suitable source voice and a new sentence recorded by the same source for reference.

| Check on the correction | Result |
|---|---|
| `node --test tests/js/voice-accent-sources.test.mjs tests/js/voice-accent-listening.test.mjs tests/js/voice-accent-transfer-render.test.mjs tests/js/voice_accent_transfer.test.mjs` | PASS, 11 tests. |
| `node --check scripts/present_voice_accent_transfer.mjs` | PASS. |
| `node scripts/present_voice_accent_transfer.mjs` | PASS. The original link opens the corrected player. A second run reproduced it. |
| `node scripts/verify_voice_listening_page.mjs --offline-chrome --accent` | PASS in the approved local browser. All 28 controls played with zero network requests. The initial sandbox launch failed. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/check_docs.py` | PASS. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/check_source_hygiene.py` | PASS with four unrelated root warnings. |
| `CARE4_DATA_ROOT=.care4/tmp/voice-model-audition-check PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/update_build_manifest.py --check` | PASS after moving the temporary test fixture outside the source inventory. |
| `git status --short`, `git diff --stat`, `git diff --check` | Source files were already untracked on main. Git reported no tracked diff. |

## Design

Each setting has six enrollment readings and two new English sentences. All settings use the same speaker preset, generator seed and speed.
Qwen uses two speech examples and a speaker vector from two or six readings. OpenVoice uses Care4's ordinary two-reading fit or its experimental six-reading fit.
The latter can reject enrollment readings and retry word errors. Both models receive the same captures.
The classifier uses its ordinary two-reading agreement rule and can abstain. Its Africa label cannot distinguish Nigerian from other African English varieties.
The stock source is a control. No source label or synthetic voice identifies a person's nationality or ethnicity.
[Exact input pronunciations](voice-accent-profile-protocol.json)

| Requested example | Selected edits in the synthetic source |
|---|---|
| Indian English | Retroflex stop tokens in words including “do” and “water”. A steady vowel in “open”. |
| Nigerian English | Steady vowel tokens in “open” and “today”. No postvocalic r in “warm” or “door”. |
| Hong Kong English | A stop onset in “the” and “that”. A voiceless final sound in “please”. |

These selective edits are design choices. One source cannot represent the regional variation within India, Nigeria, or Chinese English speech.
The source sets contain 32 distinct recordings. Each of the six regional test recordings differs from its matching stock recording.

CommonAccent assigned its United States reference group to all four source settings on both test sentences.
Whisper transcribed “Please bring the warm water” exactly for all four sources.
On the first sentence it wrote “who” and “or” for “do” and “door” on the Indian probe.
On the Nigerian and Hong Kong probes it wrote “dot” for “door”. The stock source had zero Whisper word errors.
Thus an error in a generated clone can already be present in the source transcription.

## Enrollment

The stock source passed both OpenVoice enrollment routes. The system used two of two and five of six submitted readings.
Neither route accepted the three edited sources. All 24 enrollment recordings met the audio checks.
For every edited source, Wav2Vec2 failed alignment on both required opening passages. The stock recordings passed both.
The six-reading route verified zero Indian, two Nigerian, and one Hong Kong input. Additional verified readings could not replace the two required readings.
These results concern the synthetic inputs. They cannot estimate rejection rates for people.
[Per-prompt alignments and transcripts](voice-accent-enrollment-diagnostic.json)

## New sentences

Qwen produced all 16 requested clips across the four settings. OpenVoice produced four stock clips.
The evaluation scored those 20 model outputs and eight reference recordings.

Across the three edited settings, Whisper recorded zero word errors in 33 words with two readings.
With six readings it recorded two errors in 33 words. Both errors occurred on the Indian setting.
Whisper transcribed “blue door” as “ludor”. Wav2Vec2 transcribed every word correctly at both enrollment sizes.
Both recognizers retained “not” in every regional Qwen output.

CommonAccent assigned the United States label to the stock, Nigerian and Hong Kong Qwen outputs at both enrollment sizes.
Both Indian Qwen settings exceeded the classifier’s six-second input limit on one sentence. Neither received a paired label.
The results provide no evidence of reliable geographic accent detection in this trial.
[Per-clip word errors, classifier results and audio digests](voice-accent-transfer-evaluation.json)

### Measuring whether a sound change transfers

Before scoring the regional settings, we specified an acoustic comparison that does not require geographic labels.
Each comparison uses two source recordings saying the same sentence, one with the edited pronunciation and one with stock pronunciation.
It also uses the two corresponding clones from one model and one enrollment size.
We compare the sum of the distances for the intended pairs with the sum after exchanging the labels.
A positive difference favors the intended pairing. A tie gives no evidence of transfer.
We retain the result for each pronunciation setting and each sentence.

We compare 12 mel-frequency cepstral coefficients. We exclude the energy coefficient and trim quiet frames at the start and end.
The analysis uses 25 ms frames, a 10 ms hop, and 30 mel bands from 60 to 7,600 Hz.
Dynamic time warping aligns the full sequences. This measures the spectrum over time and does not validate individual consonants, rhythm, or naturalness.

| Source setting | Intended acoustic pairing wins, Qwen two | Intended acoustic pairing wins, Qwen six |
|---|---:|---:|
| Indian probe | 2/2 | 2/2 |
| Nigerian probe | 2/2 | 1/2 |
| Hong Kong probe | 0/2 | 1/2 |

Both enrollment sizes favored the intended pairing in four of six cases. OpenVoice had no regional output to compare.
The difference can reflect other changes in the waveform, including pronunciation errors. It does not measure listener preference.
[All acoustic distances](voice-accent-pairing.json)

## Reproduction and files

The source renderer, enrollment diagnostic, model comparisons and player all operate on the local synthetic directory.
Use `.care4/voice-evaluation/accent-transfer/listen.html` to play the scored WAVs by sentence, source and model.
The offline player loads the adjacent WAV files. Keep the directory together when moving it.
The three-part `source-comparison.wav` plays the Indian, Nigerian and Hong Kong settings on the first sentence.
The three-part `qwen-six-comparison.wav` uses the same order for Qwen's second sentence, “Please bring the warm water.”
Single-model and multi-model comparison files list the source first, followed by available OpenVoice and Qwen versions in two-then-six order.

The trial adds the following source and test files.

- `scripts/benchmark_voice_accent_sources.mjs`, `tests/js/voice-accent-sources.test.mjs`
- `scripts/render_voice_accent_transfer.mjs`, `tests/js/voice-accent-transfer-render.test.mjs`
- `scripts/benchmark_voice_accent_transfer.mjs`, `tests/js/voice_accent_transfer.test.mjs`
- `scripts/diagnose_voice_accent_enrollment.mjs`, `docs/research/voice-accent-enrollment-diagnostic.json`
- `scripts/benchmark_accent_pairing.py`, `tests/test_voice_accent_pairing.py`
- `scripts/present_voice_accent_transfer.mjs`, `tests/js/voice-accent-listening.test.mjs`
- This report, the pronunciation protocol, the acoustic pairing results and the full word and classifier results.

The trial exposes the existing local Whisper decoder to the scorer through `scripts/benchmark_voice_whisper.mjs`.
The offline Chrome check gains an accent player option in `scripts/verify_voice_listening_page.mjs`.
The source inventory is `policies/build_manifest.v1.json`.
No files were renamed. The trial changes no signed-in behavior, public API, permissions, or database schema.
It uses no participant recordings, external inference, or new downloads. No migration is required.
The project was already untracked on branch `main`, apart from `AGENTS.md`. Nothing was staged or deployed.

| Command run locally | Result |
|---|---|
| `node scripts/benchmark_voice_accent_sources.mjs` | PASS. The eight stock files reproduced exactly. The complete manifest verifies 32 source WAVs. |
| `node scripts/diagnose_voice_accent_enrollment.mjs \| cmp - docs/research/voice-accent-enrollment-diagnostic.json` | PASS. The 24 prompt records reproduced byte for byte with shell pipeline failures enabled. |
| `node scripts/present_voice_accent_transfer.mjs --sources` | PASS. The source comparison lasts 8.5 seconds. |
| `node scripts/present_voice_accent_transfer.mjs` | PASS, 28 listening choices and eight case comparisons. |
| `node scripts/render_voice_accent_transfer.mjs indian qwen && node scripts/render_voice_accent_transfer.mjs nigerian qwen && node scripts/render_voice_accent_transfer.mjs hong-kong qwen && node scripts/render_voice_accent_transfer.mjs control qwen` | PASS. All Qwen outputs exist. |
| `node scripts/benchmark_voice_accent_transfer.mjs > docs/research/voice-accent-transfer-evaluation.json` | PASS. Both recognizers scored all 28 clips. |
| `node --test tests/js/voice-accent-sources.test.mjs tests/js/voice-accent-listening.test.mjs tests/js/voice-accent-transfer-render.test.mjs tests/js/voice_accent_transfer.test.mjs tests/js/voice-qwen-framing.test.mjs tests/js/voice_head_to_head.test.mjs` | PASS, 17 tests. |
| `node --test tests/js/voice-accent-sources.test.mjs tests/js/voice-accent-transfer-render.test.mjs tests/js/voice-accent-listening.test.mjs tests/js/voice_accent_classifier.test.mjs` | PASS, 10 tests. |
| `node scripts/verify_voice_listening_page.mjs --offline-chrome --accent` | Sandbox launch failed. PASS in the approved disposable local browser. All 28 recordings played with correct durations and zero external requests. |
| `PYTHONDONTWRITEBYTECODE=1 .care4/voice-models/reference-runtime/bin/python -B scripts/benchmark_accent_pairing.py > docs/research/voice-accent-pairing.json` | PASS, 12 scored and 12 unavailable comparisons. |
| `PYTHONDONTWRITEBYTECODE=1 .care4/voice-models/reference-runtime/bin/python -B -m unittest tests.test_voice_accent_pairing` | PASS, two tests. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m mypy --cache-dir=/dev/null scripts/benchmark_accent_pairing.py` | PASS. |

The following checks used `CARE4_DATA_ROOT=.care4/tmp/voice-model-audition-check` and `PYTHONDONTWRITEBYTECODE=1`.

| Command | Result |
|---|---|
| `.venv/bin/python -m unittest tests.test_verification_scripts` | PASS, 56 tests. |
| `.venv/bin/python scripts/update_build_manifest.py --check` | PASS. |
| `.venv/bin/python scripts/check_docs.py` | PASS. |
| `.venv/bin/python scripts/check_schemas.py` | PASS. |
| `.venv/bin/python scripts/check_forbidden_capabilities.py` | PASS. |
| `.venv/bin/python scripts/check_sensitive_data_policy.py` | PASS. |
| `.venv/bin/python scripts/check_source_hygiene.py` | PASS. The checker reported four unrelated top-level entries. |
| `.venv/bin/python scripts/check_source_archive.py check` | PASS. |
| `git status --short` and `git diff --stat` | The same top-level files and directories appeared as untracked. Git reported no tracked diff. |

The complete application test suite and a listener study with speakers of these varieties were not run.
