# Data flow

Build context: 2026-09-03

This document describes the implemented local-pilot flow and identifies future boundaries separately. Every actor and record is tenant scoped; pseudonymous UUIDs are used within accountable records.

## Profile and consent

1. An authenticated organization member selects an active organization from server-held membership context.
2. Purpose-specific consent and claimed authority are recorded separately under
   the canonical purpose × subject-kind × collection matrix. An authorized
   customer reviewer, not Care4, decides whether claimed representative
   authority is accepted. Recipient self-contributors and authorized family
   contributors remain limited to their exact recipient scope.
3. Profile contributions are normalized and validated, labelled by epistemic source, then encrypted with the active organization data key.
4. Non-sensitive UUID, state, version, and relationship metadata is stored in SQLite. Sensitive content is stored as authenticated ciphertext in SQLite or the vault.
5. Conflicts remain visible. Safety-relevant unresolved conflicts can block publication. An authorized reviewer publishes an immutable version.
6. Audit append records only action code, pseudonymous IDs, sequence, result, version metadata, and hash-chain fields.

No profile text is sent to a network service, telemetry destination, or model provider.

## Routine interaction

The ordinary demo path stores manually entered structured annotations without raw media. If recording is deliberately enabled, all gates must pass: global feature flag, organization privacy-administrator enablement, active purpose-specific consent, accepted authority review, visible disclosure, permitted context, and operator/third-party attestations.

Browser capture never autostarts. Its client state machine moves through
`IDLE`, `REQUESTING_PERMISSION`, `RECORDING`, `STOPPING`,
`READY_FOR_REVIEW`, `DISCARDED`, and `FAILED`. Start is disabled before
permission is requested, an operation-generation guard rejects late or
superseded permission results, and every returned track is stopped on discard
or lifecycle cancellation. Cumulative chunks are bounded at 15 MiB: crossing
the limit discards the chunks, clears the file control and timers, stops all
tracks, and prevents submission. The 120-second maximum remains.

A confirmed, bounded upload is held in memory, independently checked for size,
declared MIME, extension, magic bytes, purpose, consent, tenant, and state,
encrypted, and atomically moved under a generated vault name. The original
browser filename is not a storage path. Raw media is not sent to candidates,
models, analytics, or ordinary exports.

## Scenario generation

The compiler receives identifiers for a published profile snapshot, published ontology/rubric/template versions, categories, difficulty distribution, explicit seed, and operational mode. Services re-fetch and authorize these records; a browser-supplied organization value is ignored as authority.

Eligible source items are filtered by policy. Rejected, speculative and
conflicted facts are excluded from executable personalization with explicit
reasons; bounded reported/unverified uncertainty may be disclosed without
becoming a fact. Profile text is treated strictly as data and cannot alter
policy or executable behavior. The local rule adapter first proves the requested
category/count can be satisfied, generates the ordered instances, validates
them against the closed schema, then persists the snapshot encrypted. Stable
content identity is separated from per-set rows so an identical retry is
idempotent and leak-free. With identical valid inputs and seed, output is
materially identical.

The same transaction creates a versioned assessment-plan snapshot. It records
the exact profile/scenario/rubric/policy/mapping basis, selected and excluded
fixed criteria with reasons, source references and verification states,
uncertainties, limitations, generator version and digest. Human publication is
required; no criterion is generated from prose.

No external or generative model executes in the active path.

## Simulation and assessment

The candidate accepts current notice `candidate-notice-1.1` or explicitly
declines and exits before starting.
The start service verifies both its version and the SHA-256 digest of the
current disclosure text, the actual candidate, candidate-participation grant
and assessment-retention grant; a stale/missing/revoked prerequisite fails
before session work begins. Structured
actions and questions update only transitions published with the assigned
scenario version. Optional rationale is length-bounded, stored encrypted,
escaped at render time, and never automatically scored. Pause/resume writes a
bounded state snapshot; a repeated or concurrent mutation must satisfy
optimistic version checks.

The service deterministically drafts transparent observations only from
structured actions and state transitions mapped to criteria selected by the
published assessment plan. It never reads rationale, voice, speed, pause,
writing style or accommodation use for that purpose. An authorized reviewer
sees the linked dialogue/action/transition and readable fixed criterion, then
accepts, amends or dismisses each draft, or adds a human observation.
Meaningful plan coverage or explicit not-observed/insufficient-evidence status
is required. Accommodation delivery status is visible where needed; diagnosis
or unnecessary disability details are separated. Critical flags route to
review and never cause automatic rejection. A second-review disagreement opens
reconciliation and blocks signing until another accountable human resolves it.

## Training, practice, readiness and neutral comparison

A reviewer creates a plan only from a finalized human-reviewed assessment and
the fixed training-module catalog. Worker checkpoint completion and reviewer
approval are separate audited transitions. “Practice again” revalidates the
bound worker training consent and candidate participation/retention
prerequisites, then creates an idempotent retest linked to the baseline and
pinned profile, scenario-set and rubric versions. Its assessment follows the
same human-review process.

Once both assessments are final, an encrypted versioned comparison describes
criterion-level observed differences, missingness and version changes. It does
not infer causation, competence, fit or an employment outcome. Readiness is a
time-bounded human-reviewed record tied to its current basis assessment or
completed retest, exact retention consent, training state where relevant,
reviewer and expiry. Consent or basis changes stale or revoke dependent views.

The three-worker assignment-support matrix reads current authorized evidence in
stable display-code order. It exposes provenance, freshness, missingness,
uncertainty, training/retest and readiness without private accommodation or
rationale, and computes no score, rank, match, recommendation or hire/assign
decision. A separately audited human decision may be recorded only while the
matrix remains current.

## Signed package and export

The package builder selects only the minimum accountable fields, canonicalizes JSON with sorted keys and finite values, computes a digest, and signs it using the organization's encrypted Ed25519 private key. The package is encrypted at rest. Verification occurs before display or export.

When a candidate encountered a speech-presentation variant, accountable
assessment/package metadata retains only the non-sensitive plan, catalog and
selected-variant versions plus base/rendered dialogue digests. This establishes
which presentation was used without exposing the communication-style profile,
browser voice, playback choices, generated audio, or derived dialogue content.

An authorized export is either:

- signed plaintext JSON with an explicit sensitivity warning; or
- a passphrase-encrypted envelope using scrypt-derived AES-GCM.

The passphrase is never stored or logged. Export files use random internal names, short retention, access control, and deletion. Once copied out, they are outside Care4's retention controls.

Private vault/export persistence uses failure-complete atomic promotion. The
temporary descriptor is closed on every path, file bytes are fsynced before
`os.replace`, restrictive POSIX permissions are enforced, and the destination
directory is synchronized where supported. If destination permission
enforcement or database metadata creation fails after promotion, the promoted
file is removed and cleanup is synchronized before the operation can fail
normally. Cleanup failure is an explicit integrity condition, never success or
a false `READY` state. Windows receives the nearest supported atomic-replace
and handle-closing behavior without a claim that POSIX mode semantics apply.

## Authorized recipient/family result

An eligible current human-finalized assessment and matching current package may
be projected into an encrypted, redacted in-app summary only while both the
candidate and recipient result-sharing grants, the candidate retention/notice
basis and the exact recipient access mapping remain effective. The view shows
scenario coverage, human-reviewed demonstrated/not-yet-observed evidence,
reviewer-confirmed practice areas, aggregate training/retest state,
limitations, corrections/appeals, versions and date. It excludes accommodation
details, raw rationale/media/dialogue, the full profile, unreviewed drafts,
other candidates, secrets and internal hashes/identifiers.

Exactly mapped recipient/family access is audited. An authorized publisher can
open a visibly labeled, separately audited preview through the same redacted
service; this is not family impersonation or wider access. Care4 does not email
or externally send the result.

## Outcomes and metrics

Authorized users enter source-labelled outcome observations for defined windows. Details are encrypted. Local dashboards calculate descriptive, within-organization aggregates with denominators, missing counts, date ranges, and non-causation caveats. Nothing is transmitted and no cross-customer aggregate is implemented.

## Revocation, retention, and deletion

Revocation blocks future use and recording, marks affected drafts for review, and initiates media deletion where no documented hold applies. A retention command finds expired classes from non-sensitive metadata, then invokes class-specific deletion.

Deletion progresses through an explicit state machine. Each class is attempted idempotently; database and filesystem outcomes are recorded without plaintext. A partial failure remains retryable and cannot be reported as completed. Minimal audit tombstones may remain. External backups, filesystem snapshots, and manually copied exports are not controlled by the application.

## Browser-local presentation and future-only flows

An authorized human manually enters a strict communication-style version. Each
characteristic retains its own source label, verification state, reviewer and
simulation-use flag. The version is encrypted and is usable only when its exact
published care profile, purpose-specific consent/collection scope, authority
review, organization gate, operational mode and conflict checks remain valid.
No recording or automatic speech analysis supplies these fields.
The authoring UI supports mixed provenance in one version. An explicit optional
shared-provenance action can apply one reviewed policy to every characteristic;
otherwise independent values are preserved. Draft updates compare the prior
encrypted document and attribute only changed values or provenance to the
authenticated editor. Unchanged reviewer attribution survives a round trip.

For an eligible simulated turn, the deterministic server-side compiler combines
the authoritative synthetic dialogue with the pinned profile/scenario/policy
versions and an explicit JavaScript-safe seed. It computes the exact base
dialogue digest and evaluates the published version 1.1 speech-presentation
catalog in stable order. Closed predicates can match only approved,
non-speculative profile values: preferred vocabulary, form of address,
acknowledgement phrase, sentence or turn length, the structured
unfinished-sentence mode, one-instruction-at-a-time preference, and language.
The chosen text is entirely expert-authored; no profile text is interpolated.
Protected lexical/semantic constraints must preserve safety-critical tokens and
meaning categories. When applicability or safety cannot be established, the
compiler records a fallback reason and uses canonical dialogue.

It stores an authenticated encrypted `SyntheticUtterancePlan` version 2.0:
canonical source, exact rendered display text, language, bounded rate/volume,
ordered chunks, bounded pauses/latency and repetition, a seed no greater than
`9_007_199_254_740_991`, full derivation identifier, catalog and selected
variant identifiers/versions, base/rendered dialogue digests, and any fallback
reason. Historical version 1.0 plans remain readable for authorized review but
are marked `STALE` with
`PLAN_CONTRACT_V1_JS_UNSAFE_SEED`; they are never silently treated as current.
A new eligible plan is generated through the ordinary consent-checked path.
The plan is a derived presentation artifact; it does not mutate scenario state,
evidence, rubric findings or assessment.
The exact expert-reviewed variant may already contain a bounded permitted
repetition; the plan records it. The compiler does not append repetition to
canonical-only or fallback dialogue after policy selection.

Optional non-identifying synthetic speech reads only that validated plan and
already-visible text in the candidate browser after user activation. Python
rejects booleans, strings, negative/unsafe integers, markup, XML/HTML/SSML,
control characters, lone surrogates, overlong text, voice names, and voice URIs;
JavaScript independently requires `Number.isSafeInteger`. The device voice
path requires `localService === true`. In the English loopback demo, a
candidate can select the installed KittenTTS model. Its worker reads fixed
public model files and runtime assets from the authenticated local server.
Only the disclosure and approved dialogue chunks enter synthesis.
The worker returns transient PCM samples directly to the browser audio output. The validated JSON
plan is embedded as escaped data in the server-rendered page, and the exact
plain-text `rendered_display_dialogue` displayed is the exact text scheduled
for speech. The controller makes no network request, calls no Care4 audio
endpoint, captures no audio, persists no generated output or voice choice, and
never changes simulation or assessment state. Exact rendering and voice
availability vary across browsers and operating systems, and the server cannot
verify the browser vendor's internal implementation. Visible text remains
complete when support, consent, authorization, the organization gate, or a
suitable local voice is unavailable.

Node built-in tests execute the isolated speech and capture state machines
against deterministic browser fakes. This is behavioral evidence for those
JavaScript modules, not proof of speech synthesis, permissions, pronunciation,
assistive technology, or lifecycle behavior in every browser/device.

An authorized care-profile privacy export may include the strict
communication-style record only when the export grant and that style's exact
speech-purpose grant are both still effective. It never reads or exports a
`SyntheticUtterancePlan`, derived source/rendered dialogue, browser voice
selection, candidate playback choices, or generated audio.

The C-201 loopback rehearsal allows up to 12 seconds of English speech per turn. Wav2Vec2 reads microphone samples in browser memory. The candidate can edit or discard the draft. Only a confirmed action enters the ordinary turn form.

Interfaces for local text generation, care-system integration, and privacy-preserving aggregate analytics are disabled and receive no data. Remote TTS, raw care-recipient audio playback to candidates, and generated voice export are prohibited. Federated analytics, secure aggregation, differential privacy, ephemeral isolated processing, PostgreSQL, and cloud deployment are architecture proposals, not implemented flows.
