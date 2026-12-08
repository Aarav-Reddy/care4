# Cryptography and key management

Build context: 2026-07-26

This document describes engineering controls, not a formal cryptographic audit or guarantee against a compromised local administrator.

## Key hierarchy

The local master key is 32 random bytes encoded in `.care4/secrets.env`. Configuration parsing rejects duplicate keys, malformed encoding, wrong decoded length, missing values, and unsupported key versions. There is no hard-coded or automatic fallback.

Each organization has independently generated random 32-byte data-encryption keys. A master-key encryption key wraps tenant keys using authenticated encryption. Stored key metadata includes algorithm, envelope/key version, nonce, wrapped ciphertext, created time, active state, and rotation metadata. Unwrapped tenant keys exist only in process memory for the minimum operation.

Each organization also has an Ed25519 signing key pair. Its public verification key and version are non-secret metadata; its private key is encrypted under a tenant key.

## Payload envelopes

Sensitive JSON, text, and binary values use AES-256-GCM with:

- a fresh cryptographically random nonce for every encryption;
- bounded plaintext size;
- explicit algorithm and envelope versions;
- canonical associated data containing organization UUID, object UUID, record type, schema version, and tenant-key version;
- authenticated decryption that fails closed on any mismatch.

Canonical metadata serialization uses UTF-8, sorted keys, unambiguous types, and finite values. Ciphertext cannot be moved across organization, object, record type, schema, or key version without authentication failure. No sensitive value is queried or sorted in database SQL.

## Atomic binary storage

Binary content is encrypted before final vault persistence, written under an unpredictable exclusive temporary name within `.care4/tmp/`, flushed, permission-restricted where supported, and atomically moved under a generated internal vault name. Browser filenames and paths are not trusted. Cleanup occurs after validation, encryption, database, filesystem, cancellation, and error paths as applicable. Vault roots or targets that are symlinks fail closed.

## Rotation

Tenant-key rotation creates a new active key while retaining prior keys for old envelopes. New writes use the active version; reads select the recorded version. Rotation records minimal audit metadata and does not claim to re-encrypt historical values immediately.

Bounded re-encryption is a separate resumable, idempotent operation. It reads an old envelope, authenticates it, encrypts with the current key and fresh nonce, then commits using an optimistic version check. File-backed records use a tenant-scoped two-phase journal: a fresh encrypted vault destination is staged before the metadata compare-and-swap, and the old destination is deleted only after the new metadata commits. Expired staged work and committed cleanup are resumed from the journal without scanning unrelated vault files. An interruption leaves either the prior valid envelope or the new valid envelope; corrupted or missing keys stop the batch.

Master-key rotation rewraps tenant keys without decrypting all application records. The operator supplies exact old and new key material securely for the invocation. Neither is echoed or logged. Before database mutation, the CLI writes the proposed new secrets to the restrictive fixed recovery file `.care4/secrets.env.rewrap-pending`. Normal application startup is blocked while that file exists. Rewrap is idempotent: each tenant-key row is authenticated with the old key or recognized as already committed under the exact new key, so an interrupted mixed state can be resumed. Only after every row is authenticated under the new key is the recovery file atomically promoted to `secrets.env`. A failed database step or promotion preserves the recovery file and requires the same exact inputs on retry. It never silently generates a key for an existing vault.

## Package signing

Assessment packages have a versioned canonical payload, content digest, Ed25519 signing algorithm, and signing-key version. Signing covers the canonical minimum accountable record, not HTML rendering. Verification rejects modified bytes, wrong keys, unsupported versions, noncanonical content, and signature failure before display or export.

Signatures provide integrity/authenticity relative to control of the organization private key. They do not prove that a review was correct, establish identity outside Care4, provide an external timestamp, or protect against a stolen signing key.

## Passphrase export

The encrypted export option derives an AES-GCM key from a user-supplied passphrase using scrypt with versioned parameters and a random salt, then uses a fresh nonce. The passphrase is never persisted, returned in reports, or logged. A wrong passphrase or modified envelope fails authentication. Plaintext signed JSON remains available only through a separate warned action.

## Failure and recovery

- Invalid or missing master key: startup/operation fails closed; never regenerate automatically.
- Lost master key without an operator-controlled valid backup: encrypted tenant keys and records are unrecoverable.
- Corrupt wrapped key or envelope: stop, preserve bytes, record only safe identifiers/error class, and follow incident recovery.
- Signing-key compromise: stop issuance, rotate/version keys, preserve old public keys for verification, and review affected packages.
- Suspected nonce or cryptographic implementation failure: stop sensitive writes and seek specialist review.
- File deletion coordinates with the file-rotation journal first. A rotation is
  reconciled before a vault record can enter the separate physical-deletion
  journal, and final unlink refuses any filename still referenced by a live
  vault record or rotation row.

See [key loss and recovery](../operations/key-loss-and-recovery.md).

## Residual risks

Keys and ciphertext share the same local machine. A sufficiently privileged live compromise can obtain plaintext during legitimate use. Python does not guarantee memory zeroization. File deletion may not erase flash media or backups. Package metadata leaks limited record relationships. A production deployment needs an independent cryptographic/security assessment and a customer-approved recovery/key custody design.
