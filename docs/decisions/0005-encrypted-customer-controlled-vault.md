# ADR 0005 — Encrypted customer-controlled vault

Date: 2026-07-26  
Status: Accepted for local pilot

## Context

Care4 stores sensitive profile, health/care, routine, recording, assessment, accommodation, incident, family, and candidate-response content. A Django field without reliable tenant/object context cannot safely bind encryption.

## Decision

Use a vault/envelope service with:

- local 32-byte master key from protected configuration;
- random per-organization 32-byte data keys wrapped with AES-256-GCM;
- versioned keys and algorithms;
- fresh random nonce per payload;
- canonical AAD binding organization/object/type/schema/key version;
- encrypted JSON/text/binary, size bounds, tamper detection and optimistic updates;
- generated internal vault names, in-root atomic writes and safe cleanup;
- old-key reads/current-key writes, rotation and resumable re-encryption;
- organization Ed25519 private signing key encrypted under the tenant key.

Store only necessary non-sensitive indexing/version metadata openly.

## Alternatives considered

- SQLite/file permissions only: insufficient against database/vault copying.
- Single application data key: weak tenant separation and rotation.
- Transparent ORM field: cannot reliably bind all required AAD context and binary lifecycle.
- Cloud KMS/object store: outside no-service/local-custody boundary.

## Consequences

At-rest compromise without the master key has reduced impact. Key custody and recovery become critical; lost key can make data unrecoverable. Local live compromise and authorized exfiltration remain possible. Searching/sorting decrypted fields in SQL is unavailable by design.

## Privacy and security

Secrets never enter database, logs, reports, fixtures, or source. Files are encrypted before final persistence. Ciphertext swapping across context fails authentication. Audit contains no payload text.

## Migration and rollback

Tenant rotation retains old keys; new writes use the new key; bounded re-encryption is separate and resumable. Master rotation rewraps tenant keys without decrypting all records. A restrictive fixed pending-secrets recovery file blocks normal startup, makes mixed database state resumable with the same exact inputs, and is atomically promoted only after all wraps authenticate under the new key. Rollback retains the prior key under a documented short hold. Never silently regenerate for an existing vault.

## Verification

Test encryption/decryption, nonce uniqueness, envelope/AAD tampering, cross-tenant/object/type/schema/key swaps, wrong/missing/retired keys, interrupted idempotent re-encryption, rewrap rollback, signing/tampering, passphrase export, symlink/path/atomic failure, and distinctive plaintext absence in database/vault.
