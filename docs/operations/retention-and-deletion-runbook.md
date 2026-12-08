# Retention and deletion runbook

Build context: 2026-07-26

Use this only for tenant-authorized data classes. Never broaden scope by guessing an organization, subject, path, or request. All commands operate against application IDs, never browser filenames or raw vault paths.

## Before execution

1. Confirm active repository, build, mode, database, key and audit health.
2. Confirm request state, identity/authority review, tenant, affected classes, purpose, and reviewer.
3. Review active legal/accountability holds and their documented owner/expiry.
4. Confirm external backup/export limitations are disclosed.
5. Ensure no concurrent import/upload/export/key operation affects the same records.
6. Record safe operation/request UUIDs only.

## Retention enforcement

```bash
.venv/bin/python scripts/care4.py doctor
.venv/bin/python scripts/care4.py enforce-retention
```

The command selects using non-sensitive expiry metadata and applies class-specific idempotent deletion. Raw media defaults to seven days and normally cannot exceed 30 days. Structured annotations follow profile policy; exports use short retention. A hold defers, rather than hides, eligible deletion and remains reviewable.

The synthetic offline smoke exercises the approved-request, ciphertext deletion,
idempotent completion, exact journal recovery, and retention paths without a
listening socket:

```bash
.venv/bin/python scripts/privacy_smoke.py
```

It creates isolated synthetic disposable records and verifies their removal.
It leaves only the deliberately minimal deletion/audit accountability metadata
when run against the ordinary local database. The full verification command
runs it against an isolated migrated data root and then removes that temporary
root, so the documented demo workflow is unchanged.

File-backed records and exports use a bounded two-phase deletion journal. The
transaction first removes the live filename reference and records only the
tenant UUID, pseudonymous target UUID, controlled data-class code, and generated
internal basename. The unlink then runs against that exact journal entry. A
crash before unlink leaves `STAGED` work; a crash after unlink but before the
database acknowledgement is recovered as `ALREADY_ABSENT`. Recovery never
scans a directory or guesses a filename. `COMMITTED` journal tombstones expire
after seven days once request accounting is durable.

Review the result by data class:

- eligible count;
- completed count;
- held count and safe hold identifier;
- failed count/error class;
- next review/retry.

No sensitive content belongs in output.

## Individual deletion

The privacy-center request progresses:

`REQUESTED → IDENTITY_OR_AUTHORITY_REVIEW → APPROVED → EXECUTING → COMPLETED | PARTIAL_FAILED`

`REJECTED` requires an accountable human reason. During `EXECUTING`, the service:

- removes encrypted payload/ciphertext and binary media;
- removes generated exports;
- invalidates dependent drafts/readiness where policy requires;
- verifies row and file absence;
- preserves only permitted pseudonymous audit tombstones;
- writes a versioned deletion result.

It sets `COMPLETED` only when all requested non-held classes verify. A partial filesystem/database failure sets `PARTIAL_FAILED`.

## Partial failure and retry

1. Do not mark completed manually or delete metadata needed to resume.
2. Identify the failed class via safe error code; do not inspect decrypted content.
3. Correct the narrow permission/storage/concurrency condition.
4. Retry the same request/operation ID.
5. Completed steps are skipped; failed steps retry.
6. Verify file absence, database target state, file-deletion journal state,
   exports, dependent invalidation, and audit tombstone.
7. Retain `PARTIAL_FAILED` if any target remains.

Once file deletion is staged, the ordinary live row no longer exposes a filename,
but the durable journal remains visible to recovery. This is not success:
the request remains retryable until filesystem absence is verified. A file
missing before staging is recorded separately and is not counted as removed.

## Revocation

Revocation immediately blocks future consented use/new recording, rechecks in-flight operations, marks affected drafts for review, and starts eligible raw-media deletion. Completed accountable records are handled under current purpose/hold policy; they are not silently rewritten.

## Demo deletion

For the known synthetic dataset only:

```bash
.venv/bin/python scripts/care4.py delete-demo-data
```

Rerun to verify idempotency. Do not use this command as a substitute for a scoped real-person privacy request.

## Closeout evidence

Record request/operation UUID, organization UUID, reviewer, build/schema/policy versions, start/end UTC, classes completed/held/failed, verification method, external-backup/export warning, and next action. Never record names, care details, candidate responses, evidence, media, keys, or deleted plaintext.

Application completion does not establish erasure from OS snapshots, flash remnants, external backup software, screenshots, or copied exports.
