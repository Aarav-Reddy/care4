# Logging policy

Build context: 2026-07-26

## Principle

Application logs are operational metadata, never a shadow data store. Do not log request bodies, uploaded bytes, form values, decrypted payloads, exports, or model/user free text. Logging success must not depend on exposing sensitive context.

## Allowed vocabulary

Bounded structured fields may include:

- generated request ID;
- route or service name;
- result status and stable safe error code;
- coarse duration bucket;
- actor pseudonymous UUID;
- organization UUID;
- object pseudonymous UUID;
- action code;
- schema, policy, or key version;
- exception class (not raw message) where reviewed.

Identifiers remain personal/security-relevant metadata and must be access-controlled and retained only for an operational purpose.

## Prohibited content

Never log:

- names, email or postal addresses, phone numbers, or contact details;
- profile text, routines, care facts, incidents, family details, or consent supporting details;
- candidate answers/rationale, assessment evidence/explanations, appeals, accommodations, or outcomes;
- communication-style language/vocabulary/phrases/timing, synthetic dialogue or
  utterance-plan content, browser voice names, playback events, rate/text-only
  choices, or speech-related accommodation choices;
- recordings, transcripts, media names/bytes, file contents, or decrypted payloads;
- passwords, master/data/signing keys, nonces paired with plaintext, export passphrases;
- sessions, cookies, CSRF tokens, authorization headers, secret environment values;
- signed or exported package contents;
- raw request/response bodies, query strings containing user content, or stack traces sent to end users.

## Enforcement

A redaction filter applies a conservative safe-field allowlist and replaces known secret/value patterns before formatting. Application code uses stable event names and explicit metadata dictionaries, not interpolation of objects or exception messages. Verification reports store bounded command summaries and must filter sensitive content. The repository policy checker searches active code for prohibited logging patterns and seeded distinctive literals.

Redaction is defense in depth, not authority to log sensitive data. Code review should reject the source field before relying on a filter.

## Error behavior

Validation, authorization, conflict, unavailable capability, cryptographic integrity, audit integrity, and unexpected server errors have distinct stable codes. User-facing errors state what was and was not saved, contain no stack trace/secret, and do not reveal cross-tenant object existence. Corruption and cryptographic/audit failures are not swallowed.

Debug logging is controlled by environment. Production settings fail closed and never enable Django debug pages. Local development should still use synthetic data.

## Retention and access

Logs remain local, are not transmitted, and are not used for analytics or model training. Production retention, rotation, access review, and deletion are not implemented by this pilot and must be selected before deployment. Avoid adding persistent file logging merely for convenience.

## Review

Before release, run the sensitive-data/log policy checker, inspect representative errors and the verification report, and search for distinctive synthetic secrets/text. Passing a scan is not proof that all future values will be redacted.
