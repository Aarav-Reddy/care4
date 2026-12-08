# Local operator runbook

Build context: 2026-09-03  
Scope: localhost synthetic pilot only.

The fictional interview includes a stock voice. A separate local training mode supports speaker-authorized sample review.
See [Local practice voice](consented-sample-voice.md).

## Safety rules

- Run from the confirmed Care4 repository root.
- Use synthetic data only.
- Do not source `.care4/secrets.env` in a shell; the operator CLI parses it without execution.
- Do not expose the service with `0.0.0.0`, port forwarding, a tunnel, or an untrusted network.
- Do not copy secrets, credentials, exports, databases, or vault files into Git, logs, tickets, or chat.
- Runtime internet is not required. Package installation is limited to the approved bootstrap resolution.
- The supported interpreters are Python 3.11, Python 3.12, Python 3.13, and
  Python 3.14. Python 3.10 and Python 3.15 are unsupported. The canonical
  machine-readable range is `policies/runtime-support.v1.json`.

This is a repository-run application, not a wheel or PyPI distribution.
Bootstrap through `scripts/care4.py`; `pyproject.toml` intentionally contains
only verification-tool configuration.

## Bootstrap

For the interview build, use **Start Care4 Demo.command**. It creates and marks
the dedicated `.care4/interview-demo` runtime before any write, reuses `.venv`,
bootstraps only when required, checks readiness, starts on loopback, and opens
the Presenter Hub only after health passes. It never resets automatically.

The commands below describe the legacy development runtime. Do not use them as
a substitute for the marker-owned interview path.

macOS/Linux:

```bash
python3 scripts/care4.py bootstrap
```

Windows:

```powershell
py scripts\care4.py bootstrap
```

Bootstrap creates or reuses `.venv/`, creates `.care4/` with restrictive
permissions where supported, installs the lock only when needed, generates
secrets only when absent, migrates, creates local credentials and synthetic
data, and runs doctor. It is idempotent and refuses to overwrite existing
secrets/credentials.

If bootstrap reports an incomplete environment, do not delete `.care4/` or regenerate keys blindly. Correct the reported condition and rerun. An existing vault with a missing/invalid master key is a recovery incident.

## Credentials

For the interview launcher, the protected file is
`.care4/interview-demo/bootstrap-credentials.txt`. View it privately only after
any planned synthetic reset, close it before screen sharing, and never paste its
contents into documentation or chat.

For the legacy development runtime, view locally on macOS/Linux:

```bash
cat .care4/bootstrap-credentials.txt
```

Windows:

```powershell
Get-Content .care4\bootstrap-credentials.txt
```

Do not paste the password into logs. After confirming access, follow the pilot credential-rotation policy and restrict/remove the one-time file as appropriate; bootstrap will not overwrite it.

For the fully synthetic click-through only, a current protected file also
contains separately generated demonstration-candidate sign-in fields. That
account can access the candidate-only text simulation but has no reviewer or
privacy-administrator authority. Bootstrap preserves and refuses to rewrite an
older administrator-only or partially populated credential file; follow the
reported synthetic-reset/recovery procedure rather than editing it manually.
Do not reuse either credential outside this local prototype.

## Diagnose

Fast, read-only demo readiness:

```bash
.venv/bin/python scripts/care4.py demo-ready
```

Without `CARE4_DATA_ROOT`, this selects the marker-owned interview runtime when
installed. If that runtime is absent, it labels and inspects the legacy
`.care4` root read-only. It never fabricates a Git result or turns an unavailable
browser/Node check into a pass.

```bash
.venv/bin/python scripts/care4.py doctor
```

Windows:

```powershell
.venv\Scripts\python.exe scripts\care4.py doctor
```

Doctor reports Python/dependencies/Django, mode, database/migrations, data-root permissions, master-key structure, vault, disabled adapters/prohibited voice and candidate media capabilities, local synthetic-speech implementation presence, audit/schema/retention health, and demo presence without revealing secret values. It cannot probe the current browser/device or installed local voices, so speech runtime support is expected to show `UNAVAILABLE`; the text fallback is reported separately as active. Resolve `FAIL`; evaluate `WARNING`; expected unsupported or disabled boundaries show `UNAVAILABLE`.

## Run and stop

Interview path:

```bash
.venv/bin/python scripts/care4.py demo
```

This command uses only a marker-owned isolated interview root, chooses a bounded
available loopback port, verifies `/health/`, the local stylesheet MIME type,
the Presenter Hub route, and the sign-in page, and supervises clean
`SIGINT`/`SIGTERM` shutdown. A current aggregate verification PASS is required.
Add `--open-browser` only when a deliberate macOS browser open is wanted; the
Finder launcher supplies it after readiness.

On failure, inspect the owner-only bounded classification log at
`.care4/interview-demo/reports/demo-launch-latest.log`. It does not retain raw
Django output, request paths, credentials, secrets, or record content.

Legacy development path:

```bash
.venv/bin/python scripts/care4.py run
```

Browse only to `http://127.0.0.1:8000/`. Stop with `Ctrl-C`. The command refuses non-loopback binding unless an explicit reviewed override is configured. Do not weaken that safeguard for convenience.

## Demo data and smoke

```bash
.venv/bin/python scripts/care4.py seed-demo
.venv/bin/python scripts/demo_smoke.py
.venv/bin/python scripts/privacy_smoke.py
```

The smoke commands use Django's test client/domain services and open no listening
socket. The privacy smoke creates and erases only isolated synthetic disposable
artifacts; the complete verifier runs it against a temporary migrated data root.
To restore the known synthetic workflow:

```bash
.venv/bin/python scripts/care4.py reset-demo
```

Reset applies only to identified synthetic demo records. It also rotates the
generated local administrator and demonstration-candidate passwords, writing the
replacements to protected `.care4/bootstrap-credentials.txt` without printing
them. Never use reset around real data.

For the interview runtime, first run the read-only preflight with
`CARE4_DATA_ROOT="$PWD/.care4/interview-demo"` and continue only if it identifies
a marker-owned isolated runtime. Run any night-before reset with that same
environment value, before viewing credentials or authenticating browsers. Never
reset on interview day or against unknown data.

## Verification

```bash
.venv/bin/python scripts/care4.py verify
```

Review the report under the exact selected data root. The legacy path is
`.care4/reports/verification-latest.json`; the interview path is
`.care4/interview-demo/reports/verification-latest.json`. It contains bounded
non-sensitive results, not a certification. The verifier discovers the complete
Django suite once, records its test-ID digest, assigns whole modules
deterministically across exactly four concurrent subprocesses, and revalidates
each assignment before database setup. Each worker has a separate private data,
temporary, and bytecode root. Coverage is published to the ordinary verifier
coverage file only after every shard passes; a worker timeout is recorded as
`TIMED_OUT`, never relabeled as a test failure or pass.

On macOS and other POSIX hosts, every worker receives a dedicated process group
and the coordinator terminates that group on success, failure, timeout, or
interruption. Windows uses the strongest standard-library process-group signals
available, but Python does not provide Job Object ownership: a descendant that
deliberately detaches after its leader exits is not claimed to be controllable.
Windows release use therefore still requires platform-specific process cleanup
validation. This limitation does not weaken the supported macOS demo path.

Focused operational checks:

```bash
.venv/bin/python scripts/care4.py verify-audit
.venv/bin/python scripts/care4.py doctor
.venv/bin/python scripts/determinism_check.py
```

Any cryptographic, signature, schema, audit-chain, tenant-isolation, migration, or forbidden-capability failure blocks continued sensitive operation.

## Retention and deletion

Preview status in the privacy UI/doctor, then:

```bash
.venv/bin/python scripts/care4.py enforce-retention
.venv/bin/python scripts/care4.py delete-demo-data
```

Inspect completed, held, and partial-failure results. A retry is safe/idempotent. Application deletion does not erase external backups or copied exports.

## Keys and packages

Discover the exact current arguments before any key action:

```bash
.venv/bin/python scripts/care4.py rotate-tenant-key --help
.venv/bin/python scripts/care4.py rewrap-tenant-keys --help
.venv/bin/python scripts/care4.py verify-package --help
.venv/bin/python scripts/care4.py export-assessment --help
```

Tenant rotation retains old versions and directs new writes to the new key. Master-key rewrap requires securely supplied exact old/new material and must be rehearsed with verified recovery evidence. Neither key may appear in command history, output, reports, or environment dumps.

Package verification must succeed before display/export. Plaintext export is sensitive; encrypted export passphrases are not stored and cannot be recovered by Care4.

## Failure handling

- Do not rerun a destructive operation with broader scope.
- Preserve evidence without copying decrypted content.
- Stop writes after key, cryptographic integrity, tenant-boundary, audit, or package-signature failure.
- Record safe IDs, time, build, error code, command and affected data class.
- Follow [incident response](incident-response.md) or [key recovery](key-loss-and-recovery.md).

## Update/rollback

There is no automated updater. Do not pull, upgrade, or regenerate the lock during runtime. Before a reviewed code/database update, capture verified encrypted recovery material under customer policy, record the build/migration state, apply migrations with the matching code, and rerun verification. Rollback must use a compatible application/database pair; never edit migration history or encrypted envelopes manually.
