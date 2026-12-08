# Operational modes

Build context: 2026-09-03

The active mode is visible throughout sensitive workflows and stored with scenario, session, assessment, package, readiness, and outcome evidence where relevant.

## `DEMO`

Default. Synthetic identities and records only. Intended for local walkthroughs, engineering verification, internal discovery, and expert review of fictional content. It is not evidence of clinical, employment, fairness, or predictive validity.

## `TRAINING`

Representative exercises and human-approved training plans. Results may guide
learning and discussion but do not prove competence, certification, clinical
skill, employment suitability, or an assignment decision.

Real-data training remains blocked until purpose/authority/privacy, clinical, legal, security, accessibility, and operator gates are met. Merely changing the environment mode does not satisfy them.

## `SHADOW`

Non-decisional pilot evaluation. Findings must not control hiring, rejection, assignment, suspension, termination, care-plan changes, or other consequential decisions. Shadow evidence is compared retrospectively under an approved research/validation protocol with notices, accommodation, human review, and fairness oversight.

Shadow mode is not automatically exempt from employment or AI law.

## Unsupported modes

Configuration/startup fails closed for any unrecognized value, including `HIRING_DECISION`, `AUTO_REJECT`, `AUTO_ASSIGN`, and `CLINICAL`. There is no production automatic-decision mode.

No role or UI control may bypass this allowlist. A future new mode requires explicit operator authorization, capability/policy/schema changes, threat/privacy/legal/accessibility analysis, migrations if needed, tests, and deployment-gate evidence. It must never be introduced only through copy or prompt changes.

## Invariant boundaries

Across every supported mode:

- human review remains required;
- exact voice cloning, remote TTS, voiceprints, raw care-recipient audio
  playback to candidates, generated voice export, and biometric/proxy analysis
  remain prohibited;
- candidate video/audio capture is absent;
- optional local synthetic speech remains presentation-only; only published
  expert-authored variants selected through closed predicates may adapt
  visible/spoken wording, the exact displayed text is the exact text spoken,
  and text retains full functional equivalence;
- unsupported/stale/unsafe presentation contracts fail closed to text and
  cannot change actions, evidence, assessment, training, readiness, assignment,
  or outcomes;
- no automatic hire/reject/assign/diagnosis/emergency action exists;
- free-form candidate text is not automatically evaluated;
- no cloud/model/analytics fallback occurs;
- tenant, consent, schema, encryption, audit, accessibility, and retention controls remain active.
