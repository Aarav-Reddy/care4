# User workflows

Build context: 2026-09-03

All workflows are tenant scoped, purpose limited, auditable with minimal metadata, and human controlled. The active mode and simulation limitations remain visible throughout sensitive pages.

## First run and dashboard

1. Operator bootstraps locally and retrieves the one-time credential from the protected local file.
2. User signs in; there is no public registration.
3. First-run safety notice explains local pilot scope, synthetic/demo status, human-review boundary, prohibited capabilities, and help/privacy routes.
4. Dashboard shows active organization, mode banner, capability status, pending human review, retention/audit health, and clear empty states.
5. A stale or unauthorized active organization fails safely; server membership, not a request field, determines scope.

## Consent and care profile

1. Privacy/authorized contributor starts a purpose-specific consent grant against a versioned notice.
2. Claimed representative authority enters review. Care4 records but does not decide legal authority.
3. Before the first profile item, the contributor explicitly selects an effective, authority-accepted `PROFILE_CONTRIBUTION` grant for that exact tenant and recipient. The version binds it once and never substitutes another grant.
4. Profile intake guides communication, routines, preferences, stressors, helpful/unhelpful approaches, reported reactions, documented support/safety/care-plan rules, boundaries, accessibility, conflicts, and open questions. It targets roughly 20–30 minutes but imposes no timer.
5. Every item requires an epistemic source, author/source/date, verification/reviewer, context/review date, conflict group, and scenario eligibility.
6. Source/conflict review preserves discrepancies and blocks unsafe publication when required.
7. An authorized human publishes an immutable version only after the same bound grant passes revalidation. Later editing creates a new draft/version.
8. A privacy administrator may separately enable optional non-identifying
   speech presentation for the organization. An authorized reviewer manually
   records a communication-style version, assigns provenance to every
   characteristic, binds the exact purpose-specific consent, and publishes it
   against the exact published profile. This does not analyze a recording or
   create a voice identity.

Family contributors require both an active organization membership and an explicit tenant-bound recipient assignment. Their recipient lists, profile views and drafts, and routine-interaction records are restricted to assigned recipients. Revoking either the assignment or membership fails closed. Coordinators, reviewers, and other roles retain only the broader tenant access granted by the centralized role policy.

## Routine interaction

1. Library defaults to manual structured annotation and explains appropriate/prohibited contexts.
2. Optional recording appears only after global, organization, consent, authority, disclosure, context, and third-party gates.
3. Browser capture is explicit, visible, bounded to 120 seconds, locally discardable, and never uploads before reconfirmation.
4. Human annotation separates what preceded the event, request, objective response, communication characteristics, tried response, observed outcome, report, interpretation, and speculation.
5. Raw media remains encrypted, short-lived, unavailable to candidates, and excluded from ordinary export.

## Scenario governance and generation

1. Reviewers browse versioned ontology/template/rubric status and limitations.
2. Only published templates can be assigned.
3. Generation selects a tenant-scoped published profile, only achievable
   categories/count, an explicit seed, effective scenario-use permission, and
   active mode; primary workflows never require a pasted UUID.
4. The deterministic compiler returns the requested stable instances with
   included/excluded facts, assumptions, uncertainty, transitions, safety
   boundaries, and version/digest evidence. Repeated equivalent requests reuse
   the same compiled content safely without orphaning encrypted records.
5. A versioned recipient-specific assessment-plan snapshot selects applicable
   criteria only from the fixed human-authored rubric and explains included and
   excluded mappings. It is not a generated psychometric instrument.
6. Review requires an authorized human. The engine cannot treat embedded user
   text as executable policy or silently use rejected/conflicted facts.

## Worker and simulation

1. Authorized staff selects one or more tenant-scoped pseudonymous workers and
   assigns an immutable scenario set. Staff returns to a staff-safe confirmation;
   only the actual candidate can enter candidate participation pages.
2. Candidate sees and may accept or decline current notice
   `candidate-notice-1.1` describing
   observed and excluded constructs, optional non-identifying speech,
   simulation limits, human review, accommodation, correction, appeal, and
   mode. Acceptance is atomic and session start rechecks its current version and
   disclosure digest plus exact candidate-participation and assessment-retention
   grants, so an older acceptance or missing prerequisite cannot fail only on
   the final click.
3. Candidate uses text-based structured actions, available questions, pause, escalation, optional rationale, prior dialogue, accommodation, or exit.
4. When the exact profile, consent/authority, organization gate, mode and
   conflict checks pass, the server creates a deterministic encrypted
   presentation plan. Candidate may opt out of text-only mode and select Play;
   the audible disclosure plays before the first turn. Play, Pause, Resume,
   Stop, Replay, mute and bounded rate controls are keyboard accessible.
   Candidate may switch back to text at any time.
5. Speech uses only a matching voice the browser explicitly reports as local.
   Remote-only, missing, changed, unsupported or errored voices fail visibly to
   the complete text route. The exact system voice is not persisted and is
   selected without identity, gender, age, ethnicity, origin, accent or
   recording similarity. Browser/OS rendering varies.
   Every form submission or navigation cancels pending utterances and timers;
   sign-out uses a CSRF-protected `POST`, so playback is cancelled before the
   logout transition rather than through a state-changing GET link.
6. The versioned state machine reveals only allowed context and never interprets rationale, playback rate, mute/text choice, or speech-presentation use automatically.
7. Autosave supports safe resume. Abandoning does not fabricate completion. A new attempt creates a new record; stale versions never replace the assignment.

## Assessment, package, and appeal

1. Authorized reviewer sees only turn-linked evidence and the criteria pinned by
   the scenario set’s recipient-specific assessment plan.
2. A versioned system-drafted observation may explain a structured action/state
   transition under a deterministic reason rule. It never evaluates free text,
   voice, speed, pauses, style, accommodation use, or protected/proxy traits.
3. A reviewer accepts, amends, or dismisses a draft, or records a separate
   finding, with accountable actor/reason/uncertainty. Every planned criterion
   needs meaningful coverage or an explicit insufficient/not-observed state.
4. Critical prohibited-practice matches create a second-review flag, never
   rejection. Reviewer disagreement opens reconciliation and blocks signing;
   it does not finalize the original outcome.
5. Finalization requires authorized human acknowledgement of limitations,
   source quality, accommodation, uncertainty, and non-decision status;
   self-review is prevented where required.
6. Package generation selects the minimum accountable record, canonicalizes,
   signs, encrypts, and verifies before display. Amendments supersede prior
   packages and a relevant pending appeal blocks a current final export.
7. Candidate submits correction/appeal. A human can sustain, amend, or void with
   history preserved.

## Training, readiness, and assignment

1. Reviewed findings may suggest versioned training modules; an authorized human
   approves and assigns the plan.
2. A worker sees only their plan, records checkpoint progress, and marks module
   work complete. A distinct reviewer approval completes the plan; neither step
   proves competence, certification, suitability, or causation.
3. **Practice again** creates a consent-checked retest linked to its baseline,
   training plan, and pinned profile/scenario/rubric versions. It uses the same
   candidate and human-review paths.
4. A human-reviewed before/after view describes criterion-level observations,
   missingness, and version differences without attributing change to training.
5. Readiness binds worker, recipient, current finalized basis assessment/retest,
   consent, completed training where relevant, reviewer, review date, expiry,
   and staleness triggers.
6. Assignment Discussion Support presents three fictional candidates in stable
   display-code order and separates confirmed, missing, conflicting, stale, and
   reviewed evidence while excluding accommodation and private rationale.
7. A human reviewer records decision, reason, overrides, unresolved risk, and
   additional training separately. No composite, rank, recommendation, match
   score, automatic hire/assign/reject, or outcome guarantee exists.

## Outcomes and validation

1. Authorized reviewer records source-labelled first-shift, 30-, 90-, or 180-day outcomes with purpose and authority.
2. Local dashboard shows descriptive within-organization aggregates, denominators, missing counts, date range, and caveats.
3. Care4 does not infer causation or send analytics.

## Privacy and operations

Privacy center provides notice/grant review, revocation, retention, authority
status, export, and deletion. Requests follow explicit review/state machines;
raw media needs separate authorization and is excluded from ordinary exports.
A current human-reviewed package may create a separately encrypted, redacted
result available only inside Care4 to an exact active family role and recipient
mapping. An authorized publisher preview uses the same summary service without
impersonating family access. Audit-chain and system-doctor pages expose safe
verification status. Errors distinguish validation, authorization, conflict,
unavailable, and server failure without revealing sensitive content or object
existence.

See the [README walkthrough](../../README.md) for the seeded demonstration and [limitations](limitations.md) before any evaluation.
