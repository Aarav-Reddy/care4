# ADR 0007 — Audit remediation contract hardening

Date: 2026-07-27  
Amended: 2026-07-30 after final audit correction  
Status: Accepted for the local pilot

## Context

An independent repository audit confirmed nine bounded defects:

1. `pyproject.toml` declared a nonexistent build backend and distribution
   metadata even though Care4 is a repository-run application.
2. Python support was duplicated and incorrectly excluded Python 3.14.
3. the initial speech plan bounded pace/pause/repetition but did not safely
   implement reviewed vocabulary and conversational variants;
4. its browser-visible deterministic seed exceeded JavaScript's exact integer
   range;
5. plain-text-only speech relied on incomplete enforcement;
6. speech tests asserted source markers instead of executing behavior;
7. routine capture had permission/lifecycle races and unbounded client chunks;
8. private atomic writes were not failure-complete after every promotion and
   metadata failure; and
9. the canonical verifier did not independently check project metadata,
   executable browser logic, or untracked-source hygiene.

This decision remediates only those confirmed defects. It does not change
assessment constructs, human review, tenant isolation, consent, encryption,
retention, or prohibited capability boundaries.

The 2026-07-30 correction preserves this architecture while tightening six
confirmed edges: mixed per-characteristic provenance authoring; an independent
exhaustive speech semantic-safety policy; bounded no-follow canonical and
ciphertext reads; non-mutating source-scoped hygiene; deterministic
case-insensitive and ambiguity-safe local voice selection; and a separate
five-second recording stop-finalization watchdog.

## Decision

### Repository and runtime contract

Care4 makes no wheel or PyPI-distribution claim. `pyproject.toml` contains only
tool configuration; there is no `[build-system]`, `[project]`, replacement
backend, `setup.py`, or packaging dependency. Requirements inputs/lock,
operator bootstrap, `NOTICE.md`, and the dependency ledger are the setup
sources.

`policies/runtime-support.v1.json` is the sole machine-readable runtime policy.
A standard-library helper validates it and drives discovery, bootstrap,
diagnostics and doctor behavior. Python 3.11 through 3.14 are supported; 3.10
and 3.15 fail closed pending review. Existing `.venv` and lockfiles are not
changed.

### Governed speech presentation

The version 1.1 expert-authored catalog under
`ontology/v1/speech_presentation_variants.json` supplies only reviewed
candidate-visible/spoken variants. Selection is deterministic and uses stable
ordering plus closed typed predicates over approved, verified,
non-speculative communication characteristics. No arbitrary expression or
profile interpolation exists. Protected literal and semantic-category checks
fail closed to canonical dialogue and do not claim complete semantic
equivalence.

Communication style schema 1.1 separates the descriptive
`observed_unfinished_sentence_pattern` note from
`unfinished_sentence_presentation_mode` (`NONE`, `TRAILING_OFF`,
`SELF_INTERRUPTION`, or `SHORT_RESTART`) and gives the latter independent
provenance, verification, reviewer and simulation-use control.
The authoring/editor UI now persists these controls independently for all
characteristics in one encrypted draft. An explicit shared-provenance action
is optional; unchanged reviewer attribution survives a no-op edit, while only
a changed value or provenance policy is attributed to the authenticated
editor. Playback rate inherits pace provenance and the latency range shares one
record.
Newly authored provenance is rebound at the domain boundary to the
authenticated actor rather than trusting a submitted reviewer identifier.
Legacy 1.0 drafts receive a non-persisted safe edit projection and upgrade only
on authorized save; the newly added structured presentation field is
independent, unattributed until save, and disabled rather than copied from the
observation note.

Utterance plan schema 2.0 records catalog/variant versions, base/rendered
dialogue digests and canonical fallback reason. Its deterministic seed is a
non-boolean integer no greater than `9_007_199_254_740_991`; the full SHA-256
derivation ID remains the higher-entropy identity. Existing current schema 1.0
plans become `STALE` with `PLAN_CONTRACT_V1_JS_UNSAFE_SEED`; ciphertext is
preserved for authorized history and is not rewritten.

Only bounded plain Unicode can reach `SpeechSynthesisUtterance`. Markup,
XML/HTML/SSML, processing instructions, declarations, control characters, lone
surrogates, HTML/XML character references, voice names and voice URIs fail
closed. The exact
`rendered_display_dialogue` visible to the candidate is the exact text
scheduled for speech.

### Browser state machines

Speech and routine capture logic are isolated behind dependency-injected cores
that run without a bundler. An existing Node executable, when available,
executes syntax checks and behavioral tests using only `node:test`,
`node:assert`, and deterministic fakes. No npm package, browser binary, network
request, model, voice or media dependency is introduced.

Routine capture explicitly models idle, requesting, recording, stopping,
review, discarded and failed states. Start is disabled before permission
request, an operation generation prevents a late result from reviving discarded
capture, cleanup is idempotent, every track/timer/stale file is cleared, and
cumulative chunks cannot exceed 15 MiB. The server remains authoritative for
all consent, context, type and upload validation.
Entering `STOPPING` starts a separate five-second watchdog. Missing final
events, watchdog creation failure, or invalid finalization invalidate the
generation, discard chunks and file input, clear both timers and references,
stop all tracks, enter `FAILED`, and make late events incapable of attaching a
file or restoring readiness.
Successful finalization also retires its operation generation before exposing
`READY_FOR_REVIEW`, so a late recorder or stream error cannot erase or replace
the prepared file.

### Failure-complete private writes

Sensitive private-file promotion closes the temporary descriptor on every path,
removes temporary files on failure, fsyncs file data before replacement,
enforces restrictive POSIX permissions, and synchronizes the parent directory
where supported. A later permission or metadata failure removes the promoted
destination and synchronizes cleanup. Cleanup failure raises a specific
integrity condition and cannot produce success or false `READY` metadata.
Windows uses the nearest supported handle/atomic-replace behavior without a
claim of POSIX mode semantics.

### Independent verification

The canonical verifier adds:

- a project-metadata check for false packaging claims, tool tables,
  runtime-policy/documentation consistency and setup-source presence;
- a browser-JavaScript check that locates Node, applies a timeout, runs
  `node --check` and executable built-in tests, or reports `UNAVAILABLE`; and
- a source-hygiene check that walks intended source independently of Git and
  rejects unsafe symlinks, secret/runtime/cache/binary/media artifacts,
  malformed text, whitespace/newline defects, oversized assets and unexpected
  executable bits.

`git diff --check` is retained but is explicitly tracked-diff-only while the
greenfield repository remains untracked.

Source hygiene is intentionally source-scoped and read-only: it examines only
the declared source roots, never moves/quarantines/deletes content, and reports
unknown unrelated root entries only as a bounded count warning. Canonical and
sensitive reads use one trusted-root/relative-path helper. POSIX performs
descriptor-relative no-follow traversal and bounded regular-file identity
checks; Windows adds reparse/root-confinement and identity checks without a
claim of POSIX equivalence.
The checker rejects a source symlink without resolving or opening its target
and reads regular source files through the same bounded descriptor-based
helper, with post-read identity and size comparison.

Canonical-only and fallback dialogue cannot receive a post-selection
repetition. A repetition is reportable only when it already appears in the
exact policy-approved expert-authored variant. Missing semantic-policy context
rejects a variant outright; category-name heuristics are not an authorization
path.

## Alternatives rejected

- Adding a replacement build backend or packaging manifest would create an
  unauthorized distribution contract.
- Silently widening all Python versions would remove the explicit review
  boundary.
- Arbitrary substitution, templating or generative rewriting would permit
  profile text to alter safety meaning.
- Keeping 63-bit JSON seeds would preserve cross-language rounding risk.
- Escaping SSML instead of rejecting it would still hand markup-like text to an
  implementation-dependent speech engine.
- Source-string assertions alone cannot establish state-machine behavior.
- Installing browser automation/npm packages would violate the bounded
  dependency and offline architecture.
- Leaving promoted files for later cleanup could create orphaned sensitive
  content or false-ready exports.

## Compatibility, migration and rollback

The additive migrations are:

- `care_profiles.0009_communication_style_schema_1_1`; and
- `simulations.0006_utterance_plan_contract_v2`.

Historical style schema 1.0 content remains readable; new writes use 1.1.
Historical plan ciphertext remains readable for authorized review but old
current plans are stale. Regeneration follows the normal consent, authority,
profile, scenario and organization gates. Rollback must retain the stale marker
and historical ciphertext or provide a tested compatible reader; it must not
make an unsafe v1 plan current, discard provenance, re-enable arbitrary text,
or replace local speech with a remote service.

Source rollback can remove the optional variant path and return to canonical
text presentation. Data rollback is not implemented as destructive deletion.
Private-file failure recovery remains journal/incident-led when cleanup reports
an integrity failure.

## Safety, privacy and evidence limits

Presentation stays irrelevant to automatic findings, training, readiness,
assignment ordering and outcomes. Exact voice cloning, voiceprints, remote TTS,
candidate audio, raw-recipient playback and generated-audio export remain
prohibited. No generated audio is stored.

Executable Node tests establish deterministic behavior of injected JavaScript
cores, not full browser compatibility, browser-vendor network behavior,
installed local-voice quality, `MediaRecorder` interoperability, permission
prompts, or assistive-technology accessibility. Protected semantic constraints
do not prove full equivalence. Actual execution on Python 3.14 is evidence only
when a 3.14 interpreter is present. This remediation does not establish
production readiness, clinical/psychometric/predictive validity, fairness,
legal compliance, security certification, or WCAG conformance.
