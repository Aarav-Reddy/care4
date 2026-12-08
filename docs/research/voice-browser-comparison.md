# Comparing two and six readings on new sentences

## What the experiment tests

Can Care4 produce more recognizable speech on a sentence the speaker never read, while preserving the words?
Each synthetic speaker recorded six prompts. The two-reading and six-reading systems shared the first two recordings.
The test passed the enrollment audio through Care4's production microphone processor, from a simulated 48 kHz input to 16 kHz mono.
Held-out sentences were distinct from enrollment. Each clone competed against other voices saying different sentences.
The frozen SpeechBrain model ranked those voices. A tie for first counted as a miss.
[Test protocol and planned cases](voice-browser-trial-protocol.json)

## Model changes under test

Care4 first generates speech for the enrollment text and compares its sound with the source recording.
The converter tries a small change to its speaker vector, then measures the result in OpenVoice's own reference encoder.
Alternate readings estimate the correction. The remaining readings decide whether to keep it before the model speaks a new sentence.
An accepted correction changes the private projection for 6,144 convolution biases. The original publisher weights remain available.
The independent speaker evaluator takes no part in this process.

A separate check compares the typed sentence with local recognition of the generated audio.
If the first rendition contains a recognized error, the model can render the sentence once more using the same enrolled voice at a slower rate.
It keeps the second rendition only if the word comparison improves without increasing edits involving a negative word.
The check applies to recordings up to 12 seconds long. Wav2Vec2 also scores the test words, so those word counts are not independent listening judgments.

## Historical panel

Three synthetic voices each produced four sentences. The two-reading baseline again ranked first in nine of 12 cross-text comparisons.
The prior six-reading model ranked first in eight. With both changes, six readings ranked first in nine.
The candidate's mean margin over the nearest wrong voice was 0.196, compared with 0.147 for two readings and 0.155 for the prior six.
All three extended fits accepted five recordings and applied the private correction.
The recognizer counted eight word edits across 78 words in each baseline and six in the candidate. It retained the tested negation.
With the slower-rendition check alone, six readings ranked first in nine cases and made seven word edits.
[Slower-rendition experiment](voice-word-repair-browser-evaluation.json)

## Four voices on new sentences

All three methods ranked the correct voice first on all 16 trials. Two readings therefore reached the maximum possible count.
The combined candidate failed the original requirement to exceed that count.

| Measure | Two readings | Prior six | Six with calibration and word check |
|---|---:|---:|---:|
| Correct voice, reference speaking different text | 16/16 | 16/16 | 16/16 |
| Mean cosine to intended voice on different text | 0.368 | 0.377 | 0.404 |
| Mean margin over closest competing voice | 0.133 | 0.143 | 0.178 |
| Recognizer word errors across 92 words | 13 | 11 | 8 |
| Recognizer deletions or insertions | 0 | 0 | 0 |
| Lost negations | 0 | 0 | 0 |

All eight candidate errors were substitutions. One transcript spelled “pills” as “pils” in “Never give me two pills.”
The product check and the benchmark both use Wav2Vec2. The spelling failed the per-item requirement. The audio has no independent human judgment.
[All 28 cases, including individual transcripts](voice-browser-trial-evaluation.json)

## Direct preference between the two renditions

After the first panel reached its ranking ceiling, we registered a separate test on unused sentences.
The voices, phase of model fitting, text, scoring rules and thresholds were fixed before scoring those clips.
The evaluator compared each clone with three recordings of its intended speaker saying different sentences.
Both competing clones said the same new sentence. A higher cosine indicates more similarity in the independent evaluator's representation.

| Measure on four voices and four sentences | Two readings | Experimental six readings |
|---|---:|---:|
| Mean similarity to the intended voice on other text | 0.309 | 0.360 |
| Mean margin over the closest competing voice | 0.046 | 0.074 |
| Intended voice ranked first of four | 13/16 | 12/16 |
| Recognizer word errors across 96 words | 6 | 2 |
| Recognizer word deletions | 1 | 0 |
| Lost negations | 0 | 0 |

The six-reading clone came closer to its intended reference on **14 of 16** paired clips. Mean gain was 0.0516 and median gain was 0.0339.
The mean increased for each of the four synthetic speakers. The recognizer made two substitutions in the experimental speech.
One clip explains the failed ranking condition. On “Do not open that blue door,” similarity to its target rose from 0.378 to 0.394.
Similarity to a competing voice rose from 0.357 to 0.432, enough to change the ranking.
This experiment supports a private listening trial. It failed the declared requirement for replacing the default model.
Human listeners have not rated these voices. [Paired results](voice-paired-preference-evaluation.json) · [Registered decision rules](voice-paired-preference-protocol.json)

### Independent word check

OpenAI's frozen Whisper tiny.en transcribed the generated clips after all model choices. It received no expected sentence or preceding audio.

| Panel | Synthetic source | Two readings | Prior six | Experimental six |
|---|---:|---:|---:|---:|
| Historical, errors across 78 words | 2 | 5 | 5 | 4 |
| New sentences, errors across 92 words | 3 | 7 | 6 | 4 |
| Paired test, errors across 96 words | 2 | 0 | — | 0 |

Whisper recovered every word in both arms on the paired test. Across all 160 clips, it recorded only substitutions.
It retained every tested negation, including “Never give me two pills.” The original Wav2Vec2 decision rule remains in the record.
[Raw transcripts and edits](voice-whisper-independent-evaluation.json) · [OpenAI Whisper](https://github.com/openai/whisper)

### Vowel resonance trial

We also tested a filter that shifts vowel resonances after synthesis. It applied a correction for two of three synthetic voices.
Across twelve clips, it increased similarity to the intended speaker on eight. The other four stayed equal.
Its mean margin over competing voices fell by 0.0026. Correct first-place matches stayed at ten, compared with eleven for two readings.
The recognizer still counted one error across 72 words. The filter failed the registered test and remains an offline experiment.
[Full filter results](voice-formant-confirmation-evaluation.json)

## Second cloning model

We registered a separate Qwen3-TTS 0.6B Base trial before producing any Qwen clips.
Both Qwen fits use the first recording as the same speech example. The proposed comparison changes which recordings contribute to the speaker vector.
The initial installation stopped when the disk filled. A later study cleared temporary files and installed both verified Qwen checkpoints in compact form.
It generated new speech and compared it with these OpenVoice clips using the same references and independent word check.
The signed-in private audition still uses OpenVoice. The Qwen comparison has a separate offline listening page.
[Head-to-head study](voice-qwen-head-to-head.md) · [Registered comparison](voice-qwen-trial-protocol.json)

## Listening files

Each comparison plays a reference followed by two clones speaking the same new sentence.
The listening files use a constant gain for each clip to match the level of active speech.
The speaker model and word recognizer score the original waveforms.
The two paired-panel examples use the first sentence, “My left hand needs a warm towel,” and the first two speakers in the fixed order.
The first speaker's different-text similarity rose from 0.332 to 0.368. The reference and both synthesized clips last 10.08 seconds together, including the gaps.
The additional diagnostic file plays “Do not open that blue door.” We selected this case after scoring because its voice ranking fell. Both transcripts matched the sentence.
The listening file paths are in the [paired results](voice-paired-preference-evaluation.json).

## Private audition in Care4

The regular six-reading fit remains the default. This command enables the experimental comparison on the local server.

```sh
CARE4_VOICE_MODEL_TRIAL=1 .venv/bin/python scripts/care4.py run
```

Sign in, open **My voice**, select synthesis and six readings, and opt into the comparison and its experimental six-reading voice.
Read the six prompts. Enter a new sentence once. The page can play the two-reading and six-reading renditions separately.
Both use the same browser, recorded prompts, sentence and session. The two-reading model receives only the first two prompts.
Each available fit is identified. Editing the sentence clears the old comparison. Withdrawing clears the session.
The local trial requires both the server switch and the speaker's choice. Starting the server without the switch disables experimental enrollment.
In the signed-in Chrome test, six separate microphone recordings produced five usable readings.
One request generated two distinct 24 kHz renditions of “Bring the green blanket tomorrow.” Both played.
All microphone tracks ended. The page made no external requests. The withdrawal request succeeded.
[Operating guide](../operations/self-voice-lab.md)

## Delivery record

The work used public synthetic voices. Model fitting and comparison playback run locally after speaker consent.
No customer recordings were used to tune shared weights. The study stored only generated speech and its evaluation records.
There is no database migration. The trial is disabled when the server starts without its environment switch.
An ordinary comparison uses the existing fits. The signed-in speaker can stop playback or withdraw from either comparison.

### Files changed in this task

**Created**

- Model and listening helpers under `scripts/`: `voice_word_repair.mjs` and `voice_listening_comparison.mjs`.
- Experiments under `scripts/`: `benchmark_voice_browser_fixtures.mjs`, `benchmark_voice_browser_trial.mjs`, `benchmark_voice_paired_review.mjs`, `benchmark_voice_formant_warp.py`, and `benchmark_voice_warp_review.mjs`.
- Native tests under `tests/`: `test_voice_inverse_condition.py` and `test_voice_formant_warp.py`.
- Tests under `tests/js/`: `voice-inverse-calibration.test.js`, `voice-listening-comparison.test.js`, `voice-paired-profiles.test.js`, `voice_browser_trial.test.mjs`, and `voice_word_repair.test.mjs`.
- The full model integration test is `tests/integration/voice-paired-profiles.test.js`. Run both modes with `node --test --test-concurrency=1 tests/integration/voice-paired-profiles.test.js`.
- Additional study records under `docs/research/` are `voice-formant-confirmation-evaluation.json` and `voice-qwen-trial-protocol.json`.
- The independent check uses `scripts/prepare_benchmark_whisper.py`, `scripts/benchmark_whisper_words.py`, `scripts/benchmark_voice_whisper.mjs`, and `docs/research/voice-whisper-independent-evaluation.json`.
- The Qwen test uses `scripts/benchmark_voice_qwen_trial.mjs` and `tests/js/voice-qwen-framing.test.mjs`.
- The Python receiver is `scripts/benchmark_qwen_voice.py`. Its framing and pooling tests are in `tests/test_qwen_voice_trial.py`.
- Qwen installation and compact model loading use `scripts/prepare_qwen_runtime.py`, `scripts/qwen_compact_weights.py` and `scripts/qwen_compact_runtime.py`.
- Qwen setup and compact-model tests are `tests/test_qwen_runtime_setup.py`, `tests/test_qwen_compact_weights.py` and `tests/test_qwen_compact_runtime.py`.
- This report and study records under `docs/research/`: `voice-browser-trial-protocol.json`, `voice-browser-trial-evaluation.json`, `voice-paired-preference-protocol.json`, `voice-paired-preference-evaluation.json`, `voice-formant-confirmation-protocol.json`, and `voice-word-repair-browser-evaluation.json`.

**Modified**

- App and launch controls: `apps/core/private_voice.py`, `scripts/care4.py`, `scripts/voice_lab_pipe.mjs`, `static/js/private-voice.js`, and `templates/core/private_voice.html`.
- Model code: `scripts/voice_lab_model.mjs`, `scripts/voice_openvoice.py`, and `scripts/voice_neural_tone.mjs`.
- Existing experiment tools: `scripts/benchmark_reference_delta.mjs`, `scripts/benchmark_voice_accent.mjs`, and `scripts/benchmark_voice_enrollment.mjs`.
- Existing tests: `tests/test_operator_cli.py`, `tests/test_private_voice.py`, `tests/browser_private_voice.py`, `tests/js/private-voice-chrome-driver.js`, `tests/js/private-voice.test.js`, and `tests/js/voice-clone-content.test.js`.
- Contracts: `policies/capabilities.v1.json` and `policies/build_manifest.v1.json`.
- Documentation: `README.md`, `docs/operations/self-voice-lab.md`, `docs/privacy/data-inventory.md`, and `docs/decisions/0008-local-self-voice.md`.

**Deleted or moved**

None. The repository was already untracked except for `AGENTS.md`. The branch is `main`. Nothing was staged or published.

### Verification

| Command | Result |
|---|---|
| `node --test tests/js/voice-listening-comparison.test.js tests/js/voice_word_repair.test.mjs tests/js/voice_browser_trial.test.mjs` | PASS, nine tests. |
| `PYTHONDONTWRITEBYTECODE=1 .care4/voice-models/reference-runtime/bin/python -m unittest tests.test_voice_inverse_condition tests.test_openvoice_weights` | PASS, seven native tests. |
| `node --test --test-concurrency=1 tests/js/voice-inverse-calibration.test.js tests/js/voice-converter-cleanup.test.js` | PASS, four tests including a real conversion and cancellation. |
| `node --test --test-concurrency=1 tests/js/voice-matched-reference.test.js tests/js/voice-clone-content.test.js` | PASS, two original-model regressions. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest tests.test_operator_cli.ProcessAndCommandTests` | PASS, 12 tests including loopback-only propagation of the trial switch. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python tests/browser_private_voice.py --trial` | PASS, signed-in Chrome with synthetic microphone input, both playback buttons, and withdrawal. |
| `CARE4_DATA_ROOT=.care4/tmp/private-voice-comparison-suite PYTHONDONTWRITEBYTECODE=1 .venv/bin/python manage.py test tests.test_private_voice --settings=care4.settings.test --verbosity=1` | PASS, all 13 tests including real two-reading, ordinary six-reading and comparison playback. |
| `node --test tests/js/voice-qwen-framing.test.mjs` | PASS, both framing tests. |
| `node --test --test-concurrency=1 tests/js/*.test.js tests/js/*.test.mjs` | PASS, 186 tests with zero skipped. Local model tests ran sequentially to limit memory use. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m mypy care4 apps scripts` | PASS, 139 source files. |
| `PYTHONDONTWRITEBYTECODE=1 .care4/voice-models/reference-runtime/bin/python -B -m unittest tests.test_qwen_compact_weights tests.test_qwen_compact_runtime tests.test_qwen_voice_trial tests.test_qwen_runtime_setup` | PASS, 14 tests. No Qwen speech was generated. |
| `CARE4_DATA_ROOT=.care4/tmp/voice-model-audition-check PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest tests.test_verification_scripts` | PASS, 56 policy and validation tests after refreshing the manifest. |
| `node scripts/benchmark_voice_whisper.mjs browser-trial-ESw0pD` | PASS, independent transcripts for all 160 generated clips. |
| `node scripts/benchmark_voice_browser_trial.mjs score browser-trial-ESw0pD historical warp` | PASS, 12 rendered cases scored. |
| `node scripts/benchmark_voice_browser_trial.mjs score browser-trial-ESw0pD confirmation warp` | PASS, 12 rendered cases scored. |
| `node scripts/benchmark_voice_paired_review.mjs formant browser-trial-ESw0pD` | PASS, report produced. The model failed the specified improvement criterion. |
| `node --test --test-name-pattern='research paired playback' tests/js/voice-paired-profiles.test.js` | PASS in 160 seconds before moving the integration test. Both waveforms matched independent fits byte for byte. The two-reading fit worked when all extra readings failed. |
| `.venv/bin/ruff check care4 apps scripts tests` | PASS. |
| `.venv/bin/ruff format --check care4 apps scripts tests --output-format concise` | FAIL in three pre-existing unrelated files, `apps/core/customer_demo.py`, `scripts/customer_demo_smoke.py`, and `tests/test_demo_launcher.py`. |

The experiments use different-text public speech references. The number of independent synthetic speakers is smaller than the number of scored sentences.
Real speakers, physical microphones and blinded human judgments remain untested. The complete repository release suite was not run.
