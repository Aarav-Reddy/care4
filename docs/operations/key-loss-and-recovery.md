# Key loss and recovery

Build context: 2026-07-26

## Critical fact

The local 32-byte master key wraps every organization data key. Without the correct master key (or a valid separately secured backup), encrypted tenant records and signing private keys are unrecoverable. Care4 has no cloud escrow, recovery API, hidden key, or support backdoor.

Bootstrap must never silently generate a replacement key for an existing database/vault. A replacement would not recover old content and could create dangerous mixed state.

## Prevention

- Restrict `.care4/secrets.env` permissions and host access.
- Never commit, log, print, email, paste into tickets/chat, or place key material in ordinary backup logs.
- Establish a customer-owned, encrypted, access-controlled recovery copy with two-person governance before real use.
- Document key version, custodian roles, recovery test, backup location/type, retention, and destruction.
- Back up the database, vault, and matching key metadata as one consistent recovery set.
- Test recovery using synthetic data without exposing the key in command history/output.

The local demo does not implement key escrow or hardware-backed custody.

## Suspected missing key

1. Stop sensitive writes and server startup attempts that could alter state.
2. Confirm the repository/data-root pair and configuration path without printing file contents.
3. Run structural diagnostics only if they do not echo secrets.
4. Determine whether `.care4/secrets.env` was moved, permissions changed, or an approved recovery copy exists.
5. Do not generate/edit key values, delete the database/vault, or trial random keys.
6. Record safe incident metadata and engage the authorized key custodian/security owner.

If no valid copy exists, record the data as cryptographically unrecoverable. Follow privacy/legal/customer incident processes; do not claim deletion solely because decryption is impossible.

## Wrong or corrupt key

An authentication or wrapped-key failure is not evidence that data is absent. Preserve the database/vault bytes and safe metadata, stop, and compare only approved key identifiers/digests through a specialist procedure. Never include raw key material in a ticket or diff.

## Planned master-key rotation

1. Create an operator-controlled consistent recovery set and verify it.
2. Run doctor/audit/package checks.
3. Generate the new 32-byte key through an approved secure mechanism.
4. Use `rewrap-tenant-keys` secure input; do not place keys on a visible command line.
5. Authenticate every existing wrap and stage new wraps.
6. Confirm the restrictive `.care4/secrets.env.rewrap-pending` recovery file exists; normal
   application startup remains fail-closed while it is present.
7. Commit only under the command's transaction/recovery contract. If interrupted, rerun the
   command with the same exact old and new material. Rows already under the new key are
   authenticated and left unchanged; old-key rows are completed.
8. The command atomically promotes the pending secrets file only after all rows authenticate
   under the new key. Never delete or edit the pending file by hand.
9. Rerun doctor, tenant-key decrypt checks, audit, package verification, and representative encrypted records.
10. Keep the old key under a short documented rollback hold.
11. Retire/destroy the old copy only after acceptance and rollback expiry.

Rewrapping does not decrypt all application payloads. It does not rotate tenant keys. An interruption must be resumed/rolled back using command state, never repaired by hand.

## Tenant-key or signing-key compromise

Stop affected issuance/writes, rotate to a new version, preserve old keys only for necessary historical reads/verification, assess exposure, review packages/events since compromise, notify under the incident plan, and consider bounded re-encryption. Package signatures made under a compromised private key require explicit trust review; cryptographic validity alone is insufficient.

## Decommission

Verify approved deletion of dependent ciphertext, vault files, exports, database copies, credentials, and customer-controlled recovery copies. Storage wear leveling, snapshots, and external backups may retain bytes; document actual limits.
