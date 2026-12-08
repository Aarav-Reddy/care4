# ADR 0006 — Browser-local non-identifying synthetic speech

Date: 2026-07-26  
Amended: 2026-07-30 after final audit correction  
Status: Accepted for the local pilot

## November 2026 amendment

The December voice lab uses a separate process and enrollment. This browser presentation decision governs the care application.
See [the private voice lab decision](0008-local-self-voice.md).

The operator approved KittenTTS weights and ONNX Runtime Web for the English loopback demo.
The original browser voice path below still applies to device speech.
Eligible candidates can select the local model after setup.
A dedicated browser worker reads fixed public files and synthesizes each authorized chunk.
A sound buffer holds samples until playback or cancellation.
The model uses one stock preset and a fixed pronunciation list.
The worker receives no recordings, identity data, or candidate responses.
The worker response alone permits WebAssembly compilation.
The page keeps its usual script restrictions.
Stopping speech terminates the worker and releases its audio resources.
A revocation message locks playback until the candidate opens a newly authorized page.
The separately approved English C-201 practice route also supports brief, opt-in microphone turns.
Wav2Vec2 reads the words on the device. The candidate reviews the text and confirms one scenario action.
A real speaker can authorize specific presentation choices through the gated local training review.
Audio input and spoken presentation use separate permissions.
The historical device-only decisions below describe the earlier release.
See [setup, checks and rollback](../operations/local-voice.md).

## Context

Some candidates may benefit from hearing already-visible simulated dialogue. That presentation can improve usability for an individual without collecting candidate speech or creating evidence about how the candidate sounds. A hosted speech service, raw care-recipient playback, or identity-preserving synthetic voice would create unnecessary disclosure, biometric, impersonation, consent, accessibility, and secondary-use risk.

Browser speech support and installed voices vary by browser, operating system, device, language, and local configuration. The Django process cannot prove that a browser supports speech synthesis or that a suitable local-only voice is installed.

## Decision

Implement an optional presentation capability identified canonically as `non_identifying_local_synthetic_speech`.

- The capability is `ACTIVE_LOCAL`. The original scenario dialogue and state
  remain authoritative.
- An authorized reviewer manually enters a strict, encrypted, versioned
  communication-style record against an exact published profile and
  purpose-specific consent grant. Each characteristic retains its own source
  label, verification state, reviewer, and simulation-use flag. No recording or
  automatic analysis populates it.
- A deterministic server-side compiler creates an encrypted
  `SyntheticUtterancePlan` for an exact scenario turn, profile/style version,
  policy version, and seed. The plan contains only bounded presentation
  instructions and cannot change scenario state, evidence, rubric findings, or
  assessment.
- Preferred vocabulary, forms of address, acknowledgements, sentence/turn
  length, structured unfinished-sentence presentation, and
  one-instruction-at-a-time phrasing can affect output only through
  `PUBLISHED`, non-retired expert-authored entries in
  `ontology/v1/speech_presentation_variants.json`.
- Catalog selection uses only closed typed predicates. A phrase-dependent
  predicate requires an exact match to an approved, verified, non-speculative
  profile value already authored into the variant. It never interpolates
  arbitrary profile text or executes an expression.
- The independent
  `policies/speech-presentation-safety.v1.json` classifies every current
  template/version/category. Only ordinary-routine and communication-difficulty
  entries allow reviewed lexical variants; the other sixteen are
  `CANONICAL_ONLY`. Unknown, missing, malformed, future, mismatched, or stale
  policy state fails closed to canonical dialogue.
- Each eligible variant is authorized by an independent policy entry that pins
  the scenario template/version/category, exact base and rendered digests,
  variant ID/version, semantic-review identifier, and policy-authored semantic
  atoms. Ordered automatic signatures protect bounded numbers and number words,
  quantities/units, dates/times/parts of day, temporal ordering, negation,
  refusal, uncertainty, factual attributes, boundaries, escalation roles, and
  diagnosis markers. Catalog authors cannot opt out by omitting a literal.
  These checks reduce bounded substitution risk; they do not establish complete
  natural-language semantic equivalence.
- Repetition remains limited to an explicitly permitted phrase/question already
  repeated in the exact expert-authored, policy-digest-approved rendered
  variant. Compilation records that reviewed repetition but never appends a
  profile phrase to canonical-only or fallback dialogue.
- Profile publication, accepted authority, exact speech-purpose consent and
  collection scope, organization enablement, supported mode, and
  safety-conflict checks are enforced before compilation and again before a
  plan is read.
- The browser execution boundary is confined to
  `static/js/local-synthetic-speech.js` and the candidate-session root marked
  `data-synthetic-speech-controller`.
- It uses browser `speechSynthesis` only after a user action and selects only a voice whose browser metadata reports `localService === true`.
- It never starts automatically and has explicit Play, Pause, Resume, Stop,
  Replay, mute/text-only, and bounded rate controls.
- The fixed visible disclosure remains on the page and its audible equivalent
  completes before the first synthetic turn.
- Starting a session requires acceptance of current candidate notice
  `candidate-notice-1.1`; the service verifies both that version and the
  SHA-256 digest of the current disclosure text so a stale acceptance cannot
  silently authorize the changed speech disclosure.
- Visible text remains the complete authoritative interaction and the active
  fallback. `rendered_display_dialogue` is bounded plain Unicode, and its exact
  value is the exact text scheduled for speech. XML, HTML, SSML, processing
  instructions, declarations, script/style markup, HTML/XML character
  references, control characters, lone surrogates, voice names, and voice URIs
  fail validation rather than being escaped into speech.
- Speech output is transient. It is not uploaded, persisted, recorded, downloaded, exported, audited as content, scored, or included in an assessment package.
- Speech output uses the sound device. A separate C-201 input control requests a microphone for each authorized practice turn.
- It does not ingest or play a care recipient’s raw recording and does not attempt to reproduce unique timbre.
- The exact system voice name is not persisted or treated as reproducible across
  devices. Bounded BCP 47 matching is case-insensitive and canonical only for
  comparison/display. Repeated references to the same voice object are
  deduplicated; distinct local voices sharing one normalized language/name key
  are ambiguous and force text-only mode rather than using browser array order.
  Language syntax uses explicit ASCII BCP 47 token classes so Unicode
  case-fold lookalikes are rejected. Ambiguity forces text-only even when it
  appears in the first delayed inventory before any voice was selected.
  `voiceURI` is neither read nor used. Eligible local voices are selected by
  requested language and a unique stable generic key, never identity, perceived
  gender, age, ethnicity, origin, accent, or similarity to a recording.
- Free text, writing style, speech availability, chosen voice, playback rate,
  and use or non-use of the control do not affect assessment.

The server-side doctor reports implementation presence separately from browser runtime support. Browser/device and installed-local-voice availability are `UNAVAILABLE` to server-side verification; that expected result does not disable the text fallback.

The browser-visible plan contract is schema version 2.0. Its
`deterministic_seed` must be a non-boolean integer from zero through
`9_007_199_254_740_991`; Python rejects unsafe values and JavaScript
independently requires `Number.isSafeInteger`. The full SHA-256 derivation ID
remains the higher-entropy identity. The plan records catalog and selected
variant identifiers/versions, exact base/rendered dialogue digests, and a
canonical fallback reason. Existing current schema 1.0 plans are preserved as
historical encrypted records but migrated to `STALE` with
`PLAN_CONTRACT_V1_JS_UNSAFE_SEED`; a current plan must be regenerated through
the ordinary consent-checked path.

## Prohibited adjacent capabilities

The canonical manifest keeps these separate capabilities `PROHIBITED`:

- `remote_text_to_speech`;
- `care_recipient_raw_audio_playback_to_candidate`;
- `generated_voice_export`;
- `candidate_audio_capture`;
- `candidate_microphone_capture`;
- `candidate_voice_analysis`;
- `voiceprint_creation`;
- `exact_voice_cloning`.

No consent or configuration switch may activate a prohibited capability in this build.

## Alternatives considered

- Hosted TTS: rejected because it introduces an external recipient of sensitive dialogue and an online dependency.
- Bundled speech model or voice asset: rejected because no model/voice dependency, runtime download, provenance review, or resource budget is approved.
- Raw care-recipient playback: rejected because candidates must not receive raw recordings.
- Default browser voice without checking `localService`: rejected because it could permit an implementation-dependent remote voice.
- Audio generation/export: rejected because reusable artifacts expand impersonation, redistribution, retention, and access-control risk.
- Autoplay: rejected for accessibility, control, and dignity reasons.

## Safety, privacy, and accessibility

The feature is presentation, not a simulation authority, accommodation substitute, identity signal, voice analysis tool, or assessment construct. It must expose a clear unsupported/no-local-voice state, preserve keyboard operation, stop on request and navigation, avoid timed response pressure, and leave every action possible from visible text alone. Latency, chunk pauses, rate, and repetition are bounded in the strict plan schema and controller; candidate-provided SSML, HTML, scripts, voice names, voice URIs, or executable markup are never accepted.

Pending utterances and timers are cancelled on Stop, pause/abandonment or
scenario mutation, text-only/mute/rate change, visibility loss, page lifecycle
and navigation events, browser errors, and an observed same-origin revocation
broadcast. Sign-out is a CSRF-protected `POST`; the capture-phase form-submit
handler cancels playback before that navigation rather than depending on an
unsafe logout link.

The speech core and controller are dependency-injected sufficiently for
executable Node built-in tests. Deterministic fakes cover support and voice-list
states, local-only selection, unsafe/malformed plans, queue/chunk/pause order,
disclosure, controls, lifecycle/revocation/error cancellation, and prohibited
network/capture/storage surfaces. This is behavioral proof of the isolated
JavaScript state machine, not browser/device or assistive-technology
certification.

Browser metadata is not a proof about vendor internals. A browser or operating system may implement speech differently than expected. Manual offline tests must therefore record browser/OS, support, available local voices, language behavior, keyboard and screen-reader interaction, stopping/navigation behavior, and network observations. No WCAG, privacy, or legal conclusion follows from implementation.

## Migration and rollback

This adds the organization enablement field, purpose-specific consent enum,
encrypted communication-style and utterance-plan models, and ordinary Django
migrations:

- `organizations.0002_organization_synthetic_speech_enabled`;
- `governance.0009_alter_consentgrant_purpose`;
- `care_profiles.0007_communicationstyleprofile_and_more`;
- `care_profiles.0008_alter_communicationstyleprofileversion_content_record`;
- `simulations.0005_syntheticutteranceplan`;
- `care_profiles.0009_communication_style_schema_1_1`;
- `simulations.0006_utterance_plan_contract_v2`.

It adds no retained audio, model, voice asset, dependency, lockfile change, or
network endpoint. A functional rollback first disables the organization gate
and removes the optional browser controller while leaving text simulation
unchanged. Existing encrypted style/plan records remain governed by retention
and deletion until a separately tested data migration removes them; rollback
must not discard accountable data, silently make a schema 1.0 plan current, or
replace the feature with remote TTS or raw playback.

## Verification

The strict capability schema binds the active implementation to
`UNAVAILABLE_SERVER_SIDE` browser runtime support and the active
`text_simulation` fallback. Domain and schema tests cover source provenance,
closed catalog predicates, semantic constraints and canonical fallback,
consent/authority/gate eligibility, immutability, encryption, revocation,
JavaScript-safe seeds, plan staleness, plain-text/SSML rejection, bounded
deterministic plans, stable canonical serialization, and derived-only behavior.
The forbidden-capability checker constrains the browser asset and controller
boundary, requires the local-voice marker, and rejects network, capture,
audio-processing, audio-persistence, raw-playback, and export implementations.
The browser-JavaScript checker runs syntax checks and executable Node built-in
behavioral tests when Node is present; absence is `UNAVAILABLE`, not a pass. UI,
doctor, template, policy, security, and privacy tests cover the remaining
contract. Browser/device playback behavior still requires the manual matrix;
automated tests do not establish that a suitable local voice exists or that a
browser vendor keeps processing on device.
