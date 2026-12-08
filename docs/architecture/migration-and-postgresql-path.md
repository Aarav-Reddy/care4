# Migration and future PostgreSQL path

Build context: 2026-07-26

## Current database

The local pilot uses SQLite at `.care4/db.sqlite3`. Ordinary Django migrations under each application are the authoritative relational change history. Sensitive application content remains encrypted independently of the database engine.

For each change:

1. update the versioned external schema if the contract changes;
2. identify every producer and consumer;
3. create a focused Django migration;
4. keep new fields nullable or safely defaulted during a compatibility window where practical;
5. backfill deterministically in bounded batches;
6. validate before enforcing new constraints;
7. test a fresh database, current database, rerun, unsupported data, and rollback where practical;
8. document recovery and residual incompatibility.

Never regenerate or edit migration history to hide drift. Never decrypt sensitive records into migration logs. A failed data migration must preserve the last known-good envelope and leave retry state explicit.

## SQLite concurrency limitations

SQLite is appropriate for a single-machine pilot, not evidence of production scalability. Audit append, profile publication, consent revocation, key rotation, and optimistic simulation writes must use transactions and retry bounded lock contention. Production concurrency, backup, replication, isolation, recovery, and operational monitoring remain unvalidated.

## PostgreSQL migration path (future)

No PostgreSQL dependency or deployment is included. A future migration should:

- add an explicitly reviewed, pinned driver;
- provision customer-approved infrastructure without a cloud fallback;
- preserve UUIDs, timestamps, key/envelope fields, sequence uniqueness, and canonical serialized bytes;
- map SQLite types deliberately rather than relying on implicit coercion;
- migrate ciphertext as opaque bytes without bulk plaintext exposure;
- copy in tenant-bounded batches with counts and digests;
- pause writes or use a tested dual-read/cutover strategy;
- verify audit chains and package signatures before and after transfer;
- test cross-tenant denial, locks, transaction isolation, concurrent sequence allocation, and rollback;
- update backup, restore, retention, deletion, incident, and key-management runbooks;
- document the new processor, location, network, and access-control implications.

## Proposed cutover

1. Inventory schema and migration versions.
2. Back up the local pilot under an operator-controlled, encrypted process.
3. Create a target from an empty migration run.
4. Export only canonical relational/encrypted values through a repository tool.
5. Import with foreign keys deferred only within a controlled transaction.
6. Compare per-table counts, non-sensitive identifiers, ciphertext digests, key metadata, audit-chain verification, and package signatures.
7. Run the full verification suite on the target.
8. Cut over only after privacy, security, legal, and operational approvals.
9. Retain the source only under a documented rollback hold; securely remove it after the hold.

Rollback restores the prior application/database pair before new writes or uses a tested reverse migration. A partially migrated target must never become authoritative.

## Not implemented

PostgreSQL, remote database transport, replication, online migration, centralized hosting, production backup, high availability, and disaster recovery are future work. This document is a migration design, not proof that the path has been exercised.
