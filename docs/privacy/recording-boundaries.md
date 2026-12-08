# Recording boundaries

Build context: 2026-07-27

Routine-interaction recording is optional, high-risk, and globally disabled by default. The preferred pilot path is manual structured annotation without media.

## Permitted routine examples

After every gate is met, limited ordinary contexts may include:

- morning greeting;
- offering tea, food, or water;
- routine medication reminder;
- choosing clothes or an activity without intimate care;
- preparing to leave;
- looking for a misplaced object;
- moving between rooms or activities;
- familiar non-intimate care task;
- small naturally occurring interruption;
- ordinary change of plan.

A label does not make a context safe. The human operator must confirm the actual context, third parties, current willingness, purpose, and authority.

## Prohibited contexts and conduct

Reject or stop:

- bathing, toileting, intimate dressing, wound care, medical procedures, or private examinations;
- covert capture, background/continuous surveillance, or capture after objection;
- deliberate provocation, manufactured distress, crisis staging, or an interaction created to elicit a reaction;
- uninvolved third-party recording without an accepted basis;
- recording where the care recipient appears unwilling;
- unrelated reuse, raw care-recipient playback to candidates, remote TTS, generated voice export, identity verification, voiceprints, exact voice cloning, candidate voice analysis, or automatic face/speech/emotion/diagnosis/behavior analysis.

Prior representative consent does not override present objection or apparent unwillingness. Software cannot determine legal authority, capacity, emotion, or willingness. Operator attestation records responsibility; it is not machine verification.

## Required gates

Recording requires global feature enablement, organization privacy-administrator enablement, active recording and retention consent, accepted authority review, current notice/version/scope, visible disclosure, an allowed context, and operator/third-party attestations. Revocation or expiry during upload blocks finalization.

## Capture experience

- Explicit Start and Stop; never automatic.
- Start is disabled synchronously before permission is requested; a second
  simultaneous request cannot begin.
- A generation token invalidates late permission results after discard,
  navigation, visibility loss, or a replacement request. Every track from an
  invalidated result is stopped before any recorder can be created.
- Visible indicator throughout active capture.
- 120-second hard maximum and automatic stop.
- Cancel and local discard.
- Navigation before confirmation stops and discards locally.
- No background continuation or silent retry.
- No upload until the operator reconfirms context and consent.
- Cumulative in-memory chunks are bounded at 15 MiB. One byte above the limit
  stops and discards capture, clears any file control and timer, stops every
  track, reports a bounded error, and prevents submission.
- Recorder error, inactive stream, ended track, construction failure, repeated
  Stop/Discard, visibility/page lifecycle loss, and initialization cancellation
  all converge on idempotent cleanup.
- Entering `STOPPING` starts a separate five-second finalization watchdog.
  Missing final recorder events fail closed: the operation generation is
  invalidated, chunks and file input are cleared, tracks and both timer handles
  are released, submission remains blocked, and late events cannot restore a
  reviewable capture.
- Unsupported browser uses the fully functional manual-annotation path.

## Human annotation

The application makes no automatic media inference. A human may record structured, source-labelled observations about pace, approximate volume, latency, pauses, repetitions, word finding as observed, unfinished sentences, reduced clarity/slurring as observed, language, vocabulary, address, described gestures, communication approach, immediate preceding event/request/response, helpful action/outcome, and previously reported unhelpful action.

Objective observation, family/care-worker report, verified care-plan fact, interpretation, and speculation remain separate. Annotation must not infer diagnosis, emotion, intent, honesty, personality, dangerousness, cognitive capacity, or protected characteristics.

## Storage and use

Raw uploads are limited to 15 MiB both by cumulative browser capture and
authoritative server validation, a small validated browser-container allowlist,
authenticated encrypted storage, generated internal names, and default
seven-day/ordinary maximum 30-day retention. Client state is a usability and
memory safeguard, not an authorization or security substitute. Raw media is not
exposed to candidates, included in ordinary assessment/privacy exports, sent
to a model, used as identity evidence, or used for general training.

The speech model presents the visible dialogue. It receives approved settings and text. A permitted reviewer can listen to an authorized source sample. See the [sample voice guide](../operations/consented-sample-voice.md).

The model creates temporary sound in the browser. The separate C-201 rehearsal offers local dictation. Each microphone turn requires consent and stops after 12 seconds. The candidate reviews the draft and confirms a listed action. Audio and draft words stay in browser memory. Its presence
does not widen recording consent or authority. It instead requires its own
`NON_IDENTIFYING_SYNTHETIC_SPEECH_PRESENTATION` grant and
`SYNTHETIC_SPEECH_CHARACTERISTICS` scope; recording consent cannot substitute
for that separate purpose.

Container checks are not antivirus. Media-parser and malware risk remains even with encrypted storage. The active application does not decode or analyze content. External backups and copies remain the customer's responsibility.

The dependency-injected capture core has executable Node built-in tests for
double Start, late permission resolution, recorder/stream/track failure,
duration and byte boundaries, construction failures, lifecycle cancellation,
confirmed submission, and repeated cleanup. These fakes establish state-machine
behavior but do not prove permission prompts, `MediaRecorder` container output,
memory behavior, or lifecycle delivery in a particular browser/device. The
manual checklist remains required.
