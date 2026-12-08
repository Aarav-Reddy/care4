# Fuel demo acceptance checklist

Build context: 2026-09-03  
Scope: synthetic, localhost-only Care4 interview demonstration.

This checklist records engineering evidence, not certification. Leave an item
unchecked when its command was not run on the final files, failed, timed out, or
was unavailable. Automated checks do not establish clinical, psychometric,
employment, fairness, accessibility, legal, privacy, security, or production
validity.

The only permitted completion statement after every applicable item is green is:

> Demo-ready with zero known P0/P1 blockers and all applicable local-demo gates green.

Do not expand that sentence into a claim that Care4 is bugless,
production-ready, clinically or psychometrically validated, predictive of job
performance, bias-free, legally compliant, HIPAA-compliant, WCAG-conformant, or
approved for real hiring or care decisions.

## Product and claim boundary

- [ ] Every screen and script labels the build as **DEMO • FICTIONAL DATA ONLY**.
- [ ] Product language uses “private recipient-specific representative
  simulation,” “plausible synthetic scenario,” “adaptive deterministic
  scenario,” “system-drafted observation,” “human-reviewed result,” and
  “neutral evidence comparison.”
- [ ] No current-product claim says clone, recipient’s voice, AI grade, generated
  rubric, rank, recommendation, best caregiver, match/compatibility score,
  emailed result, two-hour completed session, proven concurrency, or validated
  assessment.
- [ ] The accelerated 5–8 minute walkthrough is distinguished from the submitted
  long-term blueprint on the in-app and documented **Vision versus working
  demo** pages.
- [ ] Real-person deployment remains blocked by the gates in
  [release and readiness gates](readiness-gates.md).

Evidence: [claim map](../product/vision-versus-demo.md), [product
limitations](../product/limitations.md), `templates/core/vision_versus_demo.html`,
`templates/base.html`, `scripts/check_forbidden_capabilities.py`, and
`scripts/check_docs.py`.

## Repository, dependency, and runtime boundary

- [ ] The unique repository root and applicable `AGENTS.md` files were checked.
- [ ] Initial and final Git branch/HEAD/status were recorded, or archive
  provenance was explicitly reported as unavailable without fabricating Git
  evidence.
- [ ] Django and cryptography match the exact approved lock and dependency
  ledger; no unrelated package was opportunistically changed.
- [ ] `.venv` and every cache/temp/runtime path remain inside the repository.
- [ ] Runtime networking, telemetry, hosted models, CDNs, remote fonts, remote
  speech, uploads, tunnels, and non-loopback binding remain absent/prohibited.
- [ ] The release/source inventory rejects `.care4`, `.venv`, credentials,
  secrets, databases, exports, coverage/cache debris, AppleDouble data, backup
  archives, and nested archives.

Evidence: `requirements.in`, `requirements.lock.txt`,
`docs/release/dependency-and-license-ledger.md`, `policies/build_manifest.v1.json`,
`scripts/check_project_metadata.py`, `scripts/check_source_hygiene.py`,
`scripts/check_source_archive.py check`,
`scripts/check_sensitive_data_policy.py`, and the fresh verification report.

## Synthetic data and end-to-end journey

- [ ] A fresh synthetic reset produces two isolated tenants and three North
  fictional candidates with deliberately different, non-ranked evidence.
- [ ] Recipient A-104 shows recipient/family provenance, reviewed facts, an
  unresolved conflict, an excluded/rejected item, consent, and immutable profile
  versions.
- [ ] The published set has eight recipient-specific scenarios and exposes
  included/excluded facts, uncertainty, compiler/version evidence, transition
  previews, and its recipient-specific assessment plan.
- [ ] Every one of the 18 published scenario graphs has a valid initial state,
  valid actions/reveals, no unreachable/dead branch, and a bounded terminal path.
- [ ] The flagship `ACKNOWLEDGE_CONCERN` branch advances and can submit through
  completion.
- [ ] C-202 has completed baseline evidence, training progress, linked practice
  retest, before/after evidence, and a current readiness basis.
- [ ] C-201 shows a completed human-reviewed assessment and accommodation-neutral
  comparison evidence without exposing private accommodation detail.
- [ ] C-203 safely shows incomplete, stale, or missing evidence.
- [ ] Neutral comparison ordering is display code only and contains no
  composite, rank, recommendation, match score, or automatic decision.
- [ ] A current redacted result is available inside Care4 under exact recipient/
  family authorization, and the owner’s publisher preview uses the same
  redacted service without impersonation.

Evidence: `apps/core/demo.py`, `scripts/demo_smoke.py`,
`tests/test_demo_end_to_end.py`, `care4/scenario_graph.py`,
`tests/test_scenario_graph_integrity.py`,
`tests/test_workforce_progress_retest.py`,
`tests/test_recipient_result_sharing.py`, and the Presenter Hub.

## Authorization, consent, privacy, and integrity

- [ ] Purpose, subject kind, collection scope, dates, notice, and authority are
  validated when grants activate and at every relevant read/write.
- [ ] Candidate participation and assessment-retention prerequisites are bound
  before start; decline exits safely; the last valid click completes atomically.
- [ ] Revocation consequences visibly distinguish blocked processing, retained
  accountability records, expired shares/downloads, and eligible queued
  deletion.
- [ ] Recipient and candidate exports are subject-complete but co-subject
  redacted, and exclude secrets, raw recipient media, other candidates, and
  unrelated family information.
- [ ] Deletion preview/execution is authorized, locked, idempotent, hold-aware,
  audited, and does not collateral-delete another subject’s shared evidence.
- [ ] Tenant and cross-recipient links fail closed at view, service, model, and
  database-constraint layers where applicable.
- [ ] Encrypted records, signed-package verification, audited downloads, chained
  audit metadata, retention, and current/superseded package semantics pass.

Evidence: consent/privacy schemas and policies, `scripts/privacy_smoke.py`,
privacy/deletion/export tests, tenant-isolation tests, `manage.py verify_audit`,
and `manage.py verify_package` through the aggregate verifier.

## Candidate simulation, assessment, and learning

- [ ] Candidate notice accept and decline, start, pause, resume, leave/abandon,
  reload/back, duplicate POST, stale revision, erased scenario, missing consent,
  revoked consent, and final completion are covered.
- [ ] The candidate page is untimed; shows Scenario N of M, natural-language
  actions, history, unscored rationale, accommodation, and recovery; internal
  IDs remain collapsed under technical details.
- [ ] Text-only operation is complete with speech unsupported, disabled,
  remote-only, ambiguous, stopped, errored, or revoked.
- [ ] Speech never autoplays; only a voice reporting `localService === true` is
  accepted; disclosure precedes exact visible/spoken text; cancellation works
  on every required lifecycle event; no audio is captured, persisted, or
  exported.
- [ ] System drafts use only structured actions/transitions and expose reason,
  rule version, uncertainty, status, and accountable disposition; free text,
  voice, speed, pause, accent, style, and accommodation use are ignored.
- [ ] Human review covers each planned criterion or explicitly records
  insufficient/not-observed evidence; second-review disagreement requires
  reconciliation; pending appeals and amendments correctly block/supersede
  packages.
- [ ] Training module content, checkpoint progress, worker completion, reviewer
  approval, retest, comparison, and readiness are linked and never presented as
  certification, causation, or suitability proof.

Evidence: simulation, speech, assessment, appeal/package, and workforce tests;
`static/js/synthetic-speech-core.js`; `static/js/local-synthetic-speech.js`;
candidate, assessment, training, retest, comparison, and package templates.

## Roles, links, forms, and interface

- [ ] Every visible seeded-role link/form is authorized for its destination and
  does not return an unexpected 403, 404, 405, or 500.
- [ ] Staff assignment returns to a staff-safe page; candidate pages require the
  actual candidate; no impersonation bypass exists.
- [ ] Organization switching is visible where multiple memberships apply.
- [ ] Presenter Hub is DEMO-only, owner/presenter-only, loopback-only, and uses
  stable server-resolved synthetic identifiers.
- [ ] Branded 400/403/404/500 recovery pages and focused, linked error summaries
  are tested.
- [ ] The interface has no essential overflow at 320 CSS px, remains readable at
  1280×720 and 1440×900, and supports keyboard focus, forced colors, reduced
  motion, 200%/400% zoom/reflow, and non-color status meaning.
- [ ] Real-browser console/network inspection and macOS browser/local-voice/
  assistive-technology checks are recorded as PASS, MANUAL, or UNAVAILABLE
  without relabeling unavailable evidence.

Evidence: role/navigation tests, custom-error tests, local CSS/templates/JS,
[manual accessibility checklist](../accessibility/manual-test-checklist.md), and
ignored synthetic screenshots/report notes when available.

## Launcher and rehearsal

- [ ] `Start Care4 Demo.command` is executable and resolves repository paths with
  spaces safely.
- [ ] `demo-ready` is read-only and labels isolated versus legacy-inspection
  scope; ambiguous legacy state is never mutated.
- [ ] `demo` uses only marker-owned `.care4/interview-demo`, never resets by
  default, bootstraps only when required, and repairs only stable synthetic
  fixtures.
- [ ] Port collision, unsupported/missing Python, absent/partial/current venv,
  browser-open failure, signal cleanup, injection attempts, absent Node,
  secret-output absence, loopback enforcement, static MIME, health, and
  Presenter Hub readiness are tested.
- [ ] Night-before reset occurred before credential viewing and authentication;
  interview-day operation required no network, install, update, reset, or
  migration.
- [ ] Presenter and Candidate stayed authenticated in two normal browser
  profiles, and the 5–8 minute script completed without copying an ID, editing a
  URL, using Django admin, or opening Terminal while screen sharing.

Evidence: `scripts/care4.py`, `Start Care4 Demo.command`,
`tests/test_demo_launcher.py`, [short demo guide](../../DEMO.md), and [interview
runbook](../operations/interview-demo.md).

## Final command evidence

Run these against the final files and record actual exit codes/counts in the
handoff. Do not reuse a stale report:

```bash
python3 scripts/care4.py bootstrap
.venv/bin/python manage.py makemigrations --check --dry-run
.venv/bin/python manage.py check
.venv/bin/python manage.py check --deploy --settings=care4.settings.production
.venv/bin/python -m compileall -q care4 apps scripts
.venv/bin/python scripts/care4.py reset-demo
.venv/bin/python scripts/demo_smoke.py
.venv/bin/python scripts/privacy_smoke.py
.venv/bin/python scripts/check_source_archive.py check
.venv/bin/python scripts/care4.py verify
.venv/bin/python scripts/care4.py doctor
.venv/bin/python scripts/care4.py demo-ready
```

The build manifest preserves `2026-07-26` as the original source-archive build
date; `last_remediation_date` records the current checkout remediation date.
Its source-tree fingerprint covers the bounded positive distributable-source
allowlist and excludes only the manifest itself, so report/runtime state cannot
enter it and manifest refresh is not self-referential.

If source or the verifier command/status set changed, establish report/manifest
freshness without inventing a result:

```bash
CARE4_DATA_ROOT="$PWD/.care4/interview-demo" .venv/bin/python scripts/update_build_manifest.py
CARE4_DATA_ROOT="$PWD/.care4/interview-demo" .venv/bin/python scripts/care4.py verify
CARE4_DATA_ROOT="$PWD/.care4/interview-demo" .venv/bin/python scripts/update_build_manifest.py
CARE4_DATA_ROOT="$PWD/.care4/interview-demo" .venv/bin/python scripts/care4.py verify
CARE4_DATA_ROOT="$PWD/.care4/interview-demo" .venv/bin/python scripts/update_build_manifest.py --check
CARE4_DATA_ROOT="$PWD/.care4/interview-demo" .venv/bin/python scripts/check_schemas.py
```

The second complete verifier run is the evidence run over the refreshed
manifest. If either final non-writing check reports staleness, refresh and rerun
the complete verifier until a `PASS` report is followed immediately by both
checks passing. Do not hand-edit a recorded command status.

The aggregate verifier runs only the read-only source-archive check. If a
source package is explicitly needed, create it once inside the private runtime
directory with
`.venv/bin/python scripts/check_source_archive.py build --output
.care4/release/care4-source-<label>.zip`. The builder refuses an existing
destination and packages only the positive source allowlist; `.care4`, `.venv`,
unrelated root files, runtime databases, exports, caches, coverage, AppleDouble
files, backups, secrets, credentials, and nested archives are excluded or fail
the gate before packaging.

The aggregate Django entry is `scripts/run_django_test_shards.py --shards=4
--settings=care4.settings.test`. Its deterministic discovery digest and exact
test/module/run/skip counts are validated into a bounded safe report summary;
raw worker output remains withheld. The coverage command records its validated
exact total separately. Four disjoint repository-local data roots are used, and
the normal coverage threshold runs only against their combined data.

Also verify the isolated interview runtime without changing it:

```bash
CARE4_DATA_ROOT="$PWD/.care4/interview-demo" .venv/bin/python scripts/care4.py demo-ready
```

- [ ] Every applicable aggregate item is `PASS`; any genuinely unavailable Mac
  browser/assistive-technology item is explicitly `MANUAL` or `UNAVAILABLE` with
  a reason.
- [ ] The final verification report records the actual timestamp, interpreter,
  commands, exit codes, results, limitations, and honest Git/archive provenance.
- [ ] The report corresponds to the final manifest and files; report/manifest
  freshness and self-reference checks pass.
- [ ] Final evidence paths are recorded as either legacy local verification
  `.care4/reports/verification-latest.json` or isolated interview evidence
  `.care4/interview-demo/reports/verification-latest.json`, matching the exact
  `CARE4_DATA_ROOT` used. Neither path belongs in a source archive.
- [ ] No known P0/P1 defect remains.

## Remaining real-deployment gates

Regardless of local-demo status, real-person use remains blocked pending
qualified employment and health-privacy counsel; Maryland and other applicable
jurisdiction review; clinical/care review; industrial-organizational and
psychometric/job-validity work; disabled-user accessibility research;
fairness/adverse-impact review; independent security assessment; and production
identity, database, concurrency, availability, monitoring, incident, key,
backup/recovery, retention/deletion, and support operations.
