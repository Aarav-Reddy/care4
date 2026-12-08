# ADR 0004 — No exact voice cloning or biometric voiceprint

Date: 2026-07-26  
Status: Accepted for the care and assessment application. ADR 0008 amends this decision for a private speaker session.

On December 1, 2026, the operator authorized optional analysis and synthesis for adults using their own voice.
The lab has separate enrollment, permissions, and memory. The original decision below documents the care application.
See [the private voice lab decision](0008-local-self-voice.md).

## Context

Exact voice replication creates impersonation, fraud, biometric, consent/authority, revocation, secondary-use, disclosure, and dignity risks. Unique timbre is unnecessary to evaluate substantive caregiving decisions.

## Decision

Do not implement exact voice cloning, biometric voiceprints, voice identity, raw-recording playback to candidates, retained candidate audio, candidate video capture, or automatic speech/emotion/accent analysis. Visible text remains the authoritative simulation interface.

The separately governed optional browser-local presentation in [ADR 0006](0006-browser-local-non-identifying-synthetic-speech.md) may speak only already-visible synthetic dialogue through a browser-reported local voice. It does not recreate unique timbre, receive care-recipient recordings or candidate audio, use a remote service, persist output, or affect assessment. Browser/device voice support remains untestable server-side and text remains complete.

## Alternatives considered

- Exact clone for realism: rejected because realism does not establish validity and substantially increases abuse/legal risk.
- Commercial hosted TTS/STT: rejected because no service/SDK/network/data transfer is approved.
- Automatic voice-characteristic extraction: rejected because of biometric/proxy/diagnostic risk.

## Consequences

The pilot provides less auditory realism but a more accessible, controllable,
privacy-preserving evaluation. Separately consented, manually entered and
source-labelled characteristics may inform bounded pace, pauses, latency,
vocabulary, repetition, and conversational presentation; they do not reproduce
unique timbre or become assessment evidence. Recording may be used only as
short-lived customer-controlled annotation support behind all gates, never as
identity evidence or an automatic input to speech presentation.

## Privacy and safety

Routine recording is off by default, stops on objection/apparent unwillingness, excludes intimate/provocative/continuous/third-party contexts without basis, is encrypted/bounded, and is not exported ordinarily or shared with candidates.

## Migration and rollback

No voice biometric/template, bundled voice, speech model, or audio artifact exists. Any expansion beyond the bounded browser-local presentation requires license/provenance, threat/privacy/recording/legal/accessibility/clinical assessment, explicit policy/schema/versioning, consent/deletion analysis, and operator approval. Prohibited exact cloning cannot be enabled as a configuration rollback.

## Verification

Capability and forbidden-code checks, UI/doctor disclosure, permissions policy, no candidate media fields, recording gates, encrypted at-rest media, retention, raw-export exclusion, local-speech boundary tests, and explicit unavailable future-adapter behavior are required.
