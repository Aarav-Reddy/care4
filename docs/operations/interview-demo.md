# Fuel interview demo runbook

Build context: 2026-09-03  
Scope: accelerated 5–8 minute, localhost-only demonstration using fictional data.

Care4 is a privacy-first, recipient-specific readiness prototype. Today’s demo uses governed representative scenarios, optional local speech, observable evidence, and human review. Exact voice modeling, validated assessment, and real deployment are roadmap items requiring the expert, legal, clinical, accessibility, and security work the accelerator would help fund.

This demo is a technical local prototype using synthetic data. It is not legal advice, a compliance determination, a clinically or psychometrically validated assessment, or a production employment system. Any real-person deployment requires qualified employment, Maryland, and health-privacy counsel plus independent job-validity, clinical, accessibility, and security review.

## Non-negotiable operating boundary

- Use only the marker-owned `.care4/interview-demo` runtime and fictional seed.
- Never reset unknown or possibly real data. A reset is allowed only after the
  preflight explicitly identifies the marker-owned isolated interview runtime.
- Do not show, paste, photograph, or read credentials while screen sharing.
- Do not bind beyond loopback, use a tunnel, enable telemetry, or add a runtime
  network dependency.
- Keep routine recording disabled. The primary demonstration uses manual
  annotations. Only the fictional C-201 practice session offers an optional microphone turn.
- Do not describe the simulation as a clone, its speech as the recipient’s
  voice, a system draft as a human finding, or a human-reviewed result as an AI
  grade.
- Do not say the demo proves validity, fairness, compliance, job performance,
  care outcomes, production concurrency, or two hours of interaction.

## Browser personas and tabs

Use separate ordinary browser profiles so both sessions remain authenticated.
Do not use incognito impersonation, a superuser candidate bypass, or a token in
a URL.

| Profile | Persona | Active organization | Tabs to preload before sharing |
|---|---|---|---|
| Presenter | Local Care4 administrator acting through the authorized North system-administrator/presenter membership | Demo Organization North | **Presenter Hub** at `http://127.0.0.1:8000/presenter/`; Recipient A-104; published scenario set; human assessment review; C-202 training/retest; neutral comparison; Privacy; signed package and labeled publisher preview; Audit; Vision versus working demo |
| Candidate | Fictional Demo Care Worker C-201 | Demo Organization North | **Sessions**, then the pre-seeded paused **Ordinary routine support** attempt; do not resume it before the pitch |

Port 8000 is the expected default. If the launcher reports an alternate port,
use that same printed loopback origin for both profiles. Open presenter tabs
from the Presenter Hub’s human-readable links; do not paste UUIDs or edit URLs.

The publisher preview uses the same redacted-summary service and is visibly
labeled as a reviewer preview. It does not impersonate a family member or widen
family access. Actual family access still requires the exact active family role,
recipient mapping, and result-sharing permissions; a third login is unnecessary
for this short tour.

## Night before

Complete this in order. Reset must occur before reading credentials or signing
either browser profile in.

1. Confirm this is the intended Care4 checkout and that no unknown or real data
   was placed in `.care4/interview-demo`. If its origin is uncertain, stop; do
   not reset, delete, re-key, or “repair” it.
2. Connect the Mac to power, disable sleep for the rehearsal, suppress
   notifications and call banners, close unrelated apps/tabs, and confirm there
   is enough local disk space.
3. For a first installation, keep both browser profiles closed and bootstrap
   while network access is available for the exact locked dependency install:

   ```bash
   CARE4_DATA_ROOT="$PWD/.care4/interview-demo" python3 scripts/care4.py bootstrap
   ```

   Do not open the credential file or authenticate yet.
4. In Terminal at the repository root, run the read-only isolated preflight:

   ```bash
   CARE4_DATA_ROOT="$PWD/.care4/interview-demo" .venv/bin/python scripts/care4.py demo-ready
   ```

   Continue only if the output identifies **Marker-owned isolated interview
   runtime**. A missing or old aggregate report will make this strict preflight
   fail until step 6; that failure must not be bypassed. The ownership label is
   not by itself permission to reset unknown data.
5. If a clean rehearsal state is required, reset only that positively identified
   synthetic runtime:

   ```bash
   CARE4_DATA_ROOT="$PWD/.care4/interview-demo" .venv/bin/python scripts/care4.py reset-demo
   ```

   This rotates local demo credentials. Never use reset as an interview-day
   recovery and never run it against the legacy `.care4` root or unknown data.
6. Make the build manifest current, run the full verifier, refresh the manifest
   against that report, and run the verifier once more against the same isolated
   runtime:

   ```bash
   CARE4_DATA_ROOT="$PWD/.care4/interview-demo" .venv/bin/python scripts/update_build_manifest.py
   CARE4_DATA_ROOT="$PWD/.care4/interview-demo" .venv/bin/python scripts/care4.py verify
   CARE4_DATA_ROOT="$PWD/.care4/interview-demo" .venv/bin/python scripts/update_build_manifest.py
   CARE4_DATA_ROOT="$PWD/.care4/interview-demo" .venv/bin/python scripts/care4.py verify
   ```

   Review the fresh report at
   `.care4/interview-demo/reports/verification-latest.json`. A failure,
   timeout, stale report, or `UNAVAILABLE` item is not a pass. Browser-local
   voice support and real assistive-technology behavior remain manual even when
   automated checks pass.
7. Double-click **Start Care4 Demo.command**. Wait for health, static,
   Presenter Hub, sign-in, migrations, graph, text-route, audit, package, and
   release-evidence readiness. Confirm the browser opens, then stop the server
   with `Ctrl-C` and wait for the stopped message.
8. Disconnect from the network and launch again. Confirm the complete text route
   and all read-only presenter pages work offline. No request should depend on a
   CDN, hosted model, remote font, analytics endpoint, or remote speech service.
9. In Candidate, sign in with username `C101` and password `DemoPassword`.
   The default local interview launcher sets this public login for fictional candidate C-201.
   This login replaces any previously generated candidate credentials for this interview.
   For the read-only staff walkthrough, use `S101` and `StaffDemoPassword` in a separate session.
   This account has no organization membership. Its only content is a fixed fictional example.
   In Presenter, use the private administrator credentials under `.care4/interview-demo`.
   Close the credential view before screen sharing.
10. In Presenter, switch to **Demo Organization North** if needed and open the
    tabs in the table above from Presenter Hub links. Do not mutate the seeded
    human-review, training, comparison, sharing, or privacy examples.
11. In Candidate, open **Sessions** and choose the **Paused** attempt whose
    current-scenario column says **Ordinary routine support**. Confirm the saved
    paused state and leave that tab untouched for the pitch.
12. Rehearse once in text-only mode after a reset. If testing speech, clear
    **Use text only** deliberately. Select the local English model or a compatible
    device voice. Listen for the disclosure before dialogue, then stop playback
    and restore text-only mode. Speech success is optional.
13. For spoken practice, resume **Ordinary routine support** as C-201 on loopback.
    Enable the local voice and play the character’s opening line.
    Opt in for one microphone turn and select **Start**. Say “I understand.”
    Stop, review the words, select the suggested action, and submit it.
    Play the reply. On the next turn, say “Can you tell me more?”
    The character replies about the last step of the activity.
    The candidate can also select each action by keyboard. Then check audio volume,
    screen-sharing source, browser zoom, 1280×720 and 1440×900 layouts, a
    320–390 px narrow view, keyboard focus, reduced motion, and the
    [manual accessibility checklist](../accessibility/manual-test-checklist.md).
14. Restore normal sleep settings after rehearsal. Leave the charger, two
    browser profiles, and a text-only backup route ready.

## Interview day

Do not install, update, reset, delete, rotate credentials, run or modify
migrations, or depend on network access.

1. Connect power, suppress notifications, close credential and unrelated
   windows, set a comfortable audio level, and keep the network disconnected if
   the venue permits.
2. Run only the fast read-only check against the isolated runtime:

   ```bash
   CARE4_DATA_ROOT="$PWD/.care4/interview-demo" .venv/bin/python scripts/care4.py demo-ready
   ```

3. If it passes, double-click **Start Care4 Demo.command**. Confirm the launcher
   reports health before using the browser. If it fails, do not bootstrap or
   reset under time pressure; use the recovery guidance below.
4. Confirm both browser profiles reuse their normal authenticated sessions,
   remain in Demo Organization North, and show **DEMO • FICTIONAL DATA ONLY**.
5. Keep Presenter Hub open as the recovery anchor. Keep the Candidate ordinary-
   routine tab untouched until stage 4.
6. Begin screen sharing on the Presenter profile only. Switch to Candidate only
   for the live structured action, then return to Presenter.

## 5–8 minute script

### 0:00–0:45 — Frame the problem and product

Open **Presenter Hub**.

Say: “Care4 is private, recipient-specific practice before a first shift. This
working demo is deterministic, local, human-reviewed, and entirely fictional.
It does not rank, hire, diagnose, or predict a real person.”

Point to **DEMO • FICTIONAL DATA ONLY**, the readiness panel, the seven-stage
journey, and **Vision versus working demo**. Call this an accelerated 5–8 minute
demonstration, not a two-hour completed interview.

### 0:45–1:45 — Understand the recipient

From Presenter Hub, open **Demo Recipient A-104**.

Show the published profile version, routines and communication preferences,
recipient/family source labels, verification state, one unresolved conflict,
one rejected or excluded item, uncertainty, and version provenance. Explain
that conflicts remain visible and the system never silently chooses one report.
Mention that routine recording is disabled for this interview and the complete
manual annotation route exists.

### 1:45–2:30 — Build the challenge

Open the published eight-scenario set.

Show included and excluded facts, source and verification status, assumptions,
compiler/version digest, and the small state-transition preview. Follow one
verified profile fact to a plausible synthetic scenario, then to the fixed,
human-authored criteria in the recipient-specific assessment plan. Say that the
plan selects applicable reviewed criteria; it is not a newly generated or
validated psychometric instrument.

### 2:30–4:00 — Experience the simulation

Switch to the Candidate profile and select **Resume from saved place**. Point
out **Scenario N of M**, no countdown,
the simulated-person message, natural-language action cards, pause/leave and
accommodation controls, and the unscored optional rationale.

For audio, optionally open the speech details, clear **Use text only**, and
select **Play current synthetic turn**. The fixed audible disclosure must finish
before the exact visible text. If any local-voice check fails, immediately use
the complete text route; do not troubleshoot audio live.

For a spoken exchange, open **Speak a practice response** and allow one turn.
Select **Start microphone**, say “I understand,” and select **Stop and transcribe**.
Review the words, select the action, then select **Save response and continue**.
Play Rowan’s reply. Repeat with “Can you tell me more?” to hear what Rowan wants to finish.

For keyboard input, select **Acknowledge concern** once. Show the next message and visible
interaction history. Explain that the stable action code drives a fixed state
machine and structured evidence; free text, speed, voice, accent, writing style,
and accommodation use are not automatically evaluated.

### 4:00–5:15 — Review and improve

Return to Presenter and open the pre-seeded completed assessment.

Show a **system-drafted observation** linked to its exact turn, structured
action, transition, criterion, rule version, and limitation. Distinguish its
pending/accepted/amended/dismissed state from accountable human findings. Show
human finalization, the review-only critical flag and second-review semantics.
Then use **Workforce → Training plans** to open C-202’s completed training path:
show module objectives/content/checkpoints, worker versus reviewer completion,
linked practice retest, and neutral before/after evidence. Do not claim that
completion certifies competence or caused improvement.

### 5:15–6:30 — Compare responsibly

Open **Neutral evidence comparison**.

Show C-201, C-202, and C-203 in stable display-code order: one completed
baseline/training/retest journey, one reviewed accommodation-neutral path, and
one incomplete or stale/missing evidence path. Point out evidence versions,
freshness, missingness, uncertainty, training, retest, and current readiness.
Say: “Care4 does not compute a composite, rank, recommendation, match score, or
hiring decision. The authorized human records a separate rationale.”

### 6:30–7:30 — Respect data rights and finish

Open **Privacy**. Show purpose, subject, collection scope, authority status,
expiry, retention, export/deletion preview, revocation consequences, and audit
status. Do not execute deletion during the pitch.

Open the current signed package and its **Publisher preview** of the redacted
recipient/family result. Explain that it is available inside Care4 only to an
exact authorized recipient/family viewer; it was not emailed or sent externally.
The preview excludes accommodation details, raw rationale/media, the full
profile, drafts, secrets, other candidates, and internal hashes.

Briefly show one synthetic post-placement outcome as descriptive follow-up, not
causal or predictive evidence. Finish on **Vision versus working demo** and name
the expert, legal, clinical, accessibility, fairness, psychometric, and security
validation still required for real people.

## Recovery without deception

| Failure | Safe response |
|---|---|
| Browser does not open | Use the exact loopback Presenter Hub URL printed after health. Do not guess a host or use a tunnel. |
| Port 8000 is occupied | Use the alternate `127.0.0.1` port printed by the launcher in both profiles. |
| Speech unsupported, remote-only, ambiguous, delayed, or errors | Select **Use text only** and continue. Visible text is authoritative and evidence is unchanged. |
| Audio level or room conditions are poor | Stop speech; narrate the disclosure and visible-text equivalence without claiming playback succeeded. |
| Candidate page is the wrong attempt | Return to **Sessions** and select the **Paused** row whose current scenario is **Ordinary routine support**. Do not paste an ID. |
| Candidate action was submitted during rehearsal | Before interview day, perform the guarded synthetic reset before reading credentials, then sign both profiles in again. During the interview, continue the bounded branch or show the seeded history; never reset live. |
| Stale/repeated click is rejected | Read the plain recovery message, reload the current attempt, and continue once. Do not claim duplicate evidence was stored. |
| Presenter permission or organization is wrong | Use the visible organization switcher to select Demo Organization North. If the intended action remains absent, use its preloaded read-only page and do not weaken access. |
| Readiness panel or `demo-ready` fails | Do not reinstall, migrate, seed, reset, or suppress the failure during the interview. State the affected local check and use only already-loaded truthful read-only material. |
| Server stops | End the live click-through, keep the last loaded Presenter page visible, and explain the local prototype boundary. Do not switch to terminal while sharing. |
| Network is unavailable | Continue: runtime networking is prohibited and the text route is local. Network loss is expected not to affect the demo. |

## Shutdown

1. Stop any speech playback and return to text-only mode.
2. Stop screen sharing.
3. In the launcher window, press `Ctrl-C` once.
4. Wait for **PASS local Care4 demo server stopped** before closing the window.
5. Close both browser profiles. Do not copy the runtime database, vault,
   credentials, exports, reports, or screenshots into a distributable archive.

For ordinary local operation outside the interview, see the
[local operator runbook](local-runbook.md). For acceptance evidence, see the
[Fuel demo acceptance checklist](../release/fuel-demo-acceptance.md).
