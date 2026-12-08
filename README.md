# Care4

Care4 is a privacy-first, recipient-specific readiness prototype. Today’s demo uses governed representative scenarios, optional local speech, observable evidence, and human review. Exact voice modeling, validated assessment, and real deployment are roadmap items requiring the expert, legal, clinical, accessibility, and security work the accelerator would help fund.

This demo is a technical local prototype using synthetic data. It is not legal advice, a compliance determination, a clinically or psychometrically validated assessment, or a production employment system. Any real-person deployment requires qualified employment, Maryland, and health-privacy counsel plus independent job-validity, clinical, accessibility, and security review.

It turns a particular fictional care recipient's authorized routines, communication preferences, reported behavioural patterns, stressors, and safety rules into representative training and shadow-assessment simulations. It records observable caregiving decisions for human review, supports personalized training and assignment discussions, and tracks synthetic outcomes without centralizing raw sensitive data.

Care4 is not an “AI clone,” autonomous interviewer, diagnostic or clinical decision system, emergency-response system, surveillance product, or automated employment decision maker. Simulations are plausible and representative, not exact predictions. Results are decision support, require human review, are not clinically validated, and do not replace a care plan, clinical judgment, employment review, legal advice, or emergency procedures.

This repository is a local synthetic prototype for demonstrations, expert
review with fictional data, usability testing, training exercises, and
non-decisional shadow pilots. It is not production-ready.

## Safety boundary

Sign in to local Care4 and open **My voice**. Adults can read two prompts or select six for a longer voice fitting session.
They can request pronunciation feedback and hear their synthetic voice speak a sentence they type.
With private comparison enabled, a speaker can hear the same sentence from both fits. [Listening trial and results](docs/research/voice-browser-comparison.md)
Care4 runs the recognition, speech synthesis and neural voice conversion on the same device.
Private voice practice requires local model assets. The operator guide includes setup and restrictions. [My voice guide](docs/operations/self-voice-lab.md)

Only these operational modes are supported:

- `DEMO` (default)
- `TRAINING`
- `SHADOW`

In these care and assessment modes, automated hiring, rejection, assignment, diagnosis, emergency action, facial or emotion analysis, accent or personality scoring, exact voice cloning, candidate audio retention and candidate video capture, general-model training, cloud inference, and telemetry are prohibited or unavailable. `SHADOW` findings must not control employment decisions. A human remains responsible for every consequential decision.

The fictional C-201 interview supports optional English push-to-talk on loopback.
For the default interview, sign in with username `C101` and password `DemoPassword`.
For the separate fictional staff walkthrough, use `S101` and `StaffDemoPassword`.
Review the words, confirm a listed action, and play the character’s spoken reply. See the [interview instructions](docs/operations/interview-demo.md).

## What the local build provides

- Django 5.2 server-rendered application with semantic HTML, local CSS, and small vanilla JavaScript enhancements.
- Custom users, organizations, memberships, centralized role policy, and tenant-scoped application services.
- Local SQLite data under `.care4/`, tenant-specific AES-256-GCM data keys wrapped by a local master key, encrypted payload storage, and per-organization Ed25519 package signing.
- Purpose-specific consent, authority review, versioned care-recipient profiles, manual routine-interaction annotation, deterministic scenario compilation, adaptive text simulations, human-reviewed assessment, appeals, training, readiness, assignment discussion, outcomes, privacy operations, and chained audit metadata.
- Versioned JSON Schemas, ontology and rubric sources, synthetic demonstration data, verification tooling, and operator documentation.
- Explicit disabled adapter boundaries for future governed local models, transcription, care-system integration, and privacy-preserving aggregate analytics; optional browser-local non-identifying synthetic speech is a separate active presentation capability with a complete text fallback.

The implementation is deliberately local-first. It needs no API key, cloud service, hosted model, external database, message broker, analytics system, identity provider, or runtime internet access.

## Requirements

- Python 3.11, Python 3.12, Python 3.13, or Python 3.14. Python 3.10 and
  Python 3.15 are unsupported pending separate review. The machine-readable
  source of truth is `policies/runtime-support.v1.json`; Ruff and mypy retain
  Python 3.11 as their lowest-runtime syntax-analysis target.
- Local filesystem access to this repository.
- The English interview demo can use a local KittenTTS voice. See [voice setup and playback](docs/operations/local-voice.md).
- Network access to PyPI is needed only if the approved locked dependencies are not already available during bootstrap. Runtime use is offline.

Do not use real care-recipient, family, worker, candidate, health, biometric, credential, or recording data in this pilot.

Care4 is a repository-run Django application at this stage, not a wheel or
PyPI distribution. `pyproject.toml` contains tool configuration only. Use
`scripts/care4.py bootstrap` with `requirements.in`,
`requirements-dev.in`, and the exact `requirements.lock.txt`; do not invoke a
package build frontend.

## Quick start

For the interview demo on macOS, double-click **Start Care4 Demo.command** in
Finder. The launcher selects the marker-owned `.care4/interview-demo` runtime,
bootstraps only when required, never resets automatically, verifies readiness,
requires current aggregate PASS evidence, starts only on loopback, waits for
health, static, Presenter Hub, and sign-in checks, and then opens the Presenter
Hub. If port 8000 is occupied, it selects the next bounded loopback port. Stop
with `Ctrl-C` and wait for the stopped message. A failed launch records only
sanitized classifications in
`.care4/interview-demo/reports/demo-launch-latest.log`.

The first launch may need network access only to install the exact approved
dependency lock. Later runtime is offline. The launcher never prints
credentials. Read [DEMO.md](DEMO.md) before rehearsing and follow the complete
[interview runbook](docs/operations/interview-demo.md).

For the first safe local setup from the repository root:

```bash
python3 scripts/care4.py bootstrap
```

On Windows:

```powershell
py scripts\care4.py bootstrap
```

With no explicit `CARE4_DATA_ROOT`, this command creates `.venv/` and the
marker-owned `.care4/interview-demo` runtime, preserves any unrelated legacy
`.care4` database, applies migrations, creates synthetic demonstration data,
writes local credentials to
`.care4/interview-demo/bootstrap-credentials.txt`, and runs diagnostics. It
does not print the generated password. Later bare operator commands reuse that
marker-owned runtime. An explicitly configured repository-local data root is
still honored.

Inspect the credential file locally:

```bash
cat .care4/interview-demo/bootstrap-credentials.txt
```

Then run:

```bash
.venv/bin/python scripts/care4.py doctor
.venv/bin/python scripts/care4.py run
```

On Windows use `.venv\Scripts\python.exe`. The development server binds to `127.0.0.1:8000` by default. Open `http://127.0.0.1:8000/` and sign in with the generated local credential. Stop the server with `Ctrl-C`.

Do not bind to `0.0.0.0`, expose the pilot through a tunnel, or put it on an untrusted network. Unsafe host binding is refused unless the operator deliberately enables the documented override after a security review.

## Synthetic demonstration walkthrough

All demo identities and records are fictional. The seed includes two
organizations for tenant-isolation checks and three North candidates with
deliberately different, non-ranked evidence. The Presenter Hub provides the
human-readable path without pasted IDs or Django admin:

1. **Frame:** show the deterministic local prototype, fictional-data banner,
   readiness, limitations, and Vision versus working demo.
2. **Understand:** open **Demo Recipient A-104** and show recipient/family
   provenance, verified routines and communication preferences, one unresolved
   conflict, one excluded item, consent, and immutable versions.
3. **Build:** open the published eight-scenario set and trace included/excluded
   facts through a plausible scenario to the fixed recipient-specific
   assessment plan.
4. **Experience:** switch to a separate browser profile authenticated as the
   actual fictional C-201 candidate. Resume the pre-seeded paused ordinary-routine
   attempt, optionally play non-identifying local synthetic speech, then choose
   **Acknowledge concern** and show the adaptive next message/history. Text is
   authoritative and complete.
5. **Review and improve:** return to Presenter to show structured system drafts,
   accountable human review, training content/progress, linked practice retest,
   and criterion-level before/after evidence.
6. **Compare responsibly:** open **Assignment Discussion Support** and show
   C-201, C-202, and C-203 in stable display-code order with freshness,
   missingness, uncertainty, training, retest, and readiness. Care4 does not
   rank, recommend, match, hire, or assign.
7. **Respect rights:** show purpose-specific consent, retention, audit,
   privacy export/deletion preview, a synthetic outcome, and the current signed
   assessment package’s labeled publisher preview of the in-app redacted
   recipient/family result. Finish on Vision versus working demo.

Use two normal browser profiles, not impersonation: Presenter/Reviewer and
Candidate. Speech is optional presentation only; if it is unsupported,
ambiguous, remote-only, or fails, leave **Use text only** selected and continue
the identical structured path. The exact timed talk track and recovery table are
in the [interview runbook](docs/operations/interview-demo.md).

Every signed assessment remains a versioned human-reviewed result, never an AI
grade or automatic employment decision.

The same domain workflow can be exercised without a listening server:

```bash
.venv/bin/python scripts/demo_smoke.py
.venv/bin/python scripts/privacy_smoke.py
```

The privacy smoke verifies an approved scoped deletion, encrypted database and
file erasure, idempotent completion, journal recovery, and retention enforcement
using disposable synthetic artifacts. The full verifier runs it in an isolated
migrated data root so the documented demo remains intact.

## Operator commands

```bash
# Bootstrap or repair an incomplete local bootstrap safely
python3 scripts/care4.py bootstrap

# Diagnose configuration without printing secrets
.venv/bin/python scripts/care4.py doctor

# Read-only readiness check; uses isolated interview data when installed,
# otherwise inspects the legacy .care4 runtime without mutating it
.venv/bin/python scripts/care4.py demo-ready

# Prepare the marker-owned isolated interview runtime and start on loopback
.venv/bin/python scripts/care4.py demo

# Start localhost server
.venv/bin/python scripts/care4.py run

# Run the complete verification orchestrator and write the JSON report
.venv/bin/python scripts/care4.py verify

# Seed or reset synthetic demonstration records
.venv/bin/python scripts/care4.py seed-demo
.venv/bin/python scripts/care4.py reset-demo

# Enforce configured retention
.venv/bin/python scripts/care4.py enforce-retention

# Verify audit chains and signed packages
.venv/bin/python scripts/care4.py verify-audit
.venv/bin/python scripts/care4.py verify-package

# Inspect the reviewed argument contract before a tenant-key rotation
.venv/bin/python scripts/care4.py rotate-tenant-key --help

# Rewrap tenant keys during an explicitly planned master-key rotation
.venv/bin/python scripts/care4.py rewrap-tenant-keys --help

# Inspect the authorization/export arguments for an assessment
.venv/bin/python scripts/care4.py export-assessment --help

# Delete synthetic demo data
.venv/bin/python scripts/care4.py delete-demo-data
```

`reset-demo` recreates only labelled synthetic demonstration data and explicitly
rotates the generated local administrator and demonstration-candidate passwords.
Replacement credentials are written below the selected data root and are never
printed.

For the interview runtime, set
`CARE4_DATA_ROOT="$PWD/.care4/interview-demo"` for direct CLI operations. Reset
it only after `demo-ready` explicitly identifies a marker-owned isolated runtime,
and always before reading its credentials or authenticating browser profiles.
The Mac launcher never resets automatically.

Run `--help` on a command before a sensitive operation. Key rewrapping requires old and new material through the command's secure input mechanism and never echoes either key. Losing the only valid master key makes ciphertext unrecoverable; see [key loss and recovery](docs/operations/key-loss-and-recovery.md).

## Runtime layout

All runtime state is gitignored:

```text
.care4/
├── db.sqlite3                         # legacy development runtime
├── vault/
├── exports/
├── reports/
├── tmp/
├── secrets.env
├── bootstrap-credentials.txt
└── interview-demo/                    # marker-owned Mac interview runtime
    ├── db.sqlite3
    ├── vault/
    ├── exports/
    ├── reports/
    ├── tmp/
    ├── secrets.env
    └── bootstrap-credentials.txt
```

Sensitive payloads and files are encrypted before durable storage. Non-sensitive metadata remains in SQLite for indexing and governance. Audit records intentionally contain minimal pseudonymous metadata; their hash chain detects ordinary alteration but cannot make a database administrator incapable of rewriting the database and recomputing a chain.

## Verification

Run:

```bash
.venv/bin/python scripts/care4.py verify
```

The orchestrator records exact commands, exit codes, durations, bounded output
summaries, dependency versions, Git/archive state, limitations, and an overall
result under the selected data root. Once installed, a bare command uses
`.care4/interview-demo/reports/verification-latest.json`; an explicitly selected
legacy runtime uses `.care4/reports/verification-latest.json`. It must not include
decrypted profiles, responses, recordings, transcripts, assessment evidence, or
other sensitive content.

Useful focused commands are documented in the [local runbook](docs/operations/local-runbook.md). Automated accessibility checks do not establish conformance; complete the [manual accessibility checklist](docs/accessibility/manual-test-checklist.md).

## Documentation map

- Interview operation: [short Mac demo guide](DEMO.md), [minute-by-minute Fuel
  runbook](docs/operations/interview-demo.md), [vision versus working demo claim
  map](docs/product/vision-versus-demo.md), and [Fuel demo acceptance
  checklist](docs/release/fuel-demo-acceptance.md).
- Architecture: [system overview](docs/architecture/system-overview.md), [data flow](docs/architecture/data-flow.md), [sources of truth](docs/architecture/source-of-truth.md), [integration boundaries](docs/architecture/model-and-integration-boundaries.md), and [migration/PostgreSQL path](docs/architecture/migration-and-postgresql-path.md).
- Security: [threat model](docs/security/threat-model.md), [cryptography](docs/security/cryptography-and-key-management.md), [filesystem and upload safety](docs/security/filesystem-and-upload-safety.md), and [logging](docs/security/logging-policy.md).
- Privacy: [maximum-privacy architecture](docs/privacy/max-privacy-architecture.md), [data inventory](docs/privacy/data-inventory.md), [consent/retention/export/deletion](docs/privacy/consent-retention-export-deletion.md), and [recording boundaries](docs/privacy/recording-boundaries.md).
- Product and governance: [product thesis](docs/product/product-thesis.md), [workflows](docs/product/user-workflows.md), [limitations](docs/product/limitations.md), [operational modes](docs/product/operational-modes.md), [research roadmap](docs/product/research-and-validation-roadmap.md), [profile taxonomy](docs/clinical/profile-source-taxonomy.md), [scenario governance](docs/clinical/scenario-governance.md), and [rubric governance](docs/clinical/rubric-governance.md).
- Deployment: [regulatory-risk register](docs/legal/regulatory-risk-register.md), [deployment review gate](docs/legal/deployment-review-gate.md), [release gates](docs/release/readiness-gates.md), and [dependency/license ledger](docs/release/dependency-and-license-ledger.md).
- Business research: [market model](docs/business/market-model.md), [competition and moats](docs/business/moats-and-competition.md), [pricing and go-to-market](docs/business/pricing-and-go-to-market.md), [validation plan](docs/business/validation-plan.md), [pilot metrics](docs/business/pilot-metrics.md), [kill criteria](docs/business/kill-criteria.md), and [expansion](docs/business/expansion-strategy.md).

## Deployment status

Only a local demo gate can be satisfied by this repository build. Real deployment remains blocked pending clinical review, psychometric and predictive-validity evidence, independent fairness and adverse-impact review, employment and health/privacy legal review, recording and biometric counsel, an information-security assessment, manual accessibility audit, design-partner evidence, and operational hardening. See [readiness gates](docs/release/readiness-gates.md).

No open-source or commercial distribution license has been selected. See [NOTICE.md](NOTICE.md).
