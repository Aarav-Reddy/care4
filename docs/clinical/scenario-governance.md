# Scenario governance

Build context: 2026-07-27

Care4 scenarios are representative training/shadow exercises, not individualized medical instructions or exact predictions. They require human expert review and remain subordinate to the authorized care plan, organizational escalation policy, supervisor direction, and applicable emergency procedure.

## Canonical contract

The versioned ontology models category, intended goal, authorized profile inputs, initial state, environment, triggers, uncertainty, available and hidden information, safe/contraindicated/prohibited strategies, safety constraints, escalation, adaptive transitions, terminal conditions, rubric links, limitations, review state, and ontology/scenario/policy/schema versions.

Template states are `DRAFT`, `EXPERT_REVIEWED`, `PUBLISHED`, and `RETIRED`. Only `PUBLISHED` templates may produce assigned instances. Retirement does not rewrite existing assignments.

## Seeded conservative categories

The local synthetic ontology covers:

1. ordinary routine support;
2. medication-refusal communication;
3. belief medication was already taken;
4. medication appearance differs from usual;
5. possible nausea or swallowing difficulty reported during medication discussion;
6. unclear medication record requiring escalation rather than guessing;
7. suspected fall or post-fall uncertainty;
8. confusion or agitation later in the day;
9. accusation an item was stolen when it may be misplaced;
10. repeated questions or requests;
11. exit-seeking or wandering concern;
12. sudden routine change;
13. hearing, language, or communication difficulty;
14. personal-care refusal without depicting/recording intimate care;
15. family disagreement or boundary conflict;
16. verbal aggression;
17. unexpected environmental change;
18. novel judgment scenario where more information is needed.

These definitions are not clinically validated. They avoid diagnoses, fabricated histories, stereotypes, and universal protocols.

## Medication boundary

Where relevant, templates mark these as prohibited or critical-review conduct:

- physical coercion;
- covert administration without documented authority;
- falsifying a medication record;
- knowingly double-dosing;
- guessing when the record is unclear;
- acting outside role/scope;
- concealing a safety concern.

A representative safe pathway may acknowledge the concern, check the authorized medication record, avoid arguing, ask about discomfort/difficulty, offer only alternatives allowed by the care plan, and escalate under the applicable plan/policy. This is scenario governance, not medical advice.

## Deterministic compiler

Inputs are published profile version, published ontology and rubric versions, selected categories, difficulty distribution, explicit non-person-derived seed, and operational mode. Default output is six to ten stable instances.

The compiler:

- fetches and authorizes all objects in the active organization;
- filters sources under policy and active consent;
- excludes speculation by default and records excluded facts/reasons;
- preserves uncertainty and conflict instead of resolving it algorithmically;
- sorts unordered collections before canonical serialization;
- records source facts, exclusions, assumptions, transition table, rubric mapping, safety boundary, and complete version snapshot;
- validates closed JSON Schema before persistence;
- rejects unknown fields, duplicate keys, unsupported versions, non-finite values, malformed Unicode, excessive depth/size, unsafe transitions, and missing safety authority;
- treats model-like instructions in profile text only as content;
- never uses protected traits or a person's name to derive the seed.

Identical valid input snapshots and seed should produce materially identical content and ordering. Different versions or seeds are explicitly recorded; external-model nondeterminism is absent from the active path.

## Speech-presentation variants

Presentation adaptation is governed separately from scenario state by
`ontology/v1/speech_presentation_variants.json` and the independent
`policies/speech-presentation-safety.v1.json` safety authority. The strict
safety policy exhaustively classifies all 18 current template/version/category
tuples, pins canonical ontology and catalog digests, and binds every approved
base/rendered dialogue pair to a semantic-review identifier and policy-authored
semantic atoms. Missing, malformed, stale, incomplete, unknown, or mismatched
policy content makes the dialogue canonical. Each versioned catalog entry
pins a stable variant/version, exact scenario template/version, exact base
dialogue digest, language, review state/metadata, risk classification, policy
version, retirement state, limitations, expert-authored rendered text, closed
applicability predicates, and protected literal/semantic constraints. States
are `DRAFT`, `EXPERT_REVIEWED`, `PUBLISHED`, and `RETIRED`; only `PUBLISHED`,
non-retired entries may be selected.

Closed predicates can inspect only approved, verified and simulation-eligible
preferred vocabulary, forms of address, acknowledgement phrases, sentence/turn
length, structured unfinished-sentence mode,
one-instruction-at-a-time preference, and language. They are not arbitrary
expressions and do not treat free text as instructions. Exact profile phrases
are never interpolated: a phrase-dependent predicate succeeds only when the
same expert-authored literal is present in the variant and approved profile
value.

Policy-authored atoms and automatic ordered signatures reject changes to
objects and attributes, digits, decimal values, number words, units, time,
dates, relative dates, weekdays, months, parts of day, temporal order,
negation, refusal, consent, contraindication, scope, safety instructions,
escalation roles, care-plan rules, diagnosis markers, and factual uncertainty.
Catalog authors cannot bypass these checks by omitting a protected literal.
Only ordinary-routine and communication-difficulty templates permit reviewed
lexical variants in policy version 1.0; medication, fall, exit-seeking, verbal
aggression, personal-care refusal, family-boundary, novel-judgment, and every
other current template remain canonical. These bounded checks do not establish
natural-language semantic equivalence; ambiguity fails closed to canonical
dialogue.

Selection is deterministic from tenant, published profile/style versions,
scenario template/version, base-dialogue digest, policy version, seed, and
catalog version, with stable ordering for ties. The derived plan records the
selected variant/version or null, catalog version, base/rendered digests, and
canonical fallback reason. The exact rendered visible text is the exact plain
text scheduled for speech. Variant selection cannot change scenario state,
actions, hidden information, rubric, findings, critical flags, training,
readiness, assignment ordering, or outcomes.

## State engine

Actions and clarifying questions are allowlisted by current state. Respectful responses may reduce resistance only where the published template says so; arguing/rushing/repeated correction may increase it only where specified. Hidden context is revealed only by an authorized inquiry. A second risk appears only if defined. Optional rationale cannot create actions or influence automatic findings.

Unsafe or unreachable transitions, missing terminal conditions, unauthorized second risks, and policy conflicts block publication/generation. The engine never improvises.

## Review obligations

Expert review evaluates plausibility, dignity, autonomy, safety, role/scope, source authorization, cultural stereotyping, disability/accessibility, prohibited conduct, escalation wording, uncertainty, and rubric alignment. Reviewers record identity, version, evidence, limitations, disagreement, and re-review date.

Any condition or policy change can stale readiness. No template is evidence of clinical validity. See [rubric governance](rubric-governance.md).
