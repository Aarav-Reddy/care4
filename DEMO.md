# Care4 interview demo

This is the shortest safe path for the synthetic, localhost-only Mac demo. Do
not enter real-person data.

> Care4 is a privacy-first, recipient-specific readiness prototype. Today’s demo uses governed representative scenarios, optional local speech, observable evidence, and human review. Exact voice modeling, validated assessment, and real deployment are roadmap items requiring the expert, legal, clinical, accessibility, and security work the accelerator would help fund.

> This demo is a technical local prototype using synthetic data. It is not legal advice, a compliance determination, a clinically or psychometrically validated assessment, or a production employment system. Any real-person deployment requires qualified employment, Maryland, and health-privacy counsel plus independent job-validity, clinical, accessibility, and security review.

## Start on macOS

From Finder, double-click **Start Care4 Demo.command**.

The launcher uses the repository-local `.care4/interview-demo` data root. It
performs a fast preflight, requires current aggregate PASS evidence, bootstraps
only when required, repairs only stable synthetic fixtures when those fixtures
are incomplete, starts on loopback, waits for health, static, Presenter Hub,
and sign-in checks, and then opens the Presenter Hub. It never resets the demo
automatically or prints credentials.

The first setup may need network access only to install the exact approved lock.
Later launches and the interview-day path are offline. If port 8000 is occupied,
use the alternate loopback URL printed by the launcher.

Release owners create and verify the non-sensitive source/readiness checkpoint
using the [demo freeze checkpoint procedure](docs/release/demo-freeze-checkpoint.md).
Its default check mode is read-only and does not replace the full verifier or
the manual Mac browser and accessibility rehearsal.

## Hear the local English voice

Open **Start Care4 Interview Demo NOW.command** for the focused interview.
Sign in with username `C101` and password `DemoPassword` for the fictional C-201 candidate.
Open **Sessions**, select **Ordinary routine support**, and resume the attempt.
Expand **Optional non-identifying local synthetic speech**. Select **Local English voice model** and clear **Use text only**.
Select **Play current synthetic turn**. The model reads the disclosure before the dialogue.
See [local voice setup and checks](docs/operations/local-voice.md).

## Review the fictional staff walkthrough

Sign in with `S101` and `StaffDemoPassword`. The sign-in page shows both demo logins.
The walkthrough uses a fixed example and gives the viewer read-only access.

## Before screen sharing

Follow the full [interview runbook](docs/operations/interview-demo.md). Prepare
two ordinary browser profiles:

- **Presenter/Reviewer:** authenticated normally, active organization **Demo
  Organization North**, open at the Presenter Hub.
- **Candidate:** authenticated normally as the fictional C-201 care worker,
  open at the pre-seeded **Ordinary routine support** attempt with text-only mode
  selected.

View the protected local credential file privately only after any planned
synthetic reset. Never show or paste it while sharing the screen.

## Fallbacks

- Browser did not open: use the `Presenter Hub:` loopback URL printed in the
  launcher window.
- Launcher stopped before readiness: inspect the bounded, mode-0600 sanitized
  diagnostic at `.care4/interview-demo/reports/demo-launch-latest.log`. It
  contains fixed failure classifications, never raw server output or secrets.
- Speech is unavailable, remote-only, ambiguous, or errors: leave **Use text
  only** selected and continue the identical structured interaction.
- Candidate tab is wrong: open **Sessions**, choose **Continue my attempt**, and
  use the attempt whose first simulated message says the person wants to finish
  the familiar activity before changing routines.
- A readiness check fails: stop. Do not delete, reset, reinstall, or weaken a
  safeguard during the interview. Use the already-open Presenter Hub fallback
  pages and follow the recovery table in the runbook.

Stop the server with `Ctrl-C` in the launcher window. Wait for the stopped
message before closing it.

## Reset only a known synthetic interview runtime

Reset is a night-before operation, never an interview-day recovery. Do not run
it against unknown or possibly real data. First run the isolated preflight and
confirm that it labels the root **Marker-owned isolated interview runtime**:

```bash
CARE4_DATA_ROOT="$PWD/.care4/interview-demo" .venv/bin/python scripts/care4.py demo-ready
```

Only for that positively identified synthetic runtime, and before viewing
credentials or authenticating browser profiles:

```bash
CARE4_DATA_ROOT="$PWD/.care4/interview-demo" .venv/bin/python scripts/care4.py reset-demo
```

Then double-click **Start Care4 Demo.command**, privately read the newly rotated
local credentials, and prepare the two browser profiles again.

## Separate customer sandbox

To demonstrate a customer login, sample intake survey, optional synthetic audio
upload, and a truthful no-charge plan preview without touching the interview
runtime, double-click **Start Care4 Customer Demo.command**. It uses
`.care4/customer-demo`, prefers `http://127.0.0.1:8010/customer-demo/`, and has
separate session and CSRF cookies. Read the full
[customer-demo guide](docs/operations/customer-demo.md) before using it. Keep
all entered text and audio fictional and non-personal.
