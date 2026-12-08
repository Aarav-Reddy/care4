# Sources of truth

Build context: 2026-09-03

Care4 deliberately separates authoritative contracts, persisted state, encrypted content, derived views, and human decisions.

| Concern | Canonical source | Derived consumers | Rules |
|---|---|---|---|
| Python runtime support | `policies/runtime-support.v1.json`, validated by the standard-library runtime-policy helper | bootstrap interpreter discovery, diagnostics, doctor, metadata checker, tests and operator documentation | exactly Python 3.11–3.14 are supported; 3.10 and 3.15 fail closed; Ruff/mypy target 3.11 as the minimum syntax baseline |
| Repository setup and dependency resolution | `requirements.in`, `requirements-dev.in`, `requirements.lock.txt`, `scripts/care4.py bootstrap`, `NOTICE.md`, and the dependency/license ledger | bootstrap and repository verification | Care4 is repository-run, not a wheel/PyPI distribution; `pyproject.toml` contains tool configuration only and declares neither a build backend nor `[project]` distribution metadata |
| Interview-demo runtime and launch | `scripts/care4.py demo-ready`, `scripts/care4.py demo`, and `Start Care4 Demo.command` | marker-owned `.care4/interview-demo`, strict current aggregate evidence, loopback server, health/static/Presenter/sign-in checks, and sanitized diagnostics | bare `demo-ready` is read-only and labels isolated versus legacy inspection; only a marker-owned in-repository isolated root may be prepared or repaired; launch never resets, prints credentials, retains raw server output, or opens a browser before live readiness succeeds |
| Operational modes and capabilities | `policies/capabilities.v1.json` | startup validation, doctor, UI, policy checker | unsupported modes fail closed; UI cannot enable a prohibited capability; browser-local speech records server-untestable runtime support and the active text fallback separately from implementation status |
| Data structures | closed JSON Schemas under `schemas/v1/` | imports, exports, services, test fixtures | unknown fields and unsupported versions fail; database models are not substitutes |
| Care vocabulary and transitions | `ontology/v1/scenario_ontology.json` | compiler, simulation state engine, review UI | only published templates assign; old assigned versions remain pinned |
| Assessment constructs | `ontology/v1/rubric.json` | findings UI, package builder, training suggestion | no composite suitability, empathy, personality, accent, or emotion score |
| Recipient-specific assessment applicability | immutable published `AssessmentPlanSnapshot` content, deterministically derived from one published scenario set/profile and the fixed rubric | finding form, system drafts, review coverage and signed package | the plan selects only existing human-authored criteria and records inclusion/exclusion reasons, fact provenance, uncertainty, versions and digest; it never invents a criterion or establishes validity |
| Authorization | centralized server-side policy plus authenticated active membership | views and services | tenant IDs and object UUIDs from requests are never authority |
| Consent and authority | versioned consent/authority records | recording, profile use, scenario generation, retention/export/deletion | revocation is irreversible; a later grant is a new record |
| Candidate simulation disclosure | `candidate-notice-1.1` text in the simulation service plus its SHA-256 digest | notice acceptance and session-start guard | both current version and digest must match; changing the disclosure invalidates stale acceptance rather than silently widening it |
| Profile facts | immutable published profile version with source-labelled items | scenario compiler and reviewer displays | reports never become observed facts; speculation excluded by default |
| Communication presentation characteristics | encrypted immutable published communication-style version bound to one exact published profile and speech-purpose consent | deterministic utterance-plan compiler and human review UI | every characteristic retains its own epistemic source, verification, reviewer and use flag; speculation/conflict/rejection is excluded |
| Speech-presentation variants | `ontology/v1/speech_presentation_variants.json`, validated by `schemas/v1/speech-presentation-variant.schema.json` | deterministic utterance-plan compiler | only `PUBLISHED`, non-retired, exact-template/version/base-dialogue entries may be selected; applicability is a closed typed predicate set; variant text is expert-authored rather than interpolated from profile free text |
| Speech-presentation semantic safety | `policies/speech-presentation-safety.v1.json`, validated by `schemas/v1/speech-presentation-safety.schema.json` | variant selector and repository policy verification | all 18 current template/version/category tuples are explicit; only ordinary-routine and communication-difficulty permit reviewed variants; exact ontology/catalog/base/rendered digests, independent semantic atoms, and ordered automatic factual signatures must all agree or canonical dialogue is used |
| Simulation history | assigned scenario snapshot, append/optimistic turn state, and immutable revision-bound control-request metadata | start, pause, resume, abandon, assessment evidence, package | each successful control token changes state and emits audit metadata once; a replay is inert, a conflicting/stale request fails safely, and a superseding definition never rewrites an attempt |
| Spoken presentation | original scenario dialogue and state remain authoritative; the encrypted `SyntheticUtterancePlan` version 2.0 is a deterministic derived artifact | visible presentation text and browser-local speech controller | the exact plain rendered text displayed equals the text spoken; the browser seed is a non-boolean safe integer no greater than `9_007_199_254_740_991`; presentation cannot alter state, rubric, evidence, assessment, readiness, assignment, or export; no audio is persisted |
| System-drafted observation | immutable `SystemDraftObservation` source/rule metadata plus encrypted draft and one audited human disposition | assessment-review workspace only | derives only from a structured action and state transition under a selected plan criterion; free text, voice, speed, writing style and accommodation are excluded; it is never a finding until a human accepts or amends it |
| Consequential finding | finalized human assessment and amendments | package, training suggestion, readiness, assignment discussion | simulation output and system drafts are evidence, not the decision; selected criteria need a human finding or explicit not-observed state |
| Signed accountable record | canonical signed package bytes plus key version | display, verification, export | verification is required; derived HTML is not authoritative |
| Training and linked practice | human-approved `TrainingPlan`, pinned catalog content, `TrainingModuleProgress`/checkpoints and `PracticeRetest` | worker training view, reviewer approval, comparison and readiness | worker completion and reviewer approval are distinct; retest reuses pinned profile/scenario/rubric versions and ordinary consent, simulation and assessment paths |
| Before/after evidence | current encrypted `AssessmentComparison` for one completed retest | reviewer and worker comparison views | criterion-level descriptive differences include missingness and version change; no causal, competence, fit or employment claim |
| Redacted recipient result | current encrypted `RecipientResultShare` tied to an eligible current human-finalized package and exact recipient/candidate sharing grants | exactly mapped recipient/family view and separately audited publisher preview | least-data in-app projection only; no email/delivery claim, accommodation detail, raw rationale/media/profile, unreviewed draft, internal hash or other candidate |
| Retention/deletion state | policy records and deletion-result state machine | scheduled command and privacy UI | “hidden” is not deleted; partial failures remain visible |
| Audit integrity | per-organization ordered canonical audit events | doctor, UI, CLI verification | hash chain detects changes but is not administrator-proof |
| Build evidence | build manifest and current verification report | release/readiness review | the manifest preserves the original archive build date separately from the latest remediation date and fingerprints every path/content pair in the positive distributable-source allowlist except the manifest itself; runtime/report paths are outside that allowlist; project-metadata, source-hygiene, schema/policy, and executable browser-JavaScript checks are first-class commands; `git diff --check` covers only tracked diffs and is not evidence about the untracked source tree; a report is evidence for one exact checkout, not enduring certification |
| Canonical and sensitive file reads | fixed trusted root + normalized internal relative path + canonical size policy; tenant files additionally use generated basename and encrypted metadata | configuration, schema/policy loaders, doctor/UI capability views, scenario services, operator CLI, vault/export decryptors | bounded regular-file reads fail closed on links, special files, traversal, oversize, or opened-object identity/size change; digest and AEAD checks remain authoritative for ciphertext |

## Authority hierarchy

Operator instructions and the repository contracts govern development. At runtime, policy and versioned machine-readable sources govern application behavior. Free text from a profile, candidate, upload, model, comment, generated artifact, or documentation cannot override those rules.

## Version and lifecycle rules

- Every persisted/exported structured record carries a schema version.
- Profiles, notices, ontology, scenarios, rubrics, policies, keys, packages, and build evidence carry domain versions where applicable.
- Publishing creates an immutable artifact. Editing creates a new draft.
- Completed or in-progress work remains tied to its original snapshots.
- Unknown future versions fail with an explicit unsupported-version response.
- Supported old versions require an explicit reader or migration; no silent coercion.
- A mutable communication-style schema 1.0 draft is projected in memory for
  editing and upgraded to 1.1 only on an authorized, revision-checked save.
  Existing provenance remains attributable; the newly introduced structured
  unfinished-sentence field begins independently disabled and is attributed on
  save. Published historical records are not rewritten.
- Historical utterance-plan schema 1.0 records remain encrypted/readable for
  authorized review but are `STALE` with
  `PLAN_CONTRACT_V1_JS_UNSAFE_SEED`; only a newly authorized schema 2.0 plan can
  be current.
- Rollback is by code/configuration rollback plus compatible data readers or a tested migration reversal, never by editing history in place.

## Schema producer and consumer registry

The `schemas/v1/*.schema.json` files are Draft 2020-12 closed contracts. Current support is schema version `1.0` unless the individual schema says otherwise. `additionalProperties: false` defines unknown-field rejection. The schemas define required fields, string/item/numeric bounds, enums, UUIDs and UTC timestamps; the strict loader additionally rejects duplicate keys, malformed UTF-8/lone surrogates, non-finite values, excessive document size/nesting, ambiguous types, and unsupported versions.

| Contract | Producer | Consumer |
|---|---|---|
| Care-recipient profile / source item | profile intake, review/publication service | scenario compiler, privacy export, reviewer UI |
| Communication-style profile | manual style intake and authorized publication service | utterance-plan compiler, privacy lifecycle, and strict authorized profile export while both exact purpose grants remain effective |
| Speech-presentation variant | expert-reviewed repository catalog | utterance-plan compiler only; never assessment logic |
| Consent grant | consent/authority workflow | point-of-use policy, privacy center/export/deletion |
| Routine annotation / media metadata | manual annotation and gated upload service | profile review, retention, separate authorized export |
| Ontology version / scenario template | governed repository definitions and expert publication | compiler, scenario library/review |
| Generated scenario instance | deterministic compiler | assignment, simulation engine, assessment/package |
| Recipient-specific assessment plan | deterministic assessment-plan compiler plus authorized publication | criterion-restricted system drafts, human findings, review coverage and package |
| Rubric | governed repository definition | assessment review and training suggestion |
| Simulation session | session state service | resume, reviewer evidence, package builder |
| System-drafted observation / disposition | deterministic structured-transition rule and authorized human review | assessment finding only after explicit acceptance or amendment |
| Synthetic utterance plan | deterministic presentation compiler | candidate visible presentation and browser-local speech controller only; schema 2.0 carries catalog/variant versions, base/rendered dialogue digests and canonical fallback reason |
| Assessment package | authorized finalization/package service | signature verifier, UI and export |
| Training module catalog / plan / progress | governed module source, human plan approval, worker checkpoints and separate reviewer approval | linked practice/retest and readiness |
| Practice retest / assessment comparison | consent-checked pinned retest service and completed human assessment | criterion-level before/after display and readiness basis |
| Readiness record | authorized readiness review service | readiness UI and assignment discussion |
| Redacted recipient result | current eligible human-finalized assessment/package plus exact sharing grants | recipient/family view and separately audited publisher preview |
| Assignment-support review | human assignment reviewer | accountable display/export; never automatic assignment |
| Outcome observation | authorized follow-up service | within-tenant descriptive dashboard/export |
| Aggregate fairness input | permission-controlled strict import | separate descriptive fairness registry only |
| Audit event | append-only audit service | CLI/doctor/UI verifier and permitted metadata export |
| Privacy export | authorized privacy export service | requester download/validation |
| Deletion result | deletion executor | privacy center, retry/reconciliation |
| Verification report | verification orchestrator | operator/release review |
| Build manifest | build/release process | reproducibility and readiness review |
| Capability manifest | policy maintainer | startup, doctor, UI, forbidden-capability checker |
| Data inventory | privacy policy maintainer | retention/export/deletion governance and checks |
| Runtime-support policy | release maintainer | standard-library runtime helper, bootstrap/doctor, metadata checker and documentation consistency tests |

Imports with a supported older version require an explicit version-specific parser/migration that validates before conversion and preserves the original/version evidence. A future version is rejected rather than partially read. Rollback restores the prior compatible producer/consumer pair and never silently discards newly required fields. Canonical JSON uses UTF-8, sorted object keys, semantic array order, finite numbers, normalized UTC timestamps, and no ambiguous coercion; the signed package contract additionally verifies canonical bytes before acceptance.

## Derived data

Dashboards, matrices, caches, list pages, readiness indicators, and exported renderings are derived views. They must be regenerable from the canonical records and must never silently become authoritative. Neutral ordering avoids an implied hidden ranking. Descriptive aggregates carry denominators, missing data, date ranges, and limitations.

## Human authority

Care4 records claimed representative authority and the customer reviewer who accepted or rejected it. It does not determine legal authority. It supports but does not make employment, assignment, clinical, emergency, or legal decisions. Human review outcomes must identify the reviewer, basis, uncertainty, versions, and any override or amendment.

## Change procedure

A contract change must identify producers and consumers, preserve or explicitly version compatibility, update schemas/ontology/rubrics/tests/documentation, define migration and rollback, test malformed and unsupported versions, and retain auditability. Updating a Django model alone is insufficient.

## Verification sources

`scripts/check_project_metadata.py` rejects false package-build claims,
malformed required tool tables, setup-source drift, runtime-policy/documentation
disagreement, a missing dependency ledger, and loss of the `NOTICE.md`
distribution warning. `scripts/check_source_hygiene.py` walks intended source
independently of Git tracking and rejects unsafe symlinks, runtime/secret/cache
artifacts, binary/media surprises, NULs, whitespace/newline defects, oversized
assets, and unexpected executable bits. `scripts/check_browser_js.py` uses an
existing Node executable, a bounded timeout, `node --check`, and Node built-in
behavioral tests; if Node is absent it reports `UNAVAILABLE` rather than
installing it or fabricating a pass.

`scripts/update_build_manifest.py` computes a deterministic domain-separated
fingerprint over the same bounded positive source allowlist. It excludes only
`policies/build_manifest.v1.json`, preventing the manifest from hashing itself;
`.care4`, reports, runtime state, `.venv`, Git metadata, and unrelated root files
are outside the allowlist. `--check` recomputes all manifest evidence without
creating a temporary file or writing the manifest. The schema checker is omitted
from the report-status projection because it validates that projection itself.
When the verifier command/status set changes, reach a truthful fixed point by
refreshing from the current report, running the complete verifier, refreshing
from that new report, and rerunning the complete verifier. A final non-writing
manifest check must pass without another source edit.
