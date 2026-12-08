# Voice lab delivery record

## Summary

Care4 gained local adult self-enrollment, automatic comparison of two pronunciation features, and experimental voice synthesis.
The model fits new practice lines from a live reading. The voice and pronunciation claims still need independent human evaluation.
The experiment includes no customer interviews, payments, or evidence of a durable commercial advantage.

## Files changed in this task

**Created**

- `docs/decisions/0008-local-self-voice.md`, `docs/operations/self-voice-lab.md`
- `docs/research/voice-lab-results.md`, `docs/research/voice-lab-benchmark.json`, `docs/research/voice-lab-verification.md`
- `founder/idea.md`, `founder/board.md`, `founder/board/brief.md`, `founder/board/offers.md`, `founder/board/monopoly.md`, `founder/board/product.md`
- `scripts/voice_lab_model.mjs`, `scripts/voice_lab_pitch.mjs`, `scripts/voice_lab_server.mjs`
- `scripts/voice_lab_ui/index.html`, `scripts/voice_lab_ui/voice.js`, `scripts/voice_lab_ui/style.css`
- `scripts/benchmark_voice_lab.mjs`, `scripts/benchmark_voice_transfer.mjs`
- `tests/js/voice-lab-model.test.js`, `tests/js/voice-lab-pitch.test.js`, `tests/js/voice-lab-server.test.js`, `tests/js/voice_lab_benchmark.test.mjs`

**Modified**

- `README.md`, `care4/diagnostics.py`
- `docs/business/moats-and-competition.md`, `docs/decisions/0004-no-exact-voice-cloning.md`, `docs/decisions/0006-browser-local-non-identifying-synthetic-speech.md`
- `docs/privacy/data-inventory.md`, `docs/release/dependency-and-license-ledger.md`
- `policies/capabilities.v1.json`, `policies/build_manifest.v1.json`
- `scripts/care4.py`, `scripts/check_browser_js.py`, `scripts/check_forbidden_capabilities.py`, `scripts/check_source_hygiene.py`
- `static/js/kitten-worker.js`, `static/js/candidate-pcm-worklet.js`
- `tests/test_capability_ui.py`, `tests/test_operator_cli.py`, `tests/test_verification_scripts.py`

**Deleted or moved**

None.

## Verification

| Command | Result |
|---|---|
| `node --test tests/js/voice-lab-model.test.js tests/js/kitten-worker.test.js` | PASS |
| `node --test tests/js/voice-lab-pitch.test.js` | PASS. Includes an independent check of both derived weight tensors. |
| `node --test tests/js/voice-lab-server.test.js tests/js/candidate-push-to-talk.test.js` | PASS. Includes a complete request through both real speech models. |
| `node --test tests/js/voice_lab_benchmark.test.mjs` | PASS |
| `node --test tests/js/voice-lab-pitch.test.js tests/js/voice-lab-model.test.js tests/js/voice-lab-server.test.js tests/js/voice_lab_benchmark.test.mjs` | PASS, 30 tests. Includes both real models, separate random seeds, the earlier wrong label, and revocation during processing. |
| `node scripts/smoke_local_voice.js` and `node scripts/smoke_local_asr.js` | PASS in separate runs |
| `node scripts/benchmark_voice_transfer.mjs` | PASS. The results include failures to recognize a pronunciation. |
| `node scripts/benchmark_voice_lab.mjs --compare-anchors` | PASS, completed 12 enrollment conditions and eight adverse conditions. The classifier made one wrong call. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/check_browser_js.py` | PASS, 11 syntax checks and 11 test suites |
| `CARE4_DATA_ROOT=.care4/tmp/self-voice-isolated-check PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest tests.test_operator_cli.ParserAndValidationTests tests.test_verification_scripts` | PASS, 64 tests |
| `CARE4_DATA_ROOT=.care4/tmp/self-voice-isolated-check PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest tests.test_browser_js_checker` | PASS, six tests |
| `CARE4_DATA_ROOT=.care4/tmp/self-voice-isolated-check PYTHONDONTWRITEBYTECODE=1 .venv/bin/python manage.py test tests.test_management_diagnostics tests.test_capability_ui tests.test_local_voice_assets tests.test_synthetic_speech_controls tests.test_synthetic_speech_privacy_lifecycle tests.test_interview_voice tests.test_synthetic_utterance_domain --settings=care4.settings.test --verbosity=0` | PASS, 58 tests |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/check_schemas.py` | PASS |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/check_docs.py` | PASS |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/check_forbidden_capabilities.py` | PASS |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/check_sensitive_data_policy.py` | PASS |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/check_source_hygiene.py` | PASS |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/check_source_archive.py check` | PASS, check mode only |
| `CARE4_DATA_ROOT=.care4/tmp/self-voice-isolated-check PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/update_build_manifest.py --check` | PASS |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/ruff check care4/diagnostics.py scripts/care4.py scripts/check_browser_js.py scripts/check_forbidden_capabilities.py scripts/check_source_hygiene.py tests/test_capability_ui.py tests/test_operator_cli.py tests/test_verification_scripts.py` | PASS |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/ruff format --check care4/diagnostics.py scripts/care4.py scripts/check_browser_js.py scripts/check_forbidden_capabilities.py scripts/check_source_hygiene.py tests/test_capability_ui.py tests/test_operator_cli.py tests/test_verification_scripts.py` | PASS |
| `CARE4_DATA_ROOT=.care4/tmp/self-voice-isolated-check PYTHONDONTWRITEBYTECODE=1 .venv/bin/mypy scripts/care4.py scripts/check_browser_js.py scripts/check_forbidden_capabilities.py scripts/check_source_hygiene.py care4/diagnostics.py` | PASS |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/care4.py voice-lab` | UNAVAILABLE in an interactive terminal. The sandbox denied the TCP bind. Noninteractive startup correctly refused to open a service. |

The first schema and verification checks caught stale manifest digests and an unfinished documentation link.
The product policy now lives in the capability manifest and ADR 0008. The root operating contract retains its recorded digest.
The manifest generator refreshed the capability digest and source fingerprint. The repeat checks passed.
The initial transfer run caught a floating-point fixture outside the microphone input range.
The benchmark now sets one gain before enrolling each generated reference. The input validator still rejects out-of-range recordings.
Earlier pronunciation checks gave a wrong label twice. The revised comparison selected the right label on three repeats of that condition.
Other conditions still produced abstentions. The final benchmark records each attempted enrollment.
One final test labelled an omitted R as present. The saved result file contains the trial settings and acoustic comparisons for every held-out sentence.
During the run, the pronunciation function gained an export for a test. Removing those seven bytes reproduced the earlier file hash.
The whitespace check covers tracked files. The independent source hygiene and archive checks cover untracked application sources.

## Behaviour and compatibility

The new local operator command opens a separate service. It does not use the Django care database, keys, or sessions.
The existing candidate capture default remains 12 seconds. The private lab requests four seconds and enforces this limit at the receiving endpoint.
The existing Kitten browser path uses its stock preset by default.
The data schema needs no migration. Stopping the lab process disables the new service.

## Safety and privacy

All test speech came from public models. The application processes new enrollment takes only in browser and local process memory.
Consent ends on withdrawal or expiry. The speaker cannot grant any other person's permission through this form.
No care data, recordings, support logs, or credentials went to a research service. Only official law sources were requested online.
The voice output and analysis have no route into candidate assessment. The independent text exercise requires no microphone.

## Unresolved items

The physical microphone, actual browser session, accessibility with assistive technology, and human likeness remain unverified.
Market demand, independent competitor performance, and the proposed training benefit remain open.
A qualified reviewer must determine legal scope before organizational deployment. Current enrollment applies to private self-use.
The full release verification and hosted deployment were outside this local prototype run.

## Final Git state

The work took place in the Care4 repository on branch `main`.
The application, policies, tests, documentation and launchers already appeared as untracked paths. Only `AGENTS.md` was tracked.
`git status --short` additionally shows the new untracked `founder/` directory.
`git diff --stat` is empty. Nothing was staged, committed or deployed.
