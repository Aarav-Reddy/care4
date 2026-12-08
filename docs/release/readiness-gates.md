# Release and readiness gates

Build context: 2026-09-03

Passing a lower gate does not satisfy a higher gate. Evidence is version-, configuration-, organization-, jurisdiction-, population-, construct-, and time-specific.

## Gate 1 — local synthetic demo

Current status: `CONDITIONALLY SATISFIABLE`.

Automated local-demo evidence is valid only when the current build manifest and
latest verification report record a fresh successful run after the most recent
code/schema/migration change. Final satisfaction also requires operator
diff/walkthrough review and a host environment that permits the
localhost-only server process to bind its loopback socket.

Required:

- repository bootstrap from the exact lock;
- migrations and synthetic seed;
- marker-owned isolated interview runtime, generated local login, read-only
  `demo-ready`, and the supervised Mac launcher with localhost-only bind,
  health/static/Presenter/sign-in checks, strict current aggregate evidence,
  bounded port fallback, sanitized launcher diagnostics, and clean shutdown;
- two-tenant authorization/isolation tests;
- encryption/audit/signature/schema/capability/retention checks;
- deterministic scenario and end-to-end smoke;
- exhaustive bounded graph validation for every reachable branch in all 18
  published templates, including the flagship acknowledge-concern path;
- three fictional candidates reusing one profile/scenario set, accountable
  human assessment, module/checkpoint progress, linked practice retest,
  criterion-level before/after evidence, current readiness basis, and a neutral
  non-ranking comparison;
- exact recipient/family-scoped in-app redacted result access plus a separately
  labeled authorized publisher preview that uses the same redaction service and
  does not impersonate the family viewer;
- governed communication-style and deterministic encrypted utterance-plan
  schema/domain checks, including plan schema 2.0 JavaScript-safe seeds and
  explicit staleness of historical current schema 1.0 plans, independent
  per-characteristic provenance editing, and preservation of unchanged
  reviewer attribution, authenticated creation attribution, and authorized
  legacy-draft projection/upgrade;
- published expert-authored speech-variant catalog plus the exhaustive
  independent safety policy for all 18 current template/category pairs,
  closed applicability and ordered semantic constraints, canonical fallback,
  no post-selection canonical repetition, exact visible/spoken plain text, and
  SSML/markup rejection checks;
- browser-local speech implementation check with executable Node built-in
  syntax/behavior tests and a complete text fallback;
  browser/device support and installed local voices remain unavailable to
  server-side verification;
- executable bounded routine-capture state-machine tests for permission races,
  lifecycle cleanup, 120-second/15 MiB bounds, construction/recorder failure,
  five-second stop-finalization watchdog, and no stale stream/file state;
- bounded no-follow regular-file tests for canonical/configuration inputs and
  tenant vault/export ciphertext, including parent/final links, special files,
  size/identity change, descriptor cleanup, digest and AEAD enforcement;
- private atomic-write failure-injection tests covering descriptor/temp cleanup,
  fsync/promotion/permission/database failures, promoted-file cleanup, and
  explicit cleanup-integrity failures;
- repository project-metadata and source-hygiene checks independent of package
  building and Git tracking; `git diff --check` must be labelled tracked-only
  while the source tree is untracked;
- canonical runtime-policy checks for Python 3.11–3.14; policy tests are not a
  substitute for executing the suite under each available interpreter;
- manual offline browser check for no autoplay/remote fallback/network request,
  audible-before-content disclosure, local-only voice selection, controls and
  cancellation, language behavior, no audio artifact, and text-only completion;
- complete verification report with limitations;
- no real personal data, secrets, runtime artifacts, or environment files tracked;
- manual operator review of the full diff and demo walkthrough.

If Node is absent, browser-JavaScript verification is `UNAVAILABLE` and this
gate is not fully evidenced. Passing fake-browser tests still leaves real
browser/device, local-voice, permission, lifecycle and assistive-technology
confirmation manual.

This gate permits synthetic local demonstration only. A passing demo is not product, clinical, employment, legal, fairness, or production validation.

## Gate 2 — internal expert review

Current status: `BLOCKED`.

Requires all Gate 1 evidence plus independent clinical/care review of taxonomy,
ontology, 18 scenario categories, safety boundaries, escalation, medication
scenarios and rubric; expert linguistic/clinical review of the speech-variant
catalog and the limits of its protected semantic checks; accessibility
specialist review of interfaces, including optional local-speech controls,
local-voice unavailability, pronunciation/language behavior, and text
equivalence; privacy/security architecture review; resolved serious findings;
and a documented author/reviewer governance process. Synthetic content only
unless a separate real-data gate is approved.

## Gate 3 — design-partner shadow

Current status: `BLOCKED`.

Requires prior gates plus three to five suitable design partners; exact non-decisional protocol; current legal/privacy/recording/employment analysis; participant notice/consent/authority/accommodation/appeal; data protection/fairness assessments; host/identity/backup/incident hardening; real tenant isolation/security test; outcome and missingness plan; independent oversight; and explicit confirmation that findings do not influence employment.

Shadow mode is not automatically exempt from law.

## Gate 4 — training pilot

Current status: `BLOCKED`.

Requires prior applicable evidence plus clinically reviewed training content, accessible/equivalent delivery, human plan approval, supervisor/support process, outcome definitions, complaints/adverse-event monitoring, privacy rights operations, design-partner agreement, and evidence that the process is respectful and useful. Completion remains non-certifying.

## Gate 5 — assessment validation

Current status: `BLOCKED`.

Requires:

- job analysis and construct definition;
- independent industrial-organizational psychology review;
- clinical scenario/rubric validity review;
- test–retest reliability;
- expert inter-rater evidence;
- construct validity;
- predictive or incremental validity for any claim;
- accessible/equivalent-interface validation;
- adverse-impact and independent fairness analysis;
- adequate sample, denominators, missingness and uncertainty;
- human decision, accommodation, appeal and correction governance;
- current employment/AI/privacy legal review;
- independent security assessment.

No overall empathy/personality/suitability score or automatic decision is authorized even if this gate is later evaluated.

## Gate 6 — production deployment

Current status: `BLOCKED`.

Requires all prior applicable gates plus production architecture, database/concurrency validation, approved identity/MFA/rate limiting, network isolation/TLS, key custody/recovery, encrypted backup/restore/disaster recovery, monitoring without sensitive content, incident/breach operations, retention/deletion reconciliation, capacity/availability testing, dependency/SBOM/provenance/license review, penetration test/remediation, accessibility audit, customer contracts/support, data residency/transfers, insurance, release/rollback, and jurisdiction/customer-specific specialist sign-off.

## Explicitly incomplete

This build does **not** mark complete:

- clinical validation;
- psychometric validation;
- predictive or incremental validity;
- test–retest or inter-rater evidence;
- fairness validation or bias audit;
- adverse-impact analysis;
- legal review;
- HIPAA compliance;
- EU AI Act compliance;
- NYC Local Law 144 compliance;
- Colorado/Illinois compliance;
- accessibility conformance/certification;
- penetration testing or independent security assessment;
- design-partner or willingness-to-pay evidence;
- production readiness.

## Gate records

Every gate decision records build and schema/ontology/rubric/policy versions, operational mode, customer/population/jurisdiction, evidence links/digests, reviewer and competence, date/expiry, open risks, decision, conditions, and rollback/stop criteria. A later material change reopens affected gates.
