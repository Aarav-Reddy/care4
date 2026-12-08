# Regulatory-risk register

Register date: **2026-07-26**  
Status: offline engineering register based on operator-supplied requirements.

This document is not legal advice, a legal opinion, or a compliance claim. No statute, regulation, agency guidance, effective date, jurisdictional scope, enforcement position, competitor statement, or business fact was independently verified during this build. Counsel must reverify primary sources and the final product/data/deployment configuration immediately before any real pilot or deployment.

Status vocabulary:

- **Implemented control**: a code/product boundary intended to reduce risk; not proof of compliance.
- **Planned control**: future work, not present.
- **Legal question**: requires qualified counsel and facts.
- **Unresolved blocker**: prevents real deployment.
- **Evidence needed**: record required to evaluate the gate.

## United States — employment

Operator-supplied issue: existing federal employment-discrimination laws can apply to AI-assisted screening and hiring. Speech-pattern analysis may disadvantage candidates with disabilities. Job relevance, accommodations, human review, adverse-impact analysis, notice, and appeal require expert review.

| Register field | Record |
|---|---|
| Implemented control | `DEMO`/`TRAINING`/non-decisional `SHADOW` only; no candidate audio transmission or retention and no candidate video; no facial, vocal-emotion, accent, personality, disability-linked speech, appearance, eye-contact, or protected-proxy scoring; complete text route with optional non-evidentiary browser-local synthetic speech based only on separately consented, manually reviewed communication characteristics; no automatic hire/reject/assign/rank; controlled observable rubric; human review, notice, accommodation, correction and appeal |
| Planned control | Independent job analysis, construct study, equivalent-interface testing, adverse-impact analysis, reviewer training, validation protocol and production governance |
| Legal questions | Whether any configured use is a selection procedure or employment agency tool; employer/vendor/developer duties; disability accommodation and inquiry rules; notice/record retention; disparate treatment/impact; state/local overlays |
| Unresolved blocker | Employment counsel, industrial-organizational psychologist, accessibility specialist, fairness reviewer, and design-partner protocol have not approved real use |
| Evidence needed | Current primary law/guidance, deployment data flow and contracts, job analysis, criterion validity/reliability evidence, accommodation equivalence, subgroup analysis with suitable sample, notices/appeals, reviewer decision records |

The Care4 policy prohibition is broader than the absence of a current technical feature: facial-expression, vocal-emotion, accent, personality, disability-linked speech, and protected-class proxy scoring must not be introduced.

## New York City — Local Law 144

Operator-supplied issues requiring revalidation include whether a future Care4 configuration qualifies as an automated employment decision tool; bias-audit requirements; publication requirements; candidate/employee notice and timing; and independent review.

| Register field | Record |
|---|---|
| Implemented control | No automated employment decision or hidden composite rank; versioned notice/acceptance, human review, appeal, mode gating, and permission-controlled fairness registry |
| Planned control | Configuration-specific applicability memorandum, independent auditor process, public/accessible disclosure workflow if required, notice scheduling/evidence, audit data governance |
| Legal questions | Whether and when Care4 “substantially assists” discretionary decisions; scope of employment/agency uses; required audit population/statistics and independent auditor criteria; website publication content/duration; notice timing and alternative-selection process |
| Unresolved blocker | NYC counsel/applicability review and any required independent bias audit/publication are absent |
| Evidence needed | Final feature/mode/workflow, employer location/use facts, current enacted rule and enforcement guidance, decision weights, notices, accommodation process, valid audit dataset and independent report |

Do not assume `SHADOW` mode is automatically exempt. Its actual influence, data use, participant notice, research design, and employer workflow require review.

## Illinois — Artificial Intelligence Video Interview Act

Operator-supplied issues requiring revalidation include notice, explanation, consent, sharing restrictions, and deletion. The active Care4 pilot captures no candidate video.

| Register field | Record |
|---|---|
| Implemented control | Candidate input and actions are text-based; optional synthetic dialogue speech is browser-local presentation only; the C-201 rehearsal alone offers per-turn local dictation with review and no retained audio; candidate notice, consent/acceptance, correction, appeal, export, and deletion workflows exist |
| Planned control | Illinois-specific applicability and records review before any employer pilot; contractual sharing/deletion controls |
| Legal questions | Whether any future interview/media feature triggers the Act; who is an employer/processor; required explanation/consent; sharing restrictions; deletion timing; other Illinois employment, privacy, biometric, recording, and AI rules |
| Unresolved blocker | Illinois employment/privacy counsel has not reviewed the real configuration |
| Evidence needed | Current statutory text/guidance/case law, final data flow and actor roles, notices/consents, sharing and deletion evidence |

Omitting candidate video reduces the specific video-interview issue; it does not eliminate every Illinois employment or privacy obligation.

## Colorado — automated-decision framework

Operator-supplied legal update: Colorado's automated-decision framework was repealed and reenacted through **Senate Bill 26-189 in May 2026**, with new provisions scheduled for **January 1, 2027**. This statement was not independently verified during the offline build and must be checked against the final enrolled law, governor action, effective-date provisions, regulations, guidance, and later amendments before reliance.

| Register field | Record |
|---|---|
| Implemented control | No automatic consequential decision; mode/capability fail-closed; human review; notice, correction/appeal, version/accountability records; minimal local processing |
| Planned control | Developer/deployer documentation and notice package, risk/impact governance, correction and human-review procedures mapped to final requirements, required recordkeeping and update process |
| Legal questions | Developer and deployer applicability; definition of consequential employment decision/substantial factor; duties for notices, documentation, correction, appeal/human review, disclosures, risk management, recordkeeping, exemptions and enforcement |
| Unresolved blocker | Final enacted requirements and configuration have not been reverified by Colorado counsel; January 2027 controls are not mapped |
| Evidence needed | Authenticated enrolled text/current codification, regulations/guidance, role/data-flow analysis, final model/assessment logic, notices, records, impact assessment, human override/correction evidence |

Do not characterize local or shadow operation as automatically outside the framework.

## European Union

Operator-supplied issues: employment-related AI may be high-risk; workplace emotion recognition may be restricted or prohibited; transparency, human oversight, and data-protection duties may apply; local processing alone does not remove obligations.

| Register field | Record |
|---|---|
| Implemented control | Workplace emotion/facial/accent/personality analysis prohibited; no automatic employment decision; versioned human review; data minimization, local encryption, purpose/consent, access, export/deletion, and audit support |
| Planned control | EU AI Act role/classification analysis, quality/risk management, technical documentation, post-market/incident process, conformity steps if applicable; GDPR/controller-processor and DPIA analysis; worker consultation/rights process |
| Legal questions | Provider/deployer/importer roles; high-risk employment classification; prohibited practice boundary; territorial scope; lawful bases and special-category data; automated-decision restrictions; transparency, human oversight, fundamental-rights assessment, retention/transfers, workplace law |
| Unresolved blocker | EU AI/data protection/employment counsel, DPO/privacy assessment, conformity analysis, accessibility/fairness/technical evidence absent |
| Evidence needed | Current consolidated law/standards/guidance/effective dates, final purposes/roles/data flows, DPIA, risk/quality system, dataset/validation records, instructions/notices, human oversight and logging records |

Local processing is a privacy control, not a jurisdictional exemption or compliance conclusion.

## Health and care data

Operator-supplied issue: HIPAA applicability depends on the operating entity, role, relationships, and data flow. Covered entities and business associates require specific analysis. Ordinary employer records can fall under different rules. State health, biometric, recording/wiretap, privacy, consumer-health, employment, and professional-practice laws may also apply.

| Register field | Record |
|---|---|
| Implemented control | Sensitive-by-default classification, tenant encryption, minimum access, purpose-specific consent/authority review, retention/export/deletion, no external service, no clinical decision or diagnosis, no raw content in logs/audit |
| Planned control | Entity/role/data mapping, HIPAA/security/privacy rule analysis if applicable, BAAs and vendor governance if required, state-by-state matrix, breach/individual-rights operating procedures |
| Legal questions | Covered entity/business associate status; PHI versus employment record; treatment/payment/operations versus authorization; representative authority; minimum necessary; access/amendment/accounting; breach; state consumer-health/recording/biometric law; professional scope |
| Unresolved blocker | Healthcare privacy and recording/biometric counsel have not approved real data |
| Evidence needed | Customer/entity contracts, precise data flow, purposes and authority, jurisdictions, notices/authorizations, security risk analysis, retention/deletion/backup map, incident plan |

Code cannot determine that a representative is legally authorized or that a use is clinically appropriate.

## Voice, biometric, and recording risk

Material risks include impersonation, fraud, biometric misuse, unauthorized capture/reuse, coerced or stale consent, invalid authority, failed revocation/deletion, third-party capture, and misleading candidate disclosure. Calling a presentation “non-identifying” is a product boundary, not a legal conclusion that every jurisdiction will exclude synthetic speech, manually entered communication characteristics, or browser voice processing from biometric, publicity, consumer-protection, recording, employment, or AI rules.

| Register field | Record |
|---|---|
| Implemented control | Exact voice cloning, voiceprints, biometric identity, facial/emotion recognition, candidate media recording, remote TTS, raw care-recipient playback to candidates, and generated/secondary voice export are prohibited; recording is off by default and multiply gated; optional speech requires a separate purpose/scope, accepted authority, organization gate, published encrypted source-labelled style, and bounded deterministic plan; device speech requires `localService === true` and the English loopback demo can use a fixed public model; no generated audio is stored and text remains complete |
| Planned control | Jurisdiction-specific recording/biometric/synthetic-media consent scripts, operator training/monitoring, browser/OS and local-voice support policy, independent media security and accessibility review before any real capture or speech presentation |
| Legal questions | All-party/one-party recording rules; biometric and synthetic-media definitions; whether manually entered communication characteristics or system-voice rendering trigger notice/consent/destruction duties; representative authority; third parties/minors; cross-border/device processing; synthetic-voice impersonation, publicity, consumer-protection, accessibility, and employment rules |
| Unresolved blocker | Biometric/recording/employment counsel, accessibility review, browser/device verification, and real-world willingness/authority operating procedure are absent |
| Evidence needed | Current laws per jurisdiction, actual capture and speech-presentation flow, browser/OS deployment policy and network observations, notices/consent/attestations, deletion/revocation tests, installed voice/assets/license responsibilities, incident/complaints evidence |

Exact voice cloning is prohibited in the active product, not merely disabled by
default. The active local presentation does not imitate unique timbre, use
recordings, create a speaker model, export audio, or analyze candidate speech.
Those technical controls reduce risk but do not establish legal compliance or
that a browser vendor performs speech synthesis locally merely because it
reports `localService`.

## Cross-cutting claims and release

Care4 must not advertise “bias-free AI,” legally compliant hiring, HIPAA compliance, EU AI Act compliance, validated fairness, no adverse impact, psychometric validity, clinical validity, guaranteed match, or guaranteed safety.

Specialist review is required before real deployment from:

- employment counsel;
- healthcare privacy counsel;
- biometric and recording counsel;
- accessibility specialist;
- industrial-organizational psychologist;
- clinical/care expert;
- information-security assessor.

Additional evidence includes real workflow/design-partner review, data protection/fairness studies, current dependency/license assessment, incident/backup/key custody procedures, and release-specific verification. The [deployment review gate](deployment-review-gate.md) and [release gates](../release/readiness-gates.md) remain blocking.
