# Maximum-privacy architecture

Build context: 2026-07-26

## Goal

Care4 minimizes centralized sensitive content while supporting accountable, human-reviewed training and shadow assessment. Privacy is not a slogan or a guarantee: it is a set of data-flow constraints, cryptographic controls, retention rules, and governance duties that must be tested and operated correctly.

## Implemented in the local pilot

- Customer-controlled repository-local SQLite database and encrypted vault.
- Local 32-byte master key; independently generated tenant data keys; organization-specific signing keys.
- Authenticated encryption for sensitive JSON, text, binary, and package content.
- Pseudonymous UUIDs in workflows, packages, and minimal audit events.
- No hosted inference, API key, runtime network, telemetry, third-party analytics, cloud storage, retained or transmitted candidate audio, candidate video capture, exact voice cloning, biometric template, remote TTS, generated voice export, or general-model training.
- Deterministic local scenario generation and text-authoritative simulation.
  Optional speech uses manually entered, per-characteristic provenance; an
  encrypted deterministic presentation plan; and transient browser-local
  rendering of already-visible synthetic dialogue.
- Structured data and manually authored annotations preferred over recordings.
- Purpose-specific consent/authority, revocation, bounded retention, export, deletion, and audit verification.
- Raw media disabled by default, separately gated, inaccessible to candidates, and excluded from ordinary exports.
- Signed customer-held assessment packages and optional passphrase-encrypted exports.
- Within-organization descriptive metrics only.

## Customer control

The customer controls the local machine, organization access, master-key custody, organization privacy gates, consent/authority acceptance, retention within application limits, exports, and deletion/hold decisions. Care4 does not infer that a claimed representative is legally authorized. Human reviewers remain accountable.

Customer control also creates duties: protect the host and keys, restrict accounts, manage OS backups/snapshots, govern copied exports, investigate incidents, train recorders/reviewers, and obtain appropriate consent/legal review.

## Data minimization

- Collect only data needed for an explicit purpose and active consent scope.
- Store indexing metadata separately from encrypted sensitive content.
- Preserve provenance and uncertainty instead of adding inferred traits.
- Exclude speculation from scenario generation by default.
- Exclude speculative, conflicted, rejected, unverified, or explicitly
  non-usable communication characteristics from active speech presentation.
- Persist only encrypted style/plan data needed for governed deterministic
  presentation. Do not persist the browser voice name, playback choice, or any
  generated audio.
- Keep accommodation detail apart from ordinary assessment/scoring views.
- Exclude raw media, full profiles, secrets, unrelated family information, and hidden instructions from assessment packages.
- Avoid free text when a bounded, meaningful code suffices.
- Never use operational content for secondary analytics, benchmarks, or general model training.

## Retention and erasure

Each data class has a declared owner, purpose, storage/encryption, default and maximum retention, deletion trigger, export behavior, backup limitation, and audit treatment. Raw media defaults to seven days and ordinarily cannot exceed 30 days. Exports have short retention. Revocation blocks future use and starts eligible media deletion. Deletion is explicit, idempotent, resumable, and reports partial failure.

Application deletion cannot erase operating-system snapshots, external backup
software, manually copied exports, data an authorized person transcribed
elsewhere, or operating-system speech components that Care4 did not create.
Speech-purpose revocation blocks new plan use, removes encrypted style and
eligible plan content while retaining minimum pseudonymous accountability
metadata, and cancels queued speech when an active same-origin tab observes the
revocation. It cannot recall speech already handed to another browser/device;
cross-device enforcement occurs at the next server interaction. Minimal
pseudonymous accountability tombstones may remain under policy.

## Future deployment options, not implemented

The longer-term maximum-privacy design may include:

- customer-managed keys in dedicated hardware or approved key management;
- separate per-customer vault processes and network boundaries;
- ephemeral isolated processing;
- additional on-device speech recognition or text models beyond the limited C-201 rehearsal;
- federated analytics that keep row-level data with customers;
- secure aggregation so a coordinator cannot see a single customer's contribution;
- differentially private benchmark release with explicit privacy budgets;
- explicit opt-in and withdrawal for each aggregate purpose.

None of federated learning, secure aggregation, differential privacy, hosted isolated processing, hardware-backed key custody, or external customer-managed storage is implemented here. These mechanisms do not automatically make a use lawful, fair, safe, anonymous, or clinically valid.

## Future analytics threat considerations

A future protocol must address malicious participants/coordinator, membership inference, reconstruction, differencing attacks, small cohorts, repeated-query privacy loss, poisoning, sybil customers, dropout, metadata leakage, key compromise, unverifiable client code, purpose creep, and revocation after aggregates. Minimum cell size alone is insufficient. It requires cryptographic review, a privacy accountant, governance, auditable opt-in, release controls, and proof that no person-level linkage reaches ordinary candidate records.

## Claims boundary

Local processing does not eliminate privacy, health-data, employment, recording, accessibility, security, or AI-law obligations. Encryption does not equal deletion. A signed package is not a valid employment decision. “Zero retention” is not claimed. See the [regulatory-risk register](../legal/regulatory-risk-register.md) and [readiness gates](../release/readiness-gates.md).
