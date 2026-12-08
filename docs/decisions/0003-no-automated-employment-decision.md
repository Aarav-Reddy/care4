# ADR 0003 — No automated employment decision

Date: 2026-07-26  
Status: Accepted and policy-enforced

## Context

Care4 may support training and shadow assessment in an employment-adjacent context. Unvalidated automated decisions or opaque scores could create serious fairness, accessibility, legal, dignity, and validity harms.

## Decision

Support only `DEMO`, `TRAINING`, and non-decisional `SHADOW`. Reject automated-decision modes at configuration/startup. Use observable criterion findings with turn evidence, uncertainty, authorized human finalization, second review, correction/appeal, and version history. Critical prohibited-practice matches create human-review flags only.

Assignment Discussion Support uses neutral ordering and explicit confirmed/missing/stale/conflicting evidence. It never ranks, hires, rejects, assigns, suspends, or fires.

## Alternatives considered

- Composite suitability/empathy score: rejected as undefined, opaque, and likely misleading.
- Automatic disqualification on a critical action: rejected because context, error, accommodation, and human review matter.
- “Human in the loop” after an automatic recommendation: rejected because the recommendation can still anchor/drive the decision without validated governance.

## Consequences

Customers retain responsibility and must perform more review. Care4 can offer training and structured evidence sooner while validation remains outstanding. Human review itself can be biased, so second review, evidence, appeal, fairness studies and reviewer training remain necessary.

## Privacy, fairness, accessibility

Do not collect protected/demographic/disability data in ordinary records or infer it from text, face, voice, accent, writing, names, or appearance. Accommodation detail is separate. No camera/microphone/timer is required.

## Migration and rollback

There is no automatic-decision state to migrate. Any future consequential mode requires a new explicit operator decision, schemas/policies, research, counsel and release gates; ordinary configuration cannot enable it. Rollback of assessment changes preserves finalized historical versions.

## Verification

Capability/startup checks reject unsafe modes and code indicators. Tests assert no composite/proxy scores, no auto decision, human finalization/self-review restrictions, critical second review, appeals/amendments, and neutral matching.
