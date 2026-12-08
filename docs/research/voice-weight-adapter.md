# Fitting Qwen speech weights from short readings

Care4 now has two experimental ways to fit the local Qwen speech model to a synthetic speaker. Both change pretrained model coefficients.
The original checkpoint stays available for direct comparison. The experiments ran offline on the installed compact Qwen3-TTS 0.6B Base checkpoint.

## What fits to the readings

The **token predictor** learns which acoustic tokens Qwen should favor for an enrollment reading.
It projects teacher-forced hidden states onto 16 directions and solves a regularized least-squares problem.
It applies the update to the talker's output matrix at its actual BF16 precision.
The four fits changed between 32,533 and 53,135 coefficients. Reserved tokens retain their original weights.

The **waveform decoder** learns a bounded spectral correction from each enrollment source and its reconstruction.
It changes 672 coefficients in the decoder's final convolution. The four fitted updates each occupy less than 3 kB on disk.
For each paired test, both versions decoded exactly the same speech tokens, with identical timing and sample counts.
All eight adapted decoder WAVs differed from their baselines. The baseline and bias restored exactly after each render.

[Token experiment](voice-weight-adapter-protocol.json) · [Decoder experiment](voice-decoder-adapter-protocol.json) · [Weight digests](voice-weight-adapter-artifacts.json)

## What the comparison tests

Kokoro Isabella is a published British English synthetic voice. Kitten's `expr-voice-3-f` is a separate synthetic voice.
Each supplied six enrollment readings and separately recorded both target sentences. Four target recordings remained outside all model fitting.
No participant recordings entered training, scoring or playback. The seven extra comparison voices contribute only reference recordings.

The first two readings supplied the audio and text example in every primary run. The speaker embedding used two or six readings.
Both fitted models used the same generation settings and seeds as their corresponding baseline.
The test sentences were “Please leave my glasses near the door” and “Do not put the warm towel on the chair.”
These 16 words produced 32 expected words per condition across the two speakers. The references themselves transcribed correctly.

| Condition | Whisper errors / 32 | Correct first among nine / 4 | Mean lead over closest other voice | Mean target-word distance in follow-up alignment |
|---|---:|---:|---:|---:|
| Unchanged model, two readings | 0 | 4 | 0.2175 | 0.1848 |
| Unchanged model, six readings | 0 | 4 | 0.2264 | 0.2142 |
| Fitted token predictor, two | 0 | 4 | 0.2155 | 0.1832 |
| Fitted token predictor, six | 0 | 4 | 0.2432 | 0.2108 |
| Fitted waveform decoder, two | 0 | 4 | 0.2179 | 0.1845 |
| Fitted waveform decoder, six | 0 | 4 | 0.2267 | 0.2141 |

The speaker score uses the other sentence as the reference for each of the nine voices.
A larger lead means the independent evaluator separated the target more clearly from its closest alternative.
The rank test reached its ceiling even with two readings. The six-reading token predictor increased the mean lead.
Six of eight fitted token clips were byte-identical to the corresponding baseline.
The largest token change was Kokoro saying the second sentence after six readings.
The updated renderer changed the later part of that clip. Numeric separation of voices does not establish the perceived accent.

The prespecified word check required an exact Wav2Vec2 sentence before estimating word boundaries.
It measured four of eight target words with two readings and two of eight with six readings in both experiments.
This missed the required coverage. The registered test did not pass for either candidate.

The last table column uses a subsequent analysis with Whisper's word boundaries. It compared all eight words per condition.
It measured timing-normalized spectral shape in “glasses,” “door,” “warm” and “chair.” A smaller distance means a closer acoustic match.
The six-reading token fit improved on its own six-reading baseline. The two-reading baseline still had a smaller distance.
Kokoro's “glasses” had the largest increase, from 0.2168 with the unchanged two-reading model to 0.4059 with the fitted six-reading model.
Kitten's “glasses” changed in the other direction, from 0.1919 to 0.1871.
This check measures sound in the selected words. It cannot separate accent from timbre, synthesizer characteristics or alignment error.

### Holding the speaker embedding fixed

A final exploratory test used the first two readings for the speaker embedding in every arm.
It applied the saved token and decoder updates together. Only the data used to fit those weights varied.
All four original two-reading baselines reproduced exactly. Each combined update produced a different waveform.

| Fixed two-reading speaker embedding | Original | Both weights fitted on two | Both weights fitted on six |
|---|---:|---:|---:|
| Correct words out of 32 | 32 | 32 | 32 |
| Correct first among nine out of four | 4 | 4 | 4 |
| Mean speaker lead | 0.2175 | 0.2159 | 0.2178 |
| Mean word distance on all eight follow-up segments | 0.1848 | 0.1830 | 0.1844 |

Holding the speaker embedding fixed reduced the word-distance gap between two and six fitted readings.
Six still had a larger word distance than two. The same test sentences informed the choice of this follow-up.
[All three comparisons and evidence digests](voice-weight-adapter-results.json)

## Try a new sentence

The local audition command accepts a new short English sentence on standard input. It writes a mono 24 kHz WAV on standard output.
Choose `kokoro` or `kitten`, `base`, `tokens` or `decoder`, and `two` or `six`.
The command loads a verified synthetic profile and its saved weights. It accepts no speaker recording or model URL.

```sh
printf '%s\n' 'The brass key is beside the garden gate.' | .care4/voice-models/reference-runtime/bin/python -I -B scripts/speak_fitted_qwen.py kokoro tokens six > garden-gate.wav
```

Both fitted model families spoke this third sentence through the audition command. Whisper recovered all eight words in both outputs.
This was a free-text playback check. The two scripted sentences above supply the paired reference evidence.
Reloading the saved weights also reproduced a registered token clip and a registered decoder clip byte for byte.

The local player is `.care4/voice-evaluation/weight-adapter-v1/listen.html`. It has one reference and two blinded clips per comparison.
It randomizes A and B when the selection changes. A listener can reveal the labels after playback.
It embeds the verified audio locally and stores no choices. The 32 comparisons combine two models, two voices, two sentences and four comparison modes.

The shareable synthetic research bundle is `.care4/voice-evaluation/weight-adapter-v1/care4-fitted-voice-weights.zip`.
It contains eight fitted tensors, 16 frozen source recordings, protocols and fitting records at their repository-relative paths.
The verified archive has 32 members and 3,213,215 bytes.
Its SHA-256 is `3f7f5e9f5cad7ac9ad3a6e4073ebb5db319725d5e3cb6d567b7c1407bf0ac733`.
Use these captures for exact replay. A fresh Kokoro run can use a different noise realization.

## Scope

This trial has no reference speakers for Indian, Nigerian or Hong Kong English.
It supplies no estimate of accuracy across those varieties or any wider population.
Geographic accent recognition and familiar listeners' judgments were outside this trial.
The generated voices remain research options. Care4's participant enrollment, consent, deletion and production voice routes did not change.

## Files and verification

Created model and audition code in `scripts/qwen_accent_weights.py`, `scripts/benchmark_voice_weight_adapter.py`,
`scripts/qwen_decoder_accent_trial.py`, `scripts/benchmark_anchor_locked_qwen.py`, and `scripts/speak_fitted_qwen.py`.

Created fixture, scoring and playback code in `scripts/voice_weight_adapter_fixtures.mjs`, `scripts/score_qwen_accent_adapter.mjs`,
`scripts/measure_qwen_adapter_words.mjs`, `scripts/measure_qwen_adapter_whisper_words.mjs`, `scripts/score_voice_adapter_expanded.mjs`, and `scripts/present_voice_weight_adapter.mjs`.

Created the Python tests `tests/test_qwen_accent_weights.py`, `tests/test_qwen_decoder_accent_trial.py`,
`tests/test_benchmark_anchor_locked_qwen.py`, and `tests/test_speak_fitted_qwen.py`.

Created the JavaScript tests `tests/js/qwen-accent-adapter-score.test.mjs`, `tests/js/qwen_adapter_words.test.mjs`,
`tests/js/qwen_adapter_whisper_words.test.mjs`, `tests/js/voice_adapter_expanded.test.mjs`, and `tests/js/voice-weight-adapter-listening.test.mjs`.

Created this report, two protocol JSON files, the weight inventory and the results JSON linked above.
Modified `scripts/benchmark_voice_whisper.mjs` and `scripts/benchmark_whisper_words.py` to expose bounded word timestamps in a separate evaluation mode.
Updated `docs/research/voice-accent-transfer.md` and `policies/build_manifest.v1.json`. No files were deleted or renamed.
All renderings, fitted tensors, the player and detailed model scores live under the ignored `.care4/voice-evaluation` directory.
No migration, production model replacement, network call or permission change was required.

The commands below used the repository root. For the model checks, `$voice_python` denotes `.care4/voice-models/reference-runtime/bin/python`.

| Command | Status |
|---|---|
| `node scripts/voice_weight_adapter_fixtures.mjs prepare` | PASS. Twelve training clips and four references. Repeated execution verified every digest. |
| `$voice_python -I -B scripts/benchmark_voice_weight_adapter.py kokoro` and `$voice_python -I -B scripts/benchmark_voice_weight_adapter.py kitten` | PASS. Four token-predictor weight updates and 16 renders. |
| `$voice_python -I -B scripts/benchmark_voice_weight_adapter.py seal` | PASS. Twenty WAV hashes verified. |
| `$voice_python -B -m scripts.qwen_decoder_accent_trial` | PASS. All eight pairs shared their codes and lengths, and each baseline matched its original WAV hash. |
| `$voice_python -B -m scripts.benchmark_anchor_locked_qwen` | PASS. Four replayed baselines and eight new combined renders. |
| `node scripts/voice_weight_adapter_fixtures.mjs present` | PASS. Twelve native comparison WAVs reopened as mono PCM16 at 24 kHz. |
| `node scripts/score_qwen_accent_adapter.mjs` | PASS. Independent word transcription and speaker comparison. |
| `node scripts/measure_qwen_adapter_words.mjs` | PASS. Includes missing measurements. |
| `node scripts/score_voice_adapter_expanded.mjs --prepare` and `node scripts/score_voice_adapter_expanded.mjs` | PASS. Verified the 14 extra source WAVs and scored all four generations per arm. |
| `node scripts/measure_qwen_adapter_whisper_words.mjs` | PASS. Independent follow-up with complete coverage. |
| The same four scoring commands with `--decoder` or `--anchor` | PASS for both additional studies. Each scorer used the same target references. |
| `node scripts/present_voice_weight_adapter.mjs` | PASS. Self-contained blind player for the two registered experiments. |
| `CARE4_ADAPTER_OFFLINE_CHROME=1 node --test tests/js/voice-weight-adapter-listening.test.mjs` | PASS in the approved offline browser after the initial sandbox launch failed. All 96 playback actions passed. |
| `node --test --test-concurrency=1 tests/js/*.test.mjs` | PASS. 87 passed and one optional browser test skipped. The separate Chrome run covered it. |
| `node --test --test-concurrency=1 tests/js/*.test.js` | PASS, 152 application tests, including the existing private voice route and consent checks. |
| `$voice_python -B -m unittest tests.test_speak_fitted_qwen tests.test_benchmark_anchor_locked_qwen tests.test_qwen_accent_weights tests.test_qwen_decoder_accent_trial tests.test_qwen_compact_runtime` | PASS, 13 tests. |
| `.venv/bin/ruff check --no-cache care4 apps scripts tests` | PASS. |
| `.venv/bin/python -B -m mypy --cache-dir=/dev/null scripts/benchmark_anchor_locked_qwen.py scripts/benchmark_voice_weight_adapter.py scripts/speak_fitted_qwen.py scripts/qwen_decoder_accent_trial.py scripts/qwen_accent_weights.py scripts/benchmark_whisper_words.py` | PASS. |
| `CARE4_DATA_ROOT=.care4/tmp/voice-model-audition-check PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest tests.test_verification_scripts` | PASS, 56 tests. |
| `.venv/bin/python scripts/check_docs.py`, `.venv/bin/python scripts/check_schemas.py`, `.venv/bin/python scripts/check_forbidden_capabilities.py`, `.venv/bin/python scripts/check_sensitive_data_policy.py` | PASS. |
| `.venv/bin/python scripts/check_source_hygiene.py` and `.venv/bin/python scripts/check_source_archive.py check` | PASS. The hygiene check flagged four pre-existing unrelated entries. |
| `CARE4_DATA_ROOT=.care4/tmp/voice-model-audition-check PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/update_build_manifest.py --check` | PASS. |
| `git status --short`, `git diff --stat`, `git diff --check` | The checkout was already untracked apart from the root contract. No tracked diff or staged change on main. |

No participant study or deployment ran. Optional SoX and FlashAttention were absent. The local CPU runtime completed all requested model inference.
