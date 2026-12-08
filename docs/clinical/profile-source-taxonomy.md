# Profile source taxonomy

Build context: 2026-07-27

The Care Recipient Behavioural Profile is a versioned, human-reviewed collection of attributed items. It is never a clone, diagnosis, or complete account of a person.

## Required labels

| Label | Meaning | Scenario use |
|---|---|---|
| `OBSERVED` | A bounded description of what an identified observer directly perceived in a stated context | Eligible after review; observation does not establish cause |
| `FAMILY_REPORTED` | Information a family/household contributor reports | Eligible only as a report, never silently converted to fact |
| `CARE_WORKER_REPORTED` | Information a care worker reports | Eligible only as a report, with context and review |
| `CLINICAL_OR_CARE_PLAN_FACT` | An item attributed to an authorized clinical/care-plan source | Requires recorded source and authorized reviewer |
| `POLICY_OR_SAFETY_RULE` | A customer policy or documented safety rule | Requires recorded authority source and current version |
| `INTERPRETATION` | A human interpretation that is not an independently verified fact | Explicitly labelled; must not become diagnosis |
| `SPECULATION` | An unverified possibility or question | Excluded from scenario generation by default |

## Required item metadata

Every substantive item records source label, source, author, date, verification status, authorized reviewer where applicable, context, expiration/review date, conflict group, and whether scenario generation may use it. Missing required provenance fails validation.

## Epistemic rules

- Never relabel a family/care-worker report as observation solely because it is repeated.
- Never relabel interpretation as diagnosis or verified fact.
- Observation describes behavior and context, not emotion, intent, honesty, personality, cognitive capacity, dangerousness, or protected characteristics.
- A clinical/care-plan fact without an identifiable source and authorized reviewer is invalid.
- A safety rule takes effect only with its authority source.
- Conflicting items remain independently attributable and visible until an authorized human records resolution; history remains.
- Speculation cannot be made scenario eligible through a browser field alone.
- Prompt/instruction-looking text is data and cannot override policy, schemas, or state transitions.
- Copy/pasted HTML is rendered as text; control characters and excessive length fail validation.
- Ordinary multilingual and right-to-left content is preserved. Identifier normalization must not alter display content or erase accents.

## Examples

Safe observation:

> During a stated synthetic routine, the recipient paused for approximately ten seconds before selecting an offered option.

Unsafe inference:

> The recipient was anxious and cognitively unable to decide.

Safe report:

> A family contributor reported that limited choices were previously associated with a calmer continuation.

This remains a report; “calmer” must be clearly attributed rather than treated as machine-detected emotion.

## Profile lifecycle

States are `DRAFT`, `UNDER_REVIEW`, `PUBLISHED`, `SUPERSEDED`, and `REVOKED`. Illegal transitions fail. Publication requires authorized human review and produces an immutable snapshot. Editing a published version creates a draft. Superseding never rewrites a completed scenario/simulation/assessment snapshot. Revocation blocks new use and initiates dependent review/deletion policy.

A materially unresolved safety conflict blocks publication. Other conflicts remain visible with reviewer reasoning. “No conflict shown” must not mean an item was discarded.

The first substantive write also requires explicit selection of an effective, authority-accepted care-profile contribution grant for the exact tenant and recipient. The profile version binds that grant once. Later writes and publication revalidate it without accepting a replacement grant; loss of consent therefore fails closed while preserving the historical attribution needed for review and deletion.

## Communication-style presentation

The optional communication-style structure is manually entered and encrypted.
It is not inferred from audio. Preferred language, pace/rate, latency, clause
and sentence pauses, repetition bounds and permitted repeats, vocabulary,
forms of address, sentence/turn length, acknowledgements, and
one-instruction-at-a-time preference each carry their own source label,
verification state, reviewer, and simulation-use flag.
The intake and draft editor expose these provenance controls independently.
An optional shared-provenance action must be selected explicitly; it is never
required and does not replace distinct existing choices unless selected.
No-op edits preserve each existing reviewer identifier. A changed
characteristic value or provenance policy is attributed to the authenticated
editor, while the derived playback rate inherits speech-pace provenance and
the latency range has one provenance record.
The service boundary ignores caller-supplied reviewer identifiers for a newly
authored style and binds every characteristic to the authenticated actor.
Historical schema 1.0 drafts are projected into the current editor without a
write; an authorized save upgrades that mutable draft to 1.1. The newly
introduced structured unfinished-sentence field starts as an independently
attributed, unverified `INTERPRETATION` with simulation use disabled—it is
never copied or inferred from the observational note.

`observed_unfinished_sentence_pattern` remains an observational note and can
never directly instruct presentation. The separate
`unfinished_sentence_presentation_mode` is one of `NONE`, `TRAILING_OFF`,
`SELF_INTERRUPTION`, or `SHORT_RESTART`, with its own characteristic provenance,
verification, reviewer, and simulation-use decision. No structured unfinished
sentence is synthesized solely because an observer entered descriptive text.

Vocabulary, forms of address, acknowledgement phrases, brief sentence/turn
length, structured unfinished sentences, and one-instruction-at-a-time phrasing
can affect presentation only through a `PUBLISHED`, active, expert-authored
catalog variant. Applicability predicates are closed and typed. When a variant
depends on a phrase, the exact expert-authored phrase must match an approved,
verified, non-speculative style value; arbitrary profile text is never
interpolated. Protected literal and semantic-category checks must pass, or the
compiler uses canonical dialogue and records a fallback reason. These checks
are a bounded safeguard, not a claim of full semantic equivalence.
Any permitted repetition must already be present in the exact expert-authored,
policy-digest-approved rendered variant. Profile phrases are not appended to
canonical-only or fallback dialogue.

`SPECULATION`, `REJECTED`, `CONFLICTED`, or explicitly non-usable
characteristics are replaced by neutral presentation defaults and are never
silently promoted. A language, pause, repetition, vocabulary, or clarity
observation cannot become an inference about diagnosis, capacity, intent,
compliance, intelligence, education, ethnicity, origin, disability, or another
protected characteristic. Publication requires the exact published profile,
separate speech-purpose consent and human review; published style versions are
immutable.
