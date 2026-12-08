# Accessibility target

Build context: 2026-07-27

Care4 targets usable, robust operation consistent with WCAG 2.2 Level AA principles for the local pilot. This is an engineering target, not a claim of certified conformance. Automated checks cannot establish accessibility; manual testing by disabled users and specialists remains a blocked deployment gate.

## Implemented design patterns

- Server-rendered semantic HTML with a declared page language and unique descriptive titles.
- Consistent skip link, landmark structure, heading hierarchy, navigation, help, and mode/limitation banner.
- Native links, buttons, inputs, fieldsets, legends, labels, descriptions, and errors instead of custom controls where practical.
- Keyboard-only operation with visible focus, logical DOM/tab order, and no drag-only interaction.
- Programmatic error summary linking to fields, inline error association, preservation of valid input, and plain explanations of what was saved.
- Text-authoritative candidate simulation: candidates can complete every turn by keyboard. The fictional C-201 rehearsal also offers optional short microphone turns with editable words and explicit confirmation. Optional browser-local synthetic speech reads only visible dialogue and never changes evidence or available actions.
- Pause, resume, abandon, accommodation request, correction, and appeal routes.
- Status changes and simulation turns announced through appropriately scoped live regions; prior dialogue remains reviewable.
- Meaning is never conveyed by color alone. Text labels/icons are paired with visible status language.
- Large usable targets, legible system fonts, flexible reflow, zoom support, and reduced-motion CSS.
- No external fonts/assets, flashing content, forced animation, autoplay, or automatic recording.
- Optional synthetic speech starts only by explicit user action, audibly discloses its simulated nature before content, has Play/Pause/Resume/Stop/Replay, mute/text-only and bounded-rate controls, reports unsupported/no-local-voice states, and always leaves visible authoritative text as the complete fallback. The exact plain rendered text shown is the exact text scheduled for speech; there is no audio-only variant content.
- Speech, mute, rate and text-only choices are presentation accommodations only. They are not persisted as candidate traits, shown as negative reviewer evidence, or allowed to change completion, findings, readiness or assignment discussion.
- Sensitive workflows use clear, non-manipulative language and separate affirmative actions.
- Multilingual and right-to-left content is preserved; identifiers may be carefully normalized without altering displayed names/content.

## Assessment fairness boundary

Care4 does not score accent, fluency style, vocal affect, facial expression, eye contact, appearance, personality, emotion, or disability-linked speech. Candidate free text is not automatically evaluated. A human evaluates only versioned observable criteria and must consider accommodation delivery and missing information.

Accommodation details are encrypted and separated from ordinary scoring views. Reviewers receive only necessary delivery adjustments, not diagnosis or unrelated disability information. An equivalent non-audio/non-video route is the default, not a secondary penalty path.

## Known limitations

- Manual screen-reader, voice-control, magnification, switch, mobile/reflow, cognitive, and keyboard testing is outstanding.
- No independent accessibility audit or disabled-user usability study has occurred.
- Browser/assistive-technology combinations may expose defects not caught by templates/tests.
- Dependency-injected Node built-in tests execute the speech/capture state
  machines and cover controls, cancellation, voice-list failure, disclosure
  ordering, visible/spoken equality, capture races, byte/time bounds, and
  lifecycle cleanup. They do not run a browser or assistive technology.
- Browser speech synthesis and installed local-voice availability cannot be
  tested by the server; pronunciation, language coverage, permission prompts,
  actual queueing/stopping, `MediaRecorder`, lifecycle delivery, and
  assistive-technology interaction require manual checks. Voice matching is
  BCP-47-case-insensitive and deterministic only within one live inventory;
  identical normalized keys fail closed as ambiguous, and no cross-device
  voice reproducibility is claimed.
- Authentication, error recovery, long forms, dynamic announcements, and recording controls need scenario-based manual evaluation.
- The pilot has no contractual supported-AT matrix.

These limitations must remain visible. Do not infer that passing HTML or automated tests proves WCAG conformance, legal compliance, equal validity, or equivalent experience.

## Change gate

Any new interaction must define its keyboard behavior, focus behavior, accessible name/description, status/error announcement, reflow behavior, reduced-motion behavior, timeout policy, and equivalent route. Candidate speech/video input, timed response, proxy scoring, autoplay, or loss of the complete text route is out of policy.
