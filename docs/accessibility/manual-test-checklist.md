# Manual accessibility test checklist

Build context: 2026-09-03

Record tester, date, build identifier, browser/OS/assistive technology, operational mode, viewport/zoom, result, evidence, and issue owner for every run. Use synthetic data. Results are evidence for one configuration, not a general conformance claim.

Statuses: `PASS`, `FAIL`, `SKIPPED`, `UNAVAILABLE`.

## Global pages

- [ ] The HTML `lang` is correct; right-to-left sample content preserves reading direction and display text.
- [ ] Every page has a unique, task-specific title.
- [ ] The first focusable element is a visible skip link that moves focus to main content.
- [ ] Header, navigation, main, complementary content, and footer landmarks are appropriate and not duplicated without labels.
- [ ] One logical level-one heading exists and heading levels do not skip for visual styling.
- [ ] Keyboard focus is always visible and not obscured by sticky content.
- [ ] Tab order follows reading/action order; reverse tab works.
- [ ] Every action works without mouse, drag, hover, camera, microphone, or speech.
- [ ] Links describe destinations; buttons describe actions; identical labels behave consistently.
- [ ] Current location, active mode, status, warning, conflict, error, and stale state are conveyed with text, not color alone.
- [ ] At 200% zoom and 400% text/reflow, no essential content or action is clipped, overlapped, or requires two-dimensional scrolling except genuinely tabular content.
- [ ] At narrow viewport, tables have a usable alternative/labels and actions remain reachable.
- [ ] System high contrast/forced colors retains focus and status meaning.
- [ ] Reduced-motion preference stops nonessential animation/transition.
- [ ] Text spacing overrides do not clip or obscure controls/content.
- [ ] Target size and spacing are usable for pointer/touch input.
- [ ] No content flashes or autoplays.
- [ ] Help and limitations are available consistently.
- [ ] Presenter Hub and each seven-stage destination remain readable at
  1440×900 and 1280×720, then reflow at a 320–390 CSS px viewport without
  hiding the primary action.
- [ ] Branded 400, 403, 404, and 500 pages announce the error category without
  a traceback or sensitive detail and provide a keyboard-reachable safe route.

## Authentication and session

- [ ] Sign-in fields have visible labels, correct autocomplete tokens, instructions, and accessible error association.
- [ ] Failed login does not clear unrelated valid input or reveal whether a cross-tenant/account object exists.
- [ ] Password managers and paste work.
- [ ] Session-expiry message explains what was saved, returns focus appropriately, and provides a safe sign-in route.
- [ ] Redirect after sign-in cannot be manipulated off-site.

## Forms and intake wizard

- [ ] Every control has a visible label and needed instruction before the control.
- [ ] Related choices use fieldset/legend or an equally robust grouping.
- [ ] Required/optional status is programmatic and textual.
- [ ] Error summary receives focus, identifies count/context, and links to each invalid field.
- [ ] Inline errors are associated with controls; errors do not rely on placeholder/color.
- [ ] Existing valid input survives validation failure.
- [ ] Multi-step intake states current step and lets users review without a punitive time limit.
- [ ] Date, state, source taxonomy, conflict, and review fields have plain examples and do not rely on ambiguous formats.
- [ ] Long multilingual, accented, and right-to-left content can be entered and reviewed without destructive normalization.

## Dynamic simulation

- [ ] Disclosure, observed/excluded constructs, human review, active mode, accommodation and appeal routes are announced before acceptance/start.
- [ ] Notice acceptance is separate and not preselected or manipulated.
- [ ] Structured actions have programmatic names and selected state.
- [ ] Multi-select action groups explain constraints and errors.
- [ ] New simulated dialogue/state has a concise live announcement without rereading the whole page.
- [ ] Prior dialogue remains in logical reading order.
- [ ] Focus moves predictably after submitting a turn and never disappears.
- [ ] Pause, resume, escalate, accommodation, and exit are independently reachable.
- [ ] Exit never fabricates completion; resume describes saved state.
- [ ] There is no countdown, forced response speed, hidden timeout, camera, microphone, or speech dependency.
- [ ] Local synthetic speech starts only from its labelled button and never autoplays.
- [ ] Play, Pause, Resume, Stop, Replay, mute, text-only and bounded-rate controls are keyboard operable, have clear programmatic names/state, and do not disrupt focus or live-region output.
- [ ] The visible disclosure remains available and its audible equivalent completes before the first spoken simulated turn.
- [ ] Unsupported speech synthesis and absence of a browser-reported local voice produce a clear `UNAVAILABLE` message without blocking any action.
- [ ] Empty and delayed voice lists, `voiceschanged`, local-only, remote-only,
  mixed local/remote, BCP 47 casing variants, language mismatch, and a voice
  disappearing during playback all fail or recover exactly as documented; a
  voice without `localService === true` is never used.
- [ ] ASCII BCP 47 casing variants such as `en-us` and `EN-us` match, while
  Unicode case-fold lookalikes do not; an ambiguous first delayed inventory
  announces `AMBIGUOUS_LOCAL_VOICE` and restores text-only mode.
- [ ] Reversing the browser voice inventory does not alter deterministic
  selection. Repeated references to the same voice object are deduplicated,
  while distinct local objects with the same normalized language/name key
  announce `AMBIGUOUS_LOCAL_VOICE` and switch to text-only. Verify ambiguity
  appearing during playback cancels output and that one unique replacement
  object with the same key remains usable. Do not infer cross-device
  reproducibility.
- [ ] Spoken content exactly matches the plain rendered synthetic dialogue
  already visible to the candidate; no canonical-only difference, rationale,
  profile text outside the turn, hidden context, candidate input, raw
  recording, markup, or SSML is spoken.
- [ ] A published ordinary-routine presentation variant renders its reviewed
  vocabulary/form of address/acknowledgement and structured brief or
  trailing-off pattern visibly before playback; canonical source provenance is
  distinguishable in authorized review and is not spoken in addition.
- [ ] A non-applicable, retired, ambiguous, stale, or safety-constraint-failing
  variant visibly falls back to canonical dialogue without blocking text
  completion or changing available actions.
- [ ] Configured latency, chunk order, bounded clause/sentence pauses, the
  repetition already authored into an approved visible variant, and the
  selected accommodation rate render predictably without an excessive wait;
  canonical-only and fallback dialogue gain no appended phrase.
- [ ] Navigation, simulation pause/abandonment, visibility loss, a new turn, text-only/mute changes, repeated activation, browser error, revocation broadcast, and Stop cancel queued speech and timers predictably.
- [ ] Sign-out is submitted through the labelled CSRF-protected `POST` control;
  its form-submit lifecycle cancellation stops queued speech before navigation,
  and no state-changing GET logout route is exposed.
- [ ] Browser developer/network inspection shows no speech request; no audio file, object URL, download, storage entry, microphone prompt, or reusable output is created.
- [ ] Use or non-use of speech does not alter state, evidence, timing, assessment, or accommodation status.
- [ ] Optional rationale is clearly optional and discloses that writing style/free text is not automatically scored.
- [ ] HTML/script-looking rationale renders as text.
- [ ] Concurrent/stale/replayed submissions produce understandable conflict recovery.

## Assessment, appeal, and privacy

- [ ] Findings expose criterion, turn reference, evidence, explanation, uncertainty, reviewer, and version without relying on a visual matrix alone.
- [ ] Critical flags state “human review required” and do not announce rejection.
- [ ] Accommodation delivery status is available; unnecessary medical detail is not.
- [ ] Second review, disagreement, amendment, correction, and appeal status are navigable and screen-reader understandable.
- [ ] Neutral assignment ordering is clear and table headers/relationships are announced.
- [ ] Consent purposes/scopes/retention are understandable; decline/revoke actions are as prominent and usable as grant actions.
- [ ] Revocation explains future block, deletion initiation, holds, failures, and completed vs pending work.
- [ ] Export plaintext/encrypted choices and out-of-control warning are accessible.
- [ ] Deletion class selection, holds, partial failure, retry, and result are accessible.
- [ ] Three-candidate neutral comparison has correctly scoped row/column
  headers and a named keyboard-focusable scroll region or equivalent cards;
  no ordering/status is conveyed only by color.
- [ ] The signed-package publisher preview is visibly distinguished from actual
  family access, and the redacted result’s status, limitations, exclusions, and
  versions remain understandable to screen-reader and zoom users.

## Recording page (only when deliberately enabled)

- [ ] The unsupported-browser manual annotation path is complete and not treated as inferior evidence.
- [ ] Disclosure, consent/authority/context/third-party attestations precede Start.
- [ ] Start never activates automatically and has a clear accessible name.
- [ ] Rapid double Start creates only one permission request/recording and
  disables Start before the permission prompt.
- [ ] Active recording indicator is visual and programmatically announced.
- [ ] Stop and Cancel/Discard are continuously keyboard available.
- [ ] The 120-second maximum is disclosed without creating a performance test.
- [ ] Automatic stop is announced and does not upload.
- [ ] Navigating away stops/discards before confirmation.
- [ ] Discard, hidden/pagehide/navigation, or a later Start while permission is
  pending makes a late permission result stop every returned track without
  creating a recorder or attached file.
- [ ] Exactly 15 MiB remains reviewable; one byte over announces a safe size
  error, discards chunks, clears the file control and timer, stops all tracks,
  and prevents submission.
- [ ] Permission denial, recorder error, inactive stream, ended track, empty
  capture, construction failure, and repeated Stop/Discard each leave no stale
  file, track, timer, or misleading recording status.
- [ ] If `MediaRecorder` never emits its final `stop` event, the separate
  five-second finalization watchdog announces failure, discards chunks and the
  file input, stops every track, clears both timer handles, and prevents
  submission. Late recorder/stream/track events do not return the capture to a
  reviewable state.
- [ ] Camera access stays blocked on candidate pages. Only the active fictional C-201 ordinary routine offers microphone access. Check consent, cancellation, review, and the keyboard route.

## Assistive-technology matrix

At minimum, test current locally available combinations representing:

- [ ] keyboard only;
- [ ] one desktop screen reader/browser combination;
- [ ] one mobile screen reader/browser combination;
- [ ] browser zoom and OS magnification;
- [ ] voice control;
- [ ] forced-colors/high-contrast mode;
- [ ] reduced motion;
- [ ] narrow viewport and landscape/portrait.

Record `UNAVAILABLE` rather than inventing a pass when a tool or tester is unavailable.

## Completion

All blocking issues in authentication, notice/consent, simulation, accommodation, assessment/appeal, export/deletion, and recording (if enabled) must be resolved and retested. Independent specialist and disabled-user review remains required before real deployment even when this checklist passes.
