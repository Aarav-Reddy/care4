# Legal and specialist deployment review gate

Build context: 2026-07-26

No real-person or production deployment may proceed solely because the local demo builds or tests pass. This gate is an evidence checklist, not legal advice or a compliance certification.

## Required reviewers

Obtain dated, scope-specific written review from:

- employment counsel for every intended worker/candidate jurisdiction and customer workflow;
- healthcare privacy counsel for entity roles, care/health data, authorization, rights, contracts, and incidents;
- biometric and recording counsel for every capture jurisdiction and actor;
- accessibility specialist, including disabled-user and assistive-technology evaluation;
- industrial-organizational psychologist for job analysis, constructs, rubric, reliability, validity, accommodation equivalence, and adverse impact;
- clinical or care expert for profile taxonomy, scenarios, safety/escalation language, and scope;
- independent information-security assessor for architecture, code, crypto/key operations, tenant isolation, uploads, exports, deletion, and incident readiness.

Counsel and specialists must review the actual final configuration, not a generic description.

## Legal evidence

- Current primary-source register for federal, state/local, customer and participant jurisdictions.
- Role mapping: developer/provider/deployer, employer/agency, care provider, controller/processor, covered entity/business associate where relevant.
- Purpose, consent/authority, notice, accommodation, correction, appeal, human-review, retention/deletion/export, sharing, and recordkeeping analysis.
- NYC Local Law 144 applicability and, if needed, independent bias audit/publication/notice evidence.
- Illinois video-interview and other employment/privacy analysis even though active Care4 captures no candidate video.
- Colorado SB 26-189/final codification and January 1, 2027 framework reverified and mapped.
- EU AI/data protection/employment/workplace-emotion analysis where applicable.
- HIPAA/entity/data-flow and state health/recording/biometric analysis.
- Synthetic-speech and communication-characteristic analysis covering the
  actual browser/OS implementation, separate consent/authority, impersonation
  and publicity risk, accessibility equivalence, employment use, and the limits
  of the `localService` browser signal.
- Contract, insurance, incident notification, subprocessor, transfer, backup, and data-location decisions.

## Clinical and assessment evidence

- Approved job analysis and construct definitions.
- Clinically reviewed source taxonomy, ontology, each scenario family, safety constraints, escalation and contraindications.
- Test–retest and expert inter-rater study.
- Construct validity and any claimed predictive/incremental validity.
- Accommodation/equivalent-interface validity.
- Adverse-impact analysis with adequate samples, missingness, uncertainty, and independent review.
- Clear stopping rules for harm, inaccessible/degrading experience, unreliable scoring, or unsafe guidance.

## Privacy, security, and operations evidence

- Data-protection/privacy impact assessment and machine-readable inventory review.
- Tenant isolation and authorization test evidence.
- Independent cryptography/key-management and package-signing review.
- Host hardening, MFA/rate limit/identity plan, production database/network topology, backup/restore and key custody.
- Upload/media assessment if real recording is proposed.
- Communication-style provenance, speech-purpose revocation, encrypted
  utterance-plan lifecycle, browser-local-only enforcement, and manual offline
  network/device verification if optional speech is proposed.
- Audit-chain residual-risk acknowledgement and monitoring/incident process.
- Retention/deletion/backup reconciliation rehearsal and export governance.
- Dependency provenance/license/security review and software bill of materials.
- Penetration test and remediation evidence.

## Accessibility evidence

- Manual checklist across supported browser/OS/assistive-technology matrix.
- Testing with disabled participants and equivalent non-audio/non-video interface.
- Local-voice inventory/language coverage, delayed or disappearing voices,
  audible disclosure order, pause/resume/stop/navigation cancellation,
  pronunciation, bounded rate controls, and remote-only/no-voice failure to the
  complete text route.
- Accessible authentication, notices/consent, intake, simulation, accommodations, appeal, privacy operations, recording (if enabled), and error recovery.
- Remediated findings and regression plan.

## Decision record

The release owner records each item as `SATISFIED`, `BLOCKED`, or `NOT_APPLICABLE`, with reviewer, date, artifact, version/build, scope, expiration/re-review trigger, unresolved risk, and accountable acceptance. `NOT_APPLICABLE` requires written specialist reasoning.

No reviewer may mark a discipline outside their competence. A product feature is never accepted as a legal conclusion. If configuration, jurisdiction, customer role, data flow, ontology/rubric, assessment use, integration, or model changes, the relevant review reopens.

## Current status

`BLOCKED`. The 2026-07-26 repository can at most satisfy the local synthetic demo gate. Clinical validation, psychometric validation, predictive validity, independent fairness review, legal review, security assessment, accessibility audit, and design-partner evidence have not been obtained.
