# Product limitations

Build context: 2026-07-27

These limitations are part of the product, not boilerplate to hide.

## Current evidence

- Care4 has not established clinical, psychometric, construct, predictive, incremental, test–retest, or inter-rater validity.
- It has not established that simulation performance predicts outcomes or that simulation improves readiness.
- It has not completed an independent fairness/adverse-impact review, legal review, security assessment/penetration test, accessibility audit, clinical review, or real design-partner pilot.
- Seeded scenarios and outcomes are synthetic. Demonstration completion is not empirical evidence.
- Local descriptive correlation is not causation.

## Decision boundary

Care4 must not make or imply automatic hiring, rejection, assignment, diagnosis, treatment, emergency, legal, or safety-critical decisions. Critical flags call for human review only. Findings must not be reduced to empathy, personality, trustworthiness, emotion, culture-fit, accent, facial, or suitability scores.

A reviewer can still be biased, inconsistent, inattentive, or over-reliant on system output. Human review is necessary but not sufficient. Appeal, correction, second review, accommodations, version evidence, training, and independent governance remain necessary.

## Representation limits

A care profile may contain incomplete, conflicting, biased, outdated, or unauthorized reports. A scenario is a representative plausible exercise, not a clone or exact forecast of a person. The deterministic engine cannot capture every circumstance. It must not invent a diagnosis, fact, care rule, or universal clinical protocol.

Profile source labels preserve provenance but do not guarantee truth. Care4 cannot determine legal representative authority, willingness, capacity, honesty, emotion, intent, personality, dangerousness, or protected characteristics.

## Recording and media

Recording is disabled by default and cannot machine-verify willingness, authority, context, third-party presence, or whether capture became intimate. Operator attestation is not verification. Basic type/signature checks are not antivirus. Raw-media deletion cannot erase external backups, filesystem snapshots, or copied files.

Exact voice cloning, biometric voiceprints, candidate audio retention, candidate video capture, face or voice trait analysis, remote TTS, raw-recording playback to candidates, and generated voice export are absent/prohibited.

Optional browser-local synthetic speech is presentation of already-visible
simulated text, not a care recipient’s voice or assessment evidence. The
encrypted manually entered style and deterministic plan can approximate only
bounded presentation characteristics; they do not establish how the person will
speak or behave. Browser support, installed local voices, pronunciation,
language quality, `localService` accuracy, and operating-system behavior vary
and cannot be verified by the server. Text remains complete when consent or an
organization gate is unavailable, or when speech is unsupported, disabled,
stopped, errored, or has no suitable local voice.
Language matching accepts bounded BCP 47 casing variants and voice-name
comparison uses bounded Unicode NFC normalization. Selection is stable only
within the browser's current unambiguous local inventory: distinct live voices
with the same normalized language/name key cause
`AMBIGUOUS_LOCAL_VOICE` and text-only fallback. Care4 neither reads nor stores
`voiceURI`, and does not claim that voice availability or rendering is
reproducible across devices.

Vocabulary, form of address, acknowledgement, sentence/turn length, structured
unfinished-sentence mode, and one-instruction-at-a-time adaptation use only
published expert-authored variants selected by closed predicates. Profile free
text is not interpolated, and unsafe or ambiguous adaptation falls back to
canonical dialogue. Protected-token and semantic-category checks reduce a
bounded set of changes. The independent safety policy exhaustively classifies
the current ontology and pins approved base/rendered digests plus reviewed
semantic atoms; ordered automatic signatures additionally protect common
quantities, number words, dates, times, temporal order, negation, uncertainty,
boundaries, and escalation roles. Only ordinary-routine and communication-
difficulty templates permit lexical variants in the current policy. These
controls do not prove full natural-language semantic equivalence, clinical
fidelity, or that an expert-authored variant is correct.
Repetition is active only where the repeated phrase is already part of the
exact approved rendered variant and matches verified, permitted profile
metadata. Canonical-only and fallback dialogue are never expanded with a
profile phrase.
The exact rendered plain text is visible and spoken, but operating-system
pronunciation remains outside Care4's control.

## Security and privacy

Local encryption reduces at-rest exposure but does not protect against every local administrator or compromised live process. Keys and ciphertext reside on the customer-controlled machine. Audit hash chains detect ordinary tampering but are not immutable against a database administrator who can rewrite and recompute them. Python cannot guarantee memory zeroization.

Exported plaintext leaves application retention/access controls. Passphrase encryption is only as safe as implementation, passphrase, transfer, and recipient behavior. The application cannot delete unknown copies or operating-system/customer backups.

## Operations, setup, and scale

SQLite/local filesystem suit a bounded single-machine pilot. Production concurrency, backup, disaster recovery, high availability, identity federation, rate limiting/MFA, operational monitoring, integration, data residency, and incident obligations are not delivered. No external services or network adapters are active.

Care4 is not a wheel or PyPI distribution. It is run from this repository
through the operator bootstrap and exact requirements lock. The machine-readable
runtime policy supports Python 3.11 through 3.14; policy-function tests do not
substitute for executing the full suite on each interpreter and platform.

## Accessibility

Accessible patterns and a complete text route are implemented as a target, but no WCAG certification or independent disabled-user test has occurred. Executable dependency-injected Node tests cover browser-logic state transitions, not a real speech engine, recorder, permission prompt, or assistive technology. Assistive-technology/browser behavior, including optional local synthetic speech controls and failure states, must be manually verified.

## Law and regulation

Local processing and absence of candidate video do not remove employment, health, privacy, recording, biometric, accessibility, AI, or consumer-protection obligations. Code controls do not establish compliance. Requirements are jurisdiction-, entity-, role-, data-flow-, and deployment-specific.

## Deployment status

Only a local demo gate may be satisfiable. Training/shadow pilots and any real-data or employment use require the evidence and specialist approvals in [readiness gates](../release/readiness-gates.md). Do not call this product production-ready.
