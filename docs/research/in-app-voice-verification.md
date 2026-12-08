# My voice delivery record

## Summary

Care4 now offers private voice cloning and automatic English accent analysis from its signed-in local interface.
Two prompted readings support new sentences. The worker adapts KittenTTS and the OpenVoice V2 reverse flow.
CommonAccent compares both readings with 16 reference groups. Local word measurements control pronunciation transfer.
Human fidelity, population accuracy and a durable business advantage remain unverified.
The optional six-reading changes are recorded in the supplement below. [Extended enrollment results](voice-enrollment-results.md)

## Files changed in this task

**Created**

- Application: `apps/core/private_voice.py`, `static/js/private-voice.js`, `templates/core/private_voice.html`, `scripts/voice_lab_pipe.mjs`.
- Voice models: `scripts/voice_lab_accent.mjs`, `scripts/voice_lab_text.mjs`, `scripts/voice_lab_response.mjs`, `scripts/voice_neural_tone.mjs`, `scripts/voice_openvoice.py`.
- Accent model: `scripts/voice_accent_classifier.py`, `scripts/voice_accent_classifier.mjs`.
- Setup: `scripts/prepare_openvoice.py`, `scripts/prepare_commonaccent.py`, `scripts/pinned_voice_assets.py`.
- Experiments: `scripts/benchmark_voice_accent.mjs`, `scripts/benchmark_voice_cloning.mjs`, `scripts/benchmark_voice_response.mjs`, `scripts/benchmark_accent_classifier.mjs`.
- Tests: `tests/test_private_voice.py`, `tests/test_openvoice_weights.py`, `tests/js/private-voice-fixture.mjs`, `tests/js/private-voice.test.js`.
- Browser test: `tests/browser_private_voice.py`, `tests/js/private-voice-chrome-driver.js`.
- Tests: `tests/js/voice-clone-content.test.js`, `tests/js/voice-converter-cleanup.test.js`, `tests/js/voice-practice-model.test.js`, `tests/js/voice_lab_accent.test.mjs`, `tests/js/voice_accent_classifier.test.mjs`.
- Evidence: `docs/research/in-app-voice-verification.md`, `docs/research/in-app-voice-results.md`, `docs/research/voice-cloning-evaluation.json`, `docs/research/voice-pronunciation-evaluation.json`, `docs/research/voice-response-ablation.json`, `docs/research/voice-accent-classifier.json`.

The ignored model directory also contains the two approved checkpoints, publisher files and a separate Python environment.
The local benchmark can produce an optional listening sample. It accepts only its built-in, fully synthetic fixtures.

**Modified**

- Application: `apps/core/urls.py`, `care4/diagnostics.py`, `care4/middleware.py`, `templates/base.html`, `static/js/candidate-pcm-worklet.js`, `static/js/kitten-worker.js`.
- Model and experiments: `scripts/voice_lab_model.mjs`, `scripts/voice_lab_pitch.mjs`, `scripts/benchmark_voice_transfer.mjs`, `scripts/benchmark_voice_lab.mjs`.
- Contracts and tests: `policies/capabilities.v1.json`, `policies/build_manifest.v1.json`, `scripts/check_forbidden_capabilities.py`, `tests/test_verification_scripts.py`, `tests/js/voice-lab-pitch.test.js`, `tests/js/voice_lab_benchmark.test.mjs`.
- Documentation: `README.md`, `docs/operations/self-voice-lab.md`, `docs/decisions/0008-local-self-voice.md`, `docs/privacy/data-inventory.md`, `docs/release/dependency-and-license-ledger.md`, `docs/business/moats-and-competition.md`, `docs/research/voice-lab-results.md`.

**Deleted or moved**

None.

## Verification

| Command | Result |
|---|---|
| `.care4/voice-models/reference-runtime/bin/python -B -m unittest tests.test_openvoice_weights` | PASS, two tests with the real checkpoint. |
| `node --test tests/js/voice_lab_benchmark.test.mjs` | PASS, five independent acoustic and word measurement tests. |
| `node --test tests/js/voice-converter-cleanup.test.js` | PASS, failed fit, missing interpreter, and interrupted conversion release their child processes. |
| `node --test tests/js/voice-clone-content.test.js` | PASS, the recognizer decoded ten of ten words, including one unfamiliar spelling. |
| `node scripts/benchmark_voice_response.mjs` | PASS, six held-out recordings including a controlled change in frequency response. |
| `node scripts/benchmark_voice_cloning.mjs --listening-example` | PASS, six new sentences, two enrolled voices, a swapped-reference control, word counts and a three-part listening file. |
| `node scripts/benchmark_voice_accent.mjs` | PASS, three correct acoustic feature calls and five abstentions on the held-out presets. |
| `node scripts/benchmark_accent_classifier.mjs` | PASS, six model comparisons including mixed references and silence. |
| `node --test tests/js/voice_lab_accent.test.mjs tests/js/voice_accent_classifier.test.mjs` | PASS, includes the real model, abstention and cancellation checks. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/check_browser_js.py` | PASS, 12 syntax checks and 17 JavaScript test suites. |
| `CARE4_DATA_ROOT=.care4/tmp/inapp-self-voice-check PYTHONDONTWRITEBYTECODE=1 .venv/bin/python manage.py test tests.test_capability_ui tests.test_browser_js_checker tests.test_local_voice_assets --settings=care4.settings.test --verbosity=0` | PASS, 11 tests. |
| `CARE4_DATA_ROOT=.care4/tmp/inapp-self-voice-check PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest tests.test_verification_scripts` | PASS, 56 tests after refreshing the policy digest. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/prepare_openvoice.py` | PASS, all local publisher files verified. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/prepare_commonaccent.py` | PASS, all local publisher files verified. |
| `CARE4_DATA_ROOT=.care4/tmp/inapp-self-voice-check PYTHONDONTWRITEBYTECODE=1 .venv/bin/mypy care4 apps scripts` | PASS, 129 source files. |
| `CARE4_DATA_ROOT=.care4/tmp/inapp-self-voice-check PYTHONDONTWRITEBYTECODE=1 .venv/bin/python manage.py test tests.test_private_voice --settings=care4.settings.test --verbosity=0` | PASS, seven tests through the authenticated application and the real workers. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python tests/browser_private_voice.py` | PASS, isolated Chrome signed in, recorded two synthetic readings and played a new sentence. |
| `CARE4_DATA_ROOT=.care4/tmp/inapp-self-voice-check PYTHONDONTWRITEBYTECODE=1 .venv/bin/python manage.py test tests.test_management_diagnostics.DiagnosticsAndAdapterTests.test_doctor_reports_local_health_and_explicitly_unavailable_capabilities --settings=care4.settings.test --verbosity=0` | PASS. |
| `.venv/bin/ruff check care4 apps scripts tests` | PASS. |
| `.venv/bin/ruff format --check care4 apps scripts tests --output-format concise` | FAIL in three previously existing, unrelated files. Every changed Python file passed its format check. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/check_schemas.py` | PASS. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/check_docs.py` | PASS. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/check_forbidden_capabilities.py` | PASS. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/check_sensitive_data_policy.py` | PASS. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/check_source_hygiene.py` | PASS after removing verification bytecode caches. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/check_source_archive.py check` | PASS. No archive created. |
| `git diff --check` | PASS for tracked files. The independent source checks also scan untracked application files. |
| `CARE4_DATA_ROOT=.care4/tmp/inapp-self-voice-check PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/update_build_manifest.py --check` | PASS. |
| `.care4/voice-models/reference-runtime/bin/python -I -B -m pip --isolated --disable-pip-version-check --no-cache-dir check` | PASS. |

The first policy check found a stale capability digest. The manifest generator refreshed it.
The first native converter test found that TorchScript needed source lines for one compiled function.
The loader now supplies the verified bytes to TorchScript. The native tests passed after this correction.
The actual AudioWorklet received synthetic inputs at 44.1 and 48 kHz in 128-frame blocks.
The signed-in Django test used those recordings, the v3 consent notice, the real models, and the typed sentence “Bring the green blanket tomorrow.”
The sandbox initially denied the loopback TCP bind. The operator then approved testing the installed Chrome executable and a temporary loopback server.
Chrome opened the signed-in page and processed both synthetic readings at 44.1 kHz. The report showed the United States reference group.
Playback produced 98,639 non-silent 24 kHz samples for the new sentence. Both reading requests and playback returned HTTP 200.
Withdrawal returned HTTP 204, cleared the text and report, and ended the four test tracks. The page made no external requests during the test.
The disposable account, database and Chrome profile were removed. The test did not use a physical microphone or a human voice.

## Behaviour and compatibility

Open **My voice** on a local, authenticated, threaded Care4 server. No database migration is necessary.
The page accepts up to 20 words and 120 characters per sentence. Text practice and the existing standalone experiment remain available.
Rollback removes the route and its navigation entry. Stopping the server ends all private workers.

## Safety and privacy

All experiment inputs were synthetic. Voice processing and playback use the speaker's device.
The user separately permits analysis and synthesis. Withdrawal stops the private process group and invalidates its tab token.
The worker uses memory for temporary speaker parameters. The application has no voice enrollment database or export into an assessment.
The installation contacted official publisher repositories and PyPI. Runtime inference has no hosted service.

## Unresolved items

No participant has rated a cloned human voice. Independent listeners have not assessed intonation, intelligibility or accent retention.
English reference groups cover a limited training population. An unfamiliar accent can receive a wrong label even when both readings agree.
Public weights and reproducible modifications do not establish commercial exclusivity.
The full release suite and public deployment were outside this local change.
The repository format check flags `apps/core/customer_demo.py`, `scripts/customer_demo_smoke.py` and `tests/test_demo_launcher.py`. This task did not edit them.

## Final Git state

The work took place in the Care4 repository on branch `main`.
The entire application and `founder/` already appeared untracked. Only `AGENTS.md` was tracked.
The final `git status --short` shows the same pre-existing top-level paths.
`git diff --stat` is empty because the edited application paths are untracked. Nothing was staged, committed or published.

## Six-reading supplement

**Created during the extended enrollment work**

- Enrollment prompts and model evaluation use `scripts/voice_enrollment.mjs`, `scripts/benchmark_voice_enrollment.mjs`, `scripts/benchmark_voice_reference_pooling.mjs` and `scripts/benchmark_voice_shared_response.mjs`.
- The offline benchmark adds `scripts/benchmark_voice_embedding.py` and `scripts/prepare_benchmark_speaker.py`.
- A second run uses `scripts/benchmark_voice_capture.mjs` to feed the real microphone worklet. Its case record is `docs/research/voice-enrollment-browser-evaluation.json`.
- Regression tests use `tests/js/voice-extended-enrollment.test.js`, `tests/js/voice-shared-response.test.js` and `tests/js/voice_enrollment_evaluation.test.mjs`.
- Case results use `docs/research/voice-enrollment-evaluation.json`, `docs/research/voice-reference-pooling.json` and `docs/research/voice-enrollment-results.md`.
- The matched-text trial adds `scripts/benchmark_voice_matched_review.mjs`, `scripts/benchmark_voice_matched_condition.py` and `scripts/benchmark_reference_delta.mjs`.
- Its protocol and results use `docs/research/voice-matched-condition-protocol.json` and `docs/research/voice-matched-condition-evaluation.json`.
- Its controls use `tests/test_voice_matched_condition.py`, `tests/js/voice-matched-reference.test.js` and `tests/js/voice_matched_review.test.mjs`.

**Modified during the extended enrollment work**

- Local app and tests include `apps/core/private_voice.py`, `templates/core/private_voice.html`, `static/js/private-voice.js`, `scripts/voice_lab_pipe.mjs` and `tests/test_private_voice.py`.
- Local diagnostics in `care4/diagnostics.py` describe both enrollment choices.
- Browser checks include `tests/browser_private_voice.py`, `tests/js/private-voice-chrome-driver.js`, `tests/js/private-voice-fixture.mjs` and `tests/js/private-voice.test.js`.
- Model files include `scripts/voice_lab_model.mjs`, `scripts/voice_lab_response.mjs`, `scripts/voice_neural_tone.mjs`, `scripts/voice_openvoice.py`, `scripts/benchmark_voice_accent.mjs` and `tests/test_openvoice_weights.py`.
- Contracts include `policies/capabilities.v1.json`, `policies/build_manifest.v1.json`, `scripts/check_forbidden_capabilities.py` and `tests/test_verification_scripts.py`.
- Documentation includes `README.md`, this record, `docs/research/in-app-voice-results.md`, `docs/operations/self-voice-lab.md`, and `docs/privacy/data-inventory.md`.
- Decision and product notes include `docs/decisions/0008-local-self-voice.md`, `docs/release/dependency-and-license-ledger.md`, and `docs/business/moats-and-competition.md`.

No source files were deleted or moved. The latest branch and top-level Git status match the initial inspection.
The dedicated evaluation checkpoint and synthetic listening WAV reside in the ignored local data directory. The evaluator has no application endpoint.
Extended enrollment uses new v4 opt-in values. Existing v3 requests still use two readings. Database records need no migration.
Removing the extended choice restores the default workflow. Withdrawal and process expiry release the session's voice parameters in either mode.

| Command | Result |
|---|---|
| `node --test tests/js/voice-shared-response.test.js tests/js/voice_enrollment_evaluation.test.mjs` | PASS, five tests including the different-text control. |
| `node --test tests/js/voice-extended-enrollment.test.js` | PASS, excluded wrong or silent prompts and tested synthesis and withdrawal. |
| `PYTHONDONTWRITEBYTECODE=1 .care4/voice-models/reference-runtime/bin/python -m unittest tests.test_openvoice_weights` | PASS, four tests on reference aggregation and converter behavior. |
| `node scripts/benchmark_voice_reference_pooling.mjs` | PASS, 45 real model conversions on generated speech. |
| `node scripts/benchmark_voice_shared_response.mjs` | PASS, three held-out sentences in three recording conditions. |
| `node scripts/benchmark_voice_enrollment.mjs --browser-input --speaker-metric --listening-example` | PASS, 24 generated clips, 36 reference controls and a three-part synthetic listening sample. |
| `node scripts/benchmark_voice_matched_review.mjs` | PASS, completed the fixed 12-case experiment. The candidate failed the declared word-error requirement. |
| `node --test tests/js/voice-matched-reference.test.js tests/js/voice_matched_review.test.mjs` | PASS, two tests including byte equality with the app converter. |
| `PYTHONDONTWRITEBYTECODE=1 .care4/voice-models/reference-runtime/bin/python -m unittest tests.test_voice_matched_condition` | PASS, three tests. |
| `node scripts/benchmark_voice_response.mjs` | PASS, two-reading calibration ran again after the filter change. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/prepare_benchmark_speaker.py` | PASS, verified the local checkpoint. Initial provisioning needed the existing certificate bundle for TLS. |
| `node --test tests/js/private-voice.test.js tests/js/candidate-push-to-talk.test.js` | PASS, 14 tests. |
| `CARE4_DATA_ROOT=.care4/tmp/private-voice-app-tests PYTHONDONTWRITEBYTECODE=1 .venv/bin/python manage.py test tests.test_private_voice.PrivateVoiceRouteTests.test_optional_six_readings_fit_a_voice_through_the_authenticated_app --settings=care4.settings.test --verbosity=0` | PASS. |
| `CARE4_DATA_ROOT=.care4/tmp/inapp-self-voice-check PYTHONDONTWRITEBYTECODE=1 .venv/bin/python manage.py test tests.test_private_voice --settings=care4.settings.test --verbosity=0` | PASS, all eight application tests in 124 seconds. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python tests/browser_private_voice.py --extended` | PASS on retry after an initial timeout before playback. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/check_browser_js.py` | PASS, 12 syntax checks and 22 behavioral suites including the final experiment. A prior run under concurrent model load timed out in the legacy standalone server test. |
| `CARE4_DATA_ROOT=.care4/tmp/inapp-self-voice-check PYTHONDONTWRITEBYTECODE=1 .venv/bin/mypy care4 apps scripts` | PASS, 132 source files. |
| `.venv/bin/ruff check care4 apps scripts tests` | PASS. |
| `.venv/bin/ruff format --check care4 apps scripts tests --output-format concise` | FAIL only in the three unrelated files listed above. |

Chrome captured six manually started synthetic readings at 48 kHz. Care4 used five for synthesis and the first two for the accent comparison.
Playback of new text returned 96,131 samples at 24 kHz. Withdrawal ended all test tracks. The browser reported zero external requests or content-security violations.
The first extended browser run timed out. Its generic status prevented attribution. The rerun completed in 108 seconds with the same five-minute expiry.
All browser profiles were disposable. No human voice or microphone hardware entered these checks.
