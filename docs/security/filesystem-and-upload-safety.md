# Filesystem and upload safety

Build context: 2026-07-26

## Storage boundary

Care4 accepts no browser-supplied storage path, URL, remote reference, or archive. Runtime paths are resolved beneath the fixed repository-local `.care4/` root. Path traversal, absolute paths, NULs, symlink roots/targets, and paths escaping the root fail closed. Generated internal names replace uploaded filenames.

Sensitive files use restrictive permissions where the operating system supports
them, exclusive unpredictable temporary names, authenticated encryption before
final persistence, and atomic replacement/rename. The shared private-write
primitive closes the exclusive temporary descriptor on every path, fsyncs file
content before promotion, applies mode `0600`, and fsyncs the containing
directory on POSIX. Windows receives exclusive temporary creation and inherits
the repository data root's access-control list; Care4 does not claim that
Windows implements POSIX mode or directory-fsync semantics.

Failures and cancellation remove both temporary and promoted artifacts before
reporting the write as failed. Metadata commits run only after successful
promotion and directory synchronization. Metadata or audit failure rolls back
the database transaction and removes the promoted file. If removal or its
directory synchronization itself fails, the operation raises an explicit
integrity error with an opaque idempotent recovery handle; it never reports
success or exposes the internal path or content. A process loss after the
filesystem has already refused cleanup still requires operator storage
reconciliation; application completion is not claimed in that state.

## Bounded reads

Application reads of canonical policies, schemas, capability/build/data
manifests, ontology, rubric, training catalog, speech catalog and safety
policy, configuration, bootstrap credentials, vault ciphertext, and export
ciphertext use `care4.safe_files.read_bounded_regular_file`. The caller supplies
an absolute trusted root, a normalized relative path, a fixed non-sensitive
purpose label, and an explicit byte limit; absolute paths, empty paths,
traversal, alternate separators, NULs, malformed Unicode, overlong components,
links, directories, FIFOs, devices, sockets, missing content where required,
growth, shrinkage, and opened-object identity changes fail closed.

On POSIX the helper walks both the trusted root and relative parents through
directory descriptors with `O_DIRECTORY`, `O_CLOEXEC`, nonblocking access, and
`O_NOFOLLOW_ANY` on supported macOS systems or `O_NOFOLLOW` elsewhere. If the
platform exposes no no-follow primitive, the read is unavailable rather than
falling back to ordinary `open`. The final object is opened no-follow, checked
with `fstat`, read at most `maximum_bytes + 1`, and rechecked for device, inode,
type, and size before every descriptor is closed.
The source-hygiene verifier uses this same bounded reader for intended regular
source files and compares pre/post identity. It rejects a source symlink
without resolving or opening the target; unrelated root entries are counted
only and are never inspected or mutated.

On Windows the standard-library branch rejects symlink/reparse components,
confines the resolved path to the validated trusted root, and compares
pre-open, opened-handle, post-read, and current-path identities where the
runtime exposes a usable file identifier. Ambiguous identity fails closed.
This is the safest supported repository-only behavior, not a claim of
equivalence to POSIX descriptor traversal; reparse-point race behavior still
requires an independent Windows platform assessment.

Vault and export reads accept only generated internal basenames beneath the
exact organization storage directory. Their maximum ciphertext size is the
stored bounded plaintext size plus the fixed AES-GCM authentication tag.
Length, stored digest, tenant key, authenticated associated data, and
decrypted length must all agree. Errors expose no browser filename, plaintext,
or internal storage path.

## Recording gates

Routine capture is globally disabled by default. It requires all of:

1. explicit environment feature gate;
2. organization privacy-administrator enablement;
3. active routine-recording consent;
4. accepted authority review;
5. visible recording disclosure;
6. allowed routine context;
7. operator attestations that willingness and third-party conditions remain valid.

Care4 cannot verify legal authority or willingness. The human operator must stop when the care recipient objects or appears unwilling. There is no automatic, covert, background, continuous, intimate, or deliberately provocative recording.

Browser `MediaRecorder`, when supported and enabled, has explicit Start/Stop, a prominent live indicator, 120-second hard stop, cancel-and-discard, and local discard on navigation before confirmation. There is no automatic start/retry or upload before reconfirmation. Unsupported browsers use manual annotation without media.
The 120-second duration timer is separate from a five-second stop-finalization
watchdog. If the browser never delivers a valid final `stop` sequence, Care4
invalidates that capture generation, clears chunks and the file control, stops
all tracks, clears its timer handles, enters `FAILED`, and ignores late events.
A valid finalization retires the generation before entering
`READY_FOR_REVIEW`, so late recorder, stream, or track events from that
completed operation are ignored as well.

## Allowed and prohibited formats

The canonical upload policy defines the small browser-container allowlist. Validation independently checks:

- maximum raw upload size of 15 MiB and non-empty content;
- declared content type;
- optional extension;
- container magic/signature and adequate header length;
- declared duration metadata;
- purpose, consent, authority, organization, and upload state.

Archives, executables, scripts, documents, HTML, SVG, unknown/truncated signatures, MIME/extension/signature mismatch, URLs, and remote references are rejected. Filenames are display-only, length bounded, never placed into a response header without safe generation, and never used as a path.

Format/signature validation is not antivirus and does not prove a file harmless. The pilot performs no media decoding, transcription, face/speech/emotion analysis, or content-based malware inspection. A future media parser increases attack surface and requires sandboxing, provenance review, resource limits, fuzzing, and malware policy.

## Persistence sequence

1. Authenticate, authorize, and resolve active tenant server-side.
2. Validate gate, purpose, consent/authority, state, metadata, request/content type, and size.
3. Read only within bounded in-memory upload handling.
4. Validate declared type/extension/signature independently.
5. Generate object UUID, vault identifier, nonce, and canonical AAD.
6. Encrypt to an exclusive temporary file under `.care4/tmp/`, flush and fsync it.
7. Atomically move only the authenticated ciphertext into `.care4/vault/`,
   enforce its private mode, and fsync the tenant directory on POSIX.
8. Re-check consent/state and commit metadata and the minimum audit event in a
   database transaction.
9. If that transaction fails, remove the promoted ciphertext and synchronize
   the removal; surface any cleanup-integrity failure explicitly.
10. Delete temporary content on every terminal path.

Download requires tenant authorization at request time, supplies `Cache-Control: no-store`, a generated safe content disposition, `nosniff`, and no vault path.

## Retention and deletion

Raw media defaults to seven days, may be deleted earlier after structured annotation, and normally cannot exceed 30 days. An exceptional hold requires a documented privacy-administrator workflow and remains visible. Repeated deletion is idempotent. Raw media is excluded from ordinary assessment/package/privacy export; a separate explicitly authorized action and warning are required.

Physical deletion is journaled. In one database commit Care4 detaches the live
vault/export filename and creates a `STAGED` tombstone containing a generated
basename, tenant and pseudonymous object identifiers, and controlled operation
codes—never plaintext, a browser path, or a raw absolute path. Only after that
commit does Care4 resolve the basename beneath the validated tenant root, reject
symlinks/non-regular files/live metadata or rotation references, unlink, fsync
the containing directory where supported, and mark `COMMITTED`.

Recovery addresses only bounded journal rows. It distinguishes a file removed
in the current attempt, a journaled target already absent after interruption,
and a target missing before staging. If a file was missing at staging but later
appears under that name, deletion stops rather than removing potentially
unrelated content. Journal cleanup is time-bounded and occurs only after
physical completion and durable request/retention accounting.

Deletion removes ciphertext and metadata references and verifies absence as far
as the application can determine. It cannot erase filesystem snapshots,
wear-levelled blocks, customer backups, or copied exports.
