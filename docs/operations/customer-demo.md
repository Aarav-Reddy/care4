# Local customer demo

This is a separate, localhost-only synthetic sandbox. It does not replace or reset the presenter and caregiver demo on port 8000.

## Start

1. Keep `Start Care4 Demo.command` running if the presenter/caregiver demo is needed.
2. Double-click `Start Care4 Customer Demo.command`.
3. Wait for the focused readiness checks and browser opening. The preferred URL is `http://127.0.0.1:8010/customer-demo/`; if that port is occupied, the launcher displays and opens the selected loopback URL.
4. Privately read `.care4/customer-demo/customer-demo-credentials.txt`, then sign in. Never show that file while screen sharing.

The launcher uses only `.venv`, stores state under `.care4/customer-demo`, binds only to `127.0.0.1`, and stays attached until stopped with Control-C. It never resets or stops `.care4/interview-demo` or the port-8000 server.

## Walkthrough

- **Sample intake survey:** review the eight fictional source-labelled examples, then optionally add another synthetic response. Saved profile content uses the existing encrypted profile service and remains unverified pending independent review.
- **Demo audio recording/upload:** use only synthetic, non-personal audio. Capture is manual and microphone-only; the server requires a declared duration of at most 120 seconds and a file no larger than 15 MiB, encrypts it locally, and assigns a one-day expiry. The local retention check runs automatically when the customer hub or audio page opens. This prototype does not independently measure uploaded media duration. No transcription, scoring, identity analysis, emotion inference, or voice cloning occurs. Use **Delete sample now** to remove it immediately.
- **Demo payment preview:** review the illustrative `$0.00` pilot and confirm the session-only selection. There are no card fields, provider calls, charges, subscriptions, invoices, or receipts.

The customer demo and port-8000 demo use different session and CSRF cookie names, so they can remain signed in concurrently. For the clearest presentation, use a separate browser profile or private window for the customer persona.

## Stop

Return to the customer-demo Terminal window and press Control-C once. The presenter/caregiver server on port 8000 remains untouched.
