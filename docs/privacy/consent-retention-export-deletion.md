# Consent, retention, export, and deletion

Build context: 2026-09-03

## Consent and authority

Supported purposes are:

- care-profile contribution;
- routine-interaction recording;
- routine-interaction retention;
- scenario use;
- care-worker simulation;
- candidate participation and structured responses;
- assessment record retention;
- recipient/authorized-family result sharing;
- training use;
- assignment-discussion support;
- outcome follow-up;
- export;
- non-identifying synthetic-speech presentation.

General model training and exact voice cloning are absent/prohibited, not
ordinary consent options. `apps/governance/consent_matrix.py` is the canonical
purpose × subject-kind × required/allowed collection contract. Drafting,
activation and every point of use reject an incompatible subject, purpose,
scope, collection set or effective/expiry window. One purpose cannot be
silently widened to another.

Non-identifying synthetic-speech presentation uses its own
`NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION` purpose and requires the
`SYNTHETIC_SPEECH_CHARACTERISTICS` collection scope. It is separate from raw
recording, recording retention, exact voice cloning, model training, and
export. The organization gate cannot replace consent or accepted authority
review.

A consent record binds a versioned notice, pseudonymous subject, granting person, claimed authority basis and review status, purpose/scope, collection types, retention terms, effective/expiry/revocation times, reviewer, encrypted supporting details, and audit linkage. States are `DRAFT`, `PENDING_REVIEW`, `ACTIVE`, `REVOKED`, `EXPIRED`, and `REJECTED`.

Care4 records the customer reviewer and accepted/rejected status; it does not decide that a representative has legal authority. Active use requires the correct purpose, scope, notice version, collection type, accepted authority, and time validity. Revoked grants cannot be reactivated. A later use requires a new notice acceptance and grant.

Before the first substantive item is stored in a profile version, its contributor must explicitly select an effective `PROFILE_CONTRIBUTION` grant for the same organization and recipient. That exact grant is then permanently bound to the version. Every later item and publication revalidates the same grant's purpose, subject, accepted authority, effective time, expiry, and revocation state. Care4 never substitutes another active grant. Revocation or expiry blocks future writes and publication; it does not rewrite already attributable history.

The same exact-grant rule applies downstream. A first manual annotation binds
its interaction to a selected `ROUTINE_RETENTION` grant and every later
annotation read or write revalidates it. Scenario generation binds the selected
recipient `SCENARIO_USE` grant; publication and every new assignment revalidate
that same grant. A training suggestion binds a `TRAINING` grant to the linked
worker user UUID, or to the worker UUID when no account is linked, and every
training transition revalidates it. Assignment Discussion Support creation and
human decision bind and revalidate the recipient's `ASSIGNMENT_SUPPORT` grant.
Each outcome derives its recipient from the tenant-scoped assignment and binds
that recipient's selected `OUTCOME_FOLLOW_UP` grant. These relationships remain
nullable only for migration compatibility; legacy null rows fail closed for
new sensitive use and are never auto-filled by a migration.

Before a candidate starts, the service binds and revalidates the actual
candidate's `CANDIDATE_PARTICIPATION` grant and the assessment's exact
`ASSESSMENT_RETENTION` grant. Missing, stale, expired or revoked prerequisites
produce a recoverable notice-stage state before session evidence is created.
Notice acceptance is current-version/digest bound, row-locked, idempotent and
audited; decline exits without implying blanket employment consent.

A redacted recipient result requires separate exact
`RECIPIENT_RESULT_SHARING` grants for the recipient summary and candidate
disclosure, plus a current candidate notice/retention basis, eligible current
human-finalized package and exact recipient/family mapping. Publisher preview
uses the same redacted service and receives a distinct audit event; it neither
impersonates family nor grants family access.

A communication-style version binds to one exact, active, authority-accepted
synthetic-speech grant and one exact published profile version. Creation,
publication, and utterance-plan compilation revalidate that same grant and its
collection scope. Revocation never substitutes another grant: it blocks new
plans, revokes or stales affected uncompleted plans, removes their encrypted
presentation content where policy requires deletion, and triggers browser
playback cancellation where the revocation is observed by an open same-origin
Care4 tab. Catalog applicability does not widen consent: a phrase can be used
only when it is already expert-authored in a published variant and exactly
matches an approved verified characteristic. Care4 retains no generated audio.
The demo uses public weights shared across synthetic sessions. Revocation
blocks future use of the person's plan. The operator controls removal of the
public model files independently.

## Revocation

Purpose-specific revocation consequences are defined by the canonical consent
matrix and the relevant domain lifecycle. Revocation:

1. transitions the grant irreversibly to `REVOKED`;
2. blocks future use and new recording at the policy boundary;
3. re-checks concurrent uploads/generation before finalization;
4. marks dependent drafts, comparisons, result shares and readiness evidence
   unavailable, stale, revoked or review-required as their policies require;
5. schedules eligible raw media for deletion unless a documented hold applies;
6. retains only minimum accountability metadata;
7. shows content that is held or failed deletion.

Revocation after a completed assessment does not silently rewrite history. Continued retention/export/display depends on the original purpose, current policy, applicable hold, and human/privacy review. It does not automatically erase accountability evidence when a documented lawful basis requires a hold.

Browser speech already handed to another device cannot be recalled by a
server that deliberately has no speech network channel. The controller cancels
on Stop, pause, abandonment, logout/navigation, visibility loss, scenario
transition, text-only selection, browser error, stale-session navigation, and
same-browser revocation broadcast. Cross-device revocation takes effect on the
next server interaction; operators must use the documented human stop process
for an active remote device.

## Retention

Policy is per data class and organization within application maximums. Raw media defaults to seven days, may be deleted earlier after annotation, and ordinarily cannot exceed 30 days. Exceptional hold requires a privacy administrator, documented basis, start/end/review, and visible status. Exports are short-lived. Structured annotations follow profile retention.

`enforce-retention` uses metadata only to select eligible records and runs idempotent class-specific deletion. It reports failure honestly without copying sensitive values into output.

The application manages no cloud backup. Operating-system snapshots, customer backup software, and copied exports are outside application control.

## Privacy export

An authorized, tenant-scoped request may export the subject's:

- profile and source labels;
- consents and routine metadata/annotations;
- scenario-set identifiers and snapshots allowed by policy;
- simulations and assessments;
- training, readiness, assignment support, and outcomes;
- permitted audit metadata.

Every newly requested export is bound to the exact tenant- and
subject-matching active `EXPORT` consent grant used to authorize it. Generation
and reading revalidate that grant's purpose, accepted authority, effective time,
expiry, and revocation state. Legacy rows without the relationship are not
usable. Retention removes an export when its short expiry arrives or when the
bound grant ceases to be active; consent loss never prevents deletion.

Exports are versioned, strictly schema validated, size bounded, generated under
a random internal filename, access controlled, minimally audited, and
automatically expired. Private-file promotion closes and removes its temporary
file on failure, fsyncs before replacement, and creates metadata only after
successful promotion/permission enforcement. Metadata failure removes the
promoted file; if cleanup itself fails, an explicit integrity error is surfaced
and no success or false `READY` state is reported. Raw media is excluded by
default and requires a separate permission, action, and warning.

Synthetic utterance plans and synthesized audio are never exported. No
synthesized audio is stored. An assessment/package record may retain only the
non-sensitive plan, catalog and selected-variant versions plus base/rendered
dialogue digests needed to establish the presentation encountered; it does not
contain the communication profile or generated audio. An authorized
care-profile privacy export includes the strict manually entered
communication-style structure and its source labels only when both the export's
exact `EXPORT` grant and that style version's exact non-identifying
speech-purpose grant remain effective. It never includes derived
source/rendered utterance text, browser voice names, playback choices, or audio.

Signed assessment export offers plaintext JSON with a sensitivity warning and a passphrase-encrypted scrypt/AES-GCM form. The passphrase is never stored or logged. After download/copy, application access and retention controls no longer apply.

## Deletion

States are `REQUESTED`, `IDENTITY_OR_AUTHORITY_REVIEW`, `APPROVED`, `EXECUTING`, `COMPLETED`, `PARTIAL_FAILED`, and `REJECTED`.

The reviewer selects affected classes and records holds. Execution is idempotent/resumable:

1. authorize the request and review identity/authority without claiming machine verification;
2. enumerate only tenant-scoped targets;
3. move to `EXECUTING` with an operation identifier;
4. delete encrypted database content, encrypted media, and generated exports per class;
5. invalidate dependent drafts/readiness where needed;
6. verify database/file absence;
7. preserve only policy-approved pseudonymous audit tombstones;
8. emit a versioned deletion result listing completed, held, failed, and not-found classes;
9. set `COMPLETED` only when every requested non-held class verifies; otherwise `PARTIAL_FAILED`.

Retries skip verified completed steps and retry failures. Filesystem failures never cause a false success. No deleted plaintext appears in logs, errors, reports, or tombstones.

## Rights and limitations

The privacy center presents notices, grants, revocation, export, deletion, retention and authority review without dark patterns. A denial or hold must give a safe reason and human contact route. This workflow supports customer governance; it is not a legal conclusion about which rights apply or whether every request must be granted.
