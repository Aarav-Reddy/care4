# Demo freeze checkpoint

The demo freeze checkpoint pins one reviewed, marker-owned synthetic interview
runtime to the exact demo-critical source and current read-only readiness state.
It is local release evidence, not a signature, backup, deployment artifact, or
compliance determination.

## Positive source allowlist

`CARE4_DEMO_FREEZE_SOURCE_V1` includes every supported UTF-8 text file under:

- `apps/`, `care4/`, `docs/`, `ontology/`, `policies/`, `schemas/`, `scripts/`,
  `static/`, `templates/`, and `tests/`;
- `.editorconfig`, `.gitignore`, `AGENTS.md`, `DEMO.md`, `NOTICE.md`, `README.md`,
  `Start Care4 Customer Demo.command`, `Start Care4 Demo.command`, `manage.py`,
  `pyproject.toml`, the two direct requirements inputs, and the exact
  requirements lock.

Only `.py`, `.md`, `.toml`, `.in`, `.txt`, `.json`, `.html`, `.css`, `.js`, and
`.command` files (plus the two named dotfiles) are accepted. Source symlinks,
special files, unsupported file types, oversized files, malformed UTF-8, and
NUL bytes fail closed. Reproducible cache directories are excluded. Runtime
state and secrets—including `.care4`, `.venv`, databases, exports, recordings,
credentials, and secret files—are outside this positive allowlist.

The aggregate digest is domain-separated and binds each normalized relative
path, byte length, and exact content. Separate domain-separated fingerprints
record migration files and JSON schemas. The synthetic seed record contains the
semantic seed version and the SHA-256 digest of `apps/core/demo.py`; it never
contains fixture or database content.

## Create the checkpoint

Creation is a deliberate post-verification operation. First run the complete
verifier and make the build manifest current against its PASS report, then run:

```bash
CARE4_DATA_ROOT="$PWD/.care4/interview-demo" .venv/bin/python scripts/care4.py demo-freeze-check --write
```

The command refuses the ambiguous legacy `.care4` root. It runs read-only
migration, schema/graph, build-manifest, and demo-readiness checks. It replaces
the generated checkpoint only when all four pass. The only write is an atomic,
mode-0600 JSON file (and its same-directory temporary file) at
`.care4/interview-demo/reports/demo-freeze-checkpoint.json`.

The report records a validated build identifier, UTC timestamp, bounded
Git-or-archive provenance, fingerprints, check status/exit/time, and only
SHA-256 digests and byte counts for captured output. It never stores command
output, configuration values, credentials, database rows, exports, or media.

A missing, malformed, failed, or stale aggregate verification report blocks the
checkpoint. `UNAVAILABLE` and `FAIL` are recorded honestly but can never be
frozen as ready evidence.

## Verify without writing

After the final aggregate verifier, and again before the interview, run the
default read-only mode:

```bash
CARE4_DATA_ROOT="$PWD/.care4/interview-demo" .venv/bin/python scripts/care4.py demo-freeze-check --check
```

Omitting `--check` has the same read-only behavior. Check mode does not create a
directory, checkpoint, cache, or report. It re-runs the four read-only checks
and verifies current source, migration, schema, seed, build, mode,
Git/archive, and aggregate-PASS evidence against the recorded checkpoint.
Missing or changed evidence fails with a bounded recovery message.

The checkpoint does not replace the full verifier or the manual Mac browser,
speech, responsive-layout, zoom, keyboard, and assistive-technology checklist.
