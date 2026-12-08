# Incident response

Build context: 2026-07-26  
Status: local pilot procedure; production contacts, notification deadlines, forensics, insurance, and legal obligations are not configured.

## Reportable signals

- Cross-tenant access or object-existence disclosure.
- Lost/stolen credentials, session, master/tenant/signing key.
- Cryptographic authentication, signature, or wrapped-key failure.
- Audit-chain missing/reordered/modified/duplicate/cross-mixed event.
- Sensitive content in logs, reports, source, error, export, or unexpected path.
- Recording without valid context/willingness/authority/third-party basis.
- Prohibited/intimate/covert media or malicious upload.
- Unsafe scenario/clinical instruction, prohibited automatic decision, or proxy scoring.
- Deletion/retention partial failure or unexpected backup/export persistence.
- Dependency compromise, host compromise, malware, denial of service, or repeated authorization attack.
- Accessibility, discrimination, candidate dignity, or reviewer-overreliance harm.

## Immediate response

1. Protect people first. Stop recording on objection/unwillingness; follow the existing care plan, organizational escalation policy, supervisor direction, or applicable emergency procedure. Care4 is not emergency response.
2. Stop the affected workflow. For tenant/crypto/audit/key/signature compromise, stop sensitive writes and package issuance.
3. Preserve minimum evidence without copying/decrypting sensitive content. Record UTC time, build, mode, safe IDs, route/service, error code, reporter, and observed behavior.
4. Restrict access to the local process/data root. Do not expose it, upload artifacts, contact external services, or run unapproved cleanup.
5. Notify the accountable organization privacy/security/product owner and obtain specialist/counsel direction for real data.

Do not delete logs/database/vault, rotate keys, regenerate secrets, reset demo, rewrite audit events, or rerun broad destructive commands merely to make checks pass.

## Triage

Classify affected organizations/data classes, confidentiality/integrity/availability, people/safety/employment impact, consent/authority, time window, current exploitability, external copies/backups, and whether scope is known. Treat unknown scope conservatively without inventing facts.

## Containment examples

- Compromised account/session: disable exact account/membership/session; preserve tenant isolation and human access route.
- Cross-tenant defect: disable affected route/service globally until tested; review audit/status metadata for scoped access.
- Key compromise: follow [key recovery](key-loss-and-recovery.md); do not rotate before a verified recovery/rollback plan.
- Bad scenario/rubric: retire from new assignment, invalidate affected drafts/readiness for review, preserve historical evidence.
- Prohibited recording: stop use, restrict ciphertext, initiate consent/deletion review, identify third-party/backup exposure without replaying content unnecessarily.
- Sensitive logs/report: stop source emission, restrict affected artifact, determine copies/retention, repair filter/callsite and test with synthetic distinctive data.
- Deletion failure: keep request `PARTIAL_FAILED`, correct narrow cause, resume idempotently and verify.

## Recovery

Repair the narrow root cause; add deterministic regression tests; run focused security/privacy tests, audit/package/schema verification, doctor, then the complete suite. Re-enable only the minimum affected workflow after accountable review. Never weaken consent, authorization, encryption, audit, schema, accessibility, or human review to recover availability.

## Communication and obligations

For real data, counsel/privacy/security owners determine notification, preservation, regulator/customer/individual communication, employment accommodation/appeal, and law-enforcement involvement. Product copy must distinguish known facts, reports, interpretations, and unknowns. Never claim no exposure merely because content was encrypted without evaluating key compromise.

## Post-incident

Document cause, timeline, affected versions/data classes, detection gap, controls, residual risk, deletion/backup status, participant remediation, verification commands/results, owner, and follow-up dates. Update threat model, data inventory, tests, runbooks, training, and release gates. Reopen validity/fairness review if an incident could bias evidence or harm a participant.
