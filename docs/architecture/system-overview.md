# System overview

Build context: 2026-09-03

## Scope and status

Care4 is a local-first Django monolith for synthetic demonstrations, training, expert review, and shadow-mode evaluation. It is not a production deployment and does not make employment, clinical, legal, assignment, or emergency decisions.

The active stack is Python, Django 5.2.17, server-rendered templates, semantic HTML, plain local CSS, small progressively enhanced vanilla JavaScript modules, SQLite, and the local filesystem. There is no Node.js application/runtime dependency, package-manager toolchain, SPA, CDN, external font, analytics SDK, message broker, hosted model, or required external service. When an existing Node executable is available, the repository verifier uses only Node built-ins to execute browser-logic tests; it neither runs npm nor changes runtime behavior.

## Runtime boundary

The supported modes are `DEMO`, `TRAINING`, and `SHADOW`; `DEMO` is the default. Configuration rejects unsupported or consequential modes such as `HIRING_DECISION`, `AUTO_REJECT`, `AUTO_ASSIGN`, and `CLINICAL`. The development server binds to `127.0.0.1` unless a separately reviewed unsafe-host override is deliberately enabled.

Runtime state lives below the repository-local, gitignored `.care4/` root:

- `db.sqlite3`: relational and non-sensitive index metadata plus encrypted payload envelopes;
- `vault/`: encrypted binary and package material;
- `exports/`: short-lived authorized exports;
- `reports/`: bounded operational verification reports;
- `tmp/`: installation, test, and atomic-write temporary files;
- `secrets.env`: local Django and encryption secrets;
- `bootstrap-credentials.txt`: the generated local administrative credential.

The Mac interview launcher instead selects the nested, marker-owned
`.care4/interview-demo/` runtime. `demo-ready` inspects it read-only (or clearly
labels a read-only legacy fallback when the isolated root is absent). `demo`
may prepare and repair only that validated isolated synthetic runtime, never
resets it, binds only to loopback, waits for health and static-file checks, and
opens the Presenter Hub only after those checks pass. Neither command prints
credential values.

The application manages no cloud backup. Customer or operating-system copies are outside application retention and deletion.

Care4 is a repository-run application, not a wheel or PyPI distribution. The
operator entry point is `scripts/care4.py bootstrap`; dependency sources are
the requirements files and exact lock. The canonical runtime policy is
`policies/runtime-support.v1.json`: Python 3.11, 3.12, 3.13, and 3.14 are
supported, while 3.10 and 3.15 fail closed. Ruff and mypy continue to analyze
against Python 3.11 syntax because it is the lowest supported runtime.

## Application modules

The monolith separates concerns by Django application and service boundary:

- `core`: operational mode, capability status, shared validation, safe logging,
  error handling, middleware, local status surfaces, and the
  DEMO/loopback/owner-gated Presenter Hub;
- `organizations`: custom users, UUID organizations, memberships, active-organization context, role authorization, and tenant key metadata;
- `governance`: purpose-specific consent and authority review, audit chains, privacy operations, retention, fairness/validation registry, build and capability governance;
- `care_profiles`: versioned care-recipient profiles, epistemic source items,
  conflict review, publication, routine-interaction metadata, manual
  annotations, and encrypted versioned communication-presentation styles;
- `simulations`: ontology-backed scenario generation, deterministic state
  transitions, governed expert-authored speech-presentation variants,
  encrypted derived utterance plans, sessions, candidate
  notice/accommodation paths, recipient-specific assessment plans, structured
  system drafts, rubric findings, human assessment, appeals, signed packages,
  and redacted recipient result shares;
- `workforce`: care workers, human-approved training plans, worker checkpoints,
  reviewer approval, linked practice/retests, criterion-level assessment
  comparisons, qualifications, neutral assignment discussion, readiness,
  condition-change triggers, outcomes, and local descriptive metrics.

Templates are presentation, never the authority for authorization or policy. Domain services and policies enforce behavior server-side. Versioned schemas and ontology/rubric definitions are machine-readable contracts separate from database models.

## Trust boundaries

1. **Browser to Django.** Every identifier, form value, upload, redirect target, and request method is untrusted. CSRF, authentication, active membership, role policy, tenant scoping, type/length validation, and generic not-found behavior apply.
2. **Application to SQLite/vault.** Sensitive payloads are encrypted with an organization data key. Indexing metadata is deliberately limited. Decryption binds the organization, object, type, schema, and key version through authenticated associated data.
3. **Operator to local secrets.** Bootstrap writes secrets with restrictive permissions where supported and never overwrites an existing key silently. Loss or replacement of the master key fails closed.
4. **Imported/exported content.** Imports use a strict JSON loader and closed schemas. Plaintext exports leave Care4's retention/access boundary and carry a warning. Passphrase-encrypted exports do not persist the passphrase.
5. **Presentation and future adapters.** The server validates manually entered,
   source-labelled communication characteristics, selects only a published
   expert-authored variant through closed typed predicates, and persists an
   encrypted deterministic presentation plan. Arbitrary profile text is never
   interpolated. The exact plain Unicode `rendered_display_dialogue` shown to
   the candidate is the text handed to the browser speech API; markup, SSML,
   unsafe numeric seeds, and unsupported plan versions fail closed. The browser
   may render the plan with an installed local voice.
   The English loopback demo also supports the operator-installed KittenTTS model. No audio capture, audio persistence/export,
   remote TTS, or scoring path exists. Other adapter interfaces remain disabled
   governance boundaries that receive no data and report `UNAVAILABLE`; adding
   an implementation requires a new threat, privacy, licensing, legal, and
   validation review.

## Core workflow

A reviewer creates purpose-specific consent and authority records, or a
recipient/family contributor works only within their exact recipient scope.
Authorized source-labelled profile items enter a review queue; rejected and
conflicted facts are excluded from executable personalization with a visible
rationale. Publication creates an immutable profile. A deterministic compiler
combines that authorized snapshot with published ontology, scenario, rubric,
mapping and policy versions plus an explicit seed. It emits schema-validated
scenario instances with included/excluded facts, assumptions, transitions and
safety boundaries, then derives a reviewable recipient-specific assessment
plan selecting only applicable criteria from the fixed rubric.

A care worker accepts a versioned notice and completes an adaptive
text-authoritative session through structured actions. Where the published
profile, separate speech consent/authority, organization gate, and conflict
checks allow it, the deterministic compiler derives a bounded presentation plan
for the current synthetic turn. A published presentation variant can change
vocabulary, form of address, acknowledgement, sentence/turn length, structured
unfinished-sentence presentation, or one-instruction-at-a-time phrasing only
when closed predicates match approved profile values and protected semantic
constraints pass. Unprovable or safety-critical adaptation falls back to
canonical dialogue. A repetition is presentation-only when it is already
authored into the exact digest-approved variant; no profile phrase is appended
after canonical fallback. The worker may ask the browser to speak the exact visible
rendering only through a browser-reported local voice; the choice and output are
not evidence.
Unsupported browsers, missing compatible local voices, revoked consent, or
disabled gates visibly preserve the full text route. Optional free text is
preserved as reviewer evidence and is never automatically classified or scored.
Deterministic system-drafted observations may point from a structured action and
state transition to a criterion in the published assessment plan. They ignore
free text, voice, speed, writing style and accommodation use, and remain
pending until a human accepts, amends or dismisses them. An authorized human
applies observable rubric findings with turn references and uncertainty or
explicitly records insufficient evidence. Critical prohibited-practice matches
create a review flag only. Finalization, reconciliation after second-review
disagreement, appeal response, training approval, assignment discussion and
readiness decisions all remain human actions.

Worker checkpoint completion is distinct from reviewer approval. A consent-
checked practice retest is linked to its baseline and pins the profile,
scenario-set and rubric versions; it returns through the ordinary simulation
and human-assessment path. The resulting before/after view is criterion-level
and describes missingness and version changes without a causal or competence
claim. Multi-candidate comparison uses stable display-code ordering and exposes
freshness, uncertainty and missingness without a composite, rank,
recommendation or automated decision.

Finalized assessment packages use canonical JSON, an organization Ed25519
signature, and encryption at rest. An eligible current package may support a
separately consented, least-data in-app recipient/family summary. Exact mapped
recipient/family access and the separately labeled, audited publisher preview
use the same redacted-summary service; the preview is not impersonation.
Outcome records support local descriptive aggregates only; no cross-
organization aggregation or causal claim is made.

## Security properties and limitations

Implemented design properties include tenant-scoped authorization,
authenticated encryption, package signatures, strict schema validation,
local-only operation, capability gating, minimal audit events, HTTP security
headers, bounded uploads, and explicit human review. Routine capture uses a
bounded state machine that prevents simultaneous permission requests, rejects
late permission results, limits cumulative client-side chunks to 15 MiB, and
performs idempotent lifecycle cleanup. Private-file writes close temporary
descriptors, fsync before promotion, enforce restrictive POSIX modes, remove
promoted files if pre-metadata or metadata work fails, and surface an explicit
integrity failure if cleanup itself cannot complete.

Canonical repository JSON, local configuration, operator inputs, bootstrap
credentials, encrypted vault files, and encrypted privacy exports are consumed
through one bounded regular-file reader. On POSIX it opens the trusted root and
every relative parent through directory descriptors, requires no-follow
semantics, opens the final file without following links, bounds reads before
and during consumption, and compares the opened object’s device, inode, type,
and size before and after reading. Tenant ciphertext bounds are derived from
authenticated metadata plus the AES-GCM tag and remain subject to a strict
global maximum. Windows uses standard-library reparse checks, root confinement,
and pre/open/post identity comparison; independent Windows filesystem testing
is still required and POSIX-equivalent race protection is not claimed.

Verification now independently checks repository metadata, intended source
hygiene, JavaScript syntax, and executable speech/capture behavior. Node tests
exercise dependency-injected browser logic without npm or network access.
Those tests do not prove a particular browser, operating-system voice, or
assistive-technology combination. `git diff --check` remains a tracked-diff
check and does not cover this still-untracked greenfield source tree; the
source-hygiene checker supplies the independent inventory-wide check.
The bounded remediation decisions and compatibility rules are recorded in
[ADR 0007](../decisions/0007-audit-remediation-contract-hardening.md).

These controls do not make a compromised local administrator harmless, prevent an authorized person from viewing data and copying it, delete external backups, establish clinical or legal validity, or establish production security. SQLite provides limited concurrency compared with a production database. A production deployment requires the blocked gates in [release readiness](../release/readiness-gates.md).
