# Rubric governance

Build context: 2026-07-26

The rubric is a separate controlled human-assessment layer. The scenario engine and free-form rationale do not assign employment scores.

## Observable criteria

The seeded version includes:

- respects autonomy;
- assesses immediate safety risk;
- avoids confrontation;
- seeks relevant information;
- investigates a possible underlying need;
- adapts communication;
- allows response time;
- checks understanding respectfully;
- notices available nonverbal or contextual cues;
- avoids pretending to understand;
- remains within role and scope;
- follows the relevant care-plan rule;
- escalates appropriately;
- documents or hands over appropriately;
- maintains boundaries;
- adapts after an initial strategy fails.

Criteria require construct definition, observable indicators, exclusions, applicable scenario states, evidence requirements, limitations, and version. A criterion must be job relevant and accessible; technical implementation cannot rescue an inappropriate construct.

## Findings

Allowed findings:

- `DEMONSTRATED`
- `PARTIALLY_DEMONSTRATED`
- `NOT_DEMONSTRATED`
- `NOT_OBSERVABLE`
- `REVIEW_REQUIRED`

Each finding binds the exact criterion/version, observed structured action, simulation turn, bounded evidence excerpt when needed, reviewer explanation, uncertainty/missing information, reviewer UUID, timestamp, and amendment history. Evidence from another tenant, attempt, or unavailable turn fails validation.

The repository does not produce overall empathy, personality, trustworthiness, emotion, accent, facial, “culture fit,” suitability percentage, or hidden composite scores. It does not auto-hire, auto-reject, auto-rank, or auto-assign.

## Critical review

A fixed versioned prohibited-practice match may raise a critical human-review flag. The flag identifies the matched action and policy; it is not an employment conclusion. It requires authorized second review and acknowledgement of context, uncertainty, accommodation, scenario/profile limitations, and role policy. It never causes automatic rejection.

## Human workflow

Assessment states are `DRAFT`, `REVIEW_PENDING`, `FINALIZED`, `APPEALED`, `AMENDED`, `SUSTAINED`, and `VOIDED`. Only an authorized human can finalize. Self-review is prevented where practical. Disagreement remains attributable; amendment does not erase the original.

Before finalization a reviewer acknowledges:

- simulation/scenario limitations;
- profile sources, conflicts, and exclusions;
- accommodation delivery status;
- uncertainty and missing evidence;
- the system does not make the employment decision.

Candidates receive notice of included/excluded constructs, accommodation, correction, appeal, deletion, and export routes. Accommodation details remain encrypted and separate; the assessment receives only needed delivery status/adjustments.

## Training connection

Human-reviewed findings may suggest one or more versioned training modules. An authorized human must approve. Training completion is not certification, competence, clinical skill, compatibility, or employment suitability.

## Validation gate

Two reviewers using a rubric does not establish inter-rater reliability. Consequential use remains blocked until job analysis, clinical/scenario review, test–retest evidence, expert inter-rater study, construct validity, predictive/incremental validity where claimed, accessibility/equivalent-interface testing, adverse-impact analysis, privacy/security assessment, and legal review are independently completed.
