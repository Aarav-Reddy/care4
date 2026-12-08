# Model and integration boundaries

Build context: 2026-07-27

## Active behavior

The only active scenario adapter is a deterministic, rule-based local compiler. The active simulation is text-authoritative and follows a versioned state machine. It never improvises beyond published transitions. Candidate rationale is stored as reviewer evidence and is not parsed, classified, summarized, or scored automatically. An optional browser-local speech presentation may read the exact already-visible rendered synthetic dialogue; it does not change state or evidence.

There is no vendor SDK, API-key prompt, remote endpoint, hosted inference,
runtime download, external analytics, or hidden fallback in the active
application. Node is not an application dependency or toolchain: an existing
local Node executable is used only by the verifier to run syntax and
dependency-free behavioral tests.

## Capability boundary

The canonical capability manifest, `policies/capabilities.v1.json`, not this document, drives startup checks, the capability UI, doctor output, and the forbidden-capability checker. Expected governance states include:

- `ACTIVE_LOCAL`: implemented local capability allowed in the current mode;
- `DISABLED`: implemented boundary not enabled;
- `PROHIBITED`: behavior the product must not implement;
- `FUTURE_REVIEW_REQUIRED`: interface boundary requiring evidence and approval before implementation.

An unavailable adapter must return an explicit `UNAVAILABLE` result and receive no payload. It may not silently route to another service.

## Disabled interfaces

The repository defines or anticipates narrow interfaces for:

- governed scenario-drafting assistance;
- local text generation;
- approved care-system integrations;
- privacy-preserving aggregate analytics.

They are future review boundaries, not working integrations. No claim is made
that a generative text model, EHR/ATS connector, federated
analytics system, secure aggregation protocol, or differentially private
benchmark exists. The separate non-identifying speech feature is active local
application code: Django validates and encrypts manually entered style data and
deterministic presentation plans, while actual speech synthesis occurs only in
the browser. The local English demo can use one separately installed public
KittenTTS model and a fixed stock preset. A dedicated worker uses ONNX Runtime
Web to produce temporary samples. Other modes use eligible device voices.
The server serves verified public model files on loopback. A separate Wav2Vec2 worker transcribes optional English speech for the fictional C-201 rehearsal. Each turn requires explicit consent and confirmation of a listed action. Audio and draft words stay in browser memory.

## Prohibited uses

Care4 policy prohibits active:

- automatic hiring, rejection, assignment, diagnosis, clinical decision, or emergency action;
- facial, gaze, expression, vocal-emotion, accent, personality, credibility, honesty, intent, dangerousness, cognitive-capacity, or protected-characteristic inference;
- exact voice cloning, voiceprints, biometric identity, or recording as identity proof;
- remote text-to-speech, raw care-recipient audio playback to candidates, or generated voice export;
- candidate camera capture, audio retention, or microphone input outside the scoped C-201 practice turn;
- covert, continuous, intimate, or deliberately provocative recording;
- general-model training on operational or customer content;
- telemetry or third-party analytics in sensitive workflows;
- prompt-driven permission, policy, score, record, or executable-command changes.

## Model-output handling for a future implementation

Any future model output is untrusted. Before reaching a person or changing state it would require:

1. purpose-specific consent and tenant authorization;
2. minimum necessary, pseudonymous inputs;
3. an approved model, data-flow, license, retention, and security record;
4. strict versioned schema validation and bounded fields;
5. prohibited-content and instruction-boundary enforcement outside the prompt;
6. explicit evidence, uncertainty, and source separation;
7. deterministic or recorded reproducibility limits;
8. human review before consequential use;
9. offline failure behavior with no silent cloud fallback;
10. threat modeling, fairness/accessibility evaluation, legal review, and operator approval.

Prompts alone cannot enforce consequential policy.

## Browser-local synthetic speech boundary

`non_identifying_local_synthetic_speech` is an opt-in presentation layer for
already-visible simulated dialogue. Its server boundary consists of strict
communication-style and utterance-plan schemas, encrypted versioned records,
eligibility/revocation services, a versioned expert-authored presentation
catalog, an exhaustive independent semantic-safety policy, and the
candidate-page projection. The policy classifies every current exact
template/version/category, pins canonical ontology/catalog digests, and binds
each approved base/rendered digest pair to reviewed semantic atoms. A catalog
entry is selectable only
when it is published, active, pinned to the exact scenario/template/base
dialogue, and its closed typed predicates match verified, non-speculative
profile characteristics. No arbitrary expression or profile text executes or
is interpolated. Policy atoms and ordered automatic factual signatures fail
closed to canonical dialogue; they are bounded safeguards, not proof of full
natural-language equivalence. Only ordinary-routine and communication-
difficulty templates permit lexical variants in policy version 1.0. All other
current templates, including medication and fall scenarios, remain canonical.

The schema 2.0 plan records catalog and selected-variant versions, base/rendered
dialogue digests, a canonical fallback reason, and a JavaScript-safe integer
seed. Historical schema 1.0 plans are marked stale, not rewritten. Text reaching
`SpeechSynthesisUtterance` must be bounded plain Unicode: markup,
XML/HTML/SSML, HTML/XML character references, control characters, lone
surrogates, voice names, and voice URIs are rejected in domain and controller
validation. The visible rendered text is the exact text scheduled for speech.

Speech execution is confined to the governed local asset and candidate-session
controller. The device path selects only browser-reported local voices.
The English loopback demo also supports a verified local model.
Both paths accept only authorized displayed dialogue and the fixed disclosure.
The controller creates no retained or exported audio. It
must not recreate unique timbre, construct a voiceprint, provide identity
evidence, expose a care recipient's raw recording, contact a remote TTS
service, or affect scoring.

The Django process can verify the declared capability, schema/domain controls,
and browser implementation markers but cannot test a particular browser/device
or installed local-voice inventory. Doctor therefore reports browser runtime
support as `UNAVAILABLE` server-side while separately reporting the
implementation and `text_simulation` fallback as active. A browser's
`localService` flag is an enforced eligibility signal, not independent proof of
vendor internals or identical rendering across devices. See
[ADR 0006](../decisions/0006-browser-local-non-identifying-synthetic-speech.md).

Executable Node built-in tests cover deterministic local-voice selection,
queueing, pauses/latency/repetition, disclosure ordering, controls,
cancellation, unsafe plans, and absence of browser-network/capture/storage
calls through dependency-injected fakes. They do not execute a real browser or
prove its speech engine, voice inventory, `localService` claim, pronunciation,
permissions, or assistive-technology behavior; those remain manual.

## Integration boundary

Future care-system connectors must be tenant scoped, least privilege, explicitly configured, schema versioned, time-bounded, auditable, and fail closed. They must not trust remote tenant identifiers, silently sync extra fields, or make a generated view authoritative. No connector is active in this build.
