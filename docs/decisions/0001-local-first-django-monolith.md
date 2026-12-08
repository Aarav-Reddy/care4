# ADR 0001 — Local-first Django monolith

Date: 2026-07-26  
Status: Accepted for local pilot

## Context

Care4 needs a significant testable skeleton without cloud accounts, external database, SPA toolchain, telemetry, or runtime internet. It processes privacy-sensitive, tenant-scoped records and needs coherent authorization, migrations, forms, CSRF, templates, and tests.

## Decision

Use the patched Django 5.2 LTS line (currently 5.2.17) with server-rendered semantic HTML, local plain CSS/vanilla JavaScript, SQLite and repository-local `.care4/` storage. Bind development to `127.0.0.1`. Organize the monolith into applications and service/policy boundaries; use versioned schemas and ontology separately from models.

## Alternatives considered

- Separate API and SPA: rejected for extra supply chain, client authorization complexity, and no pilot need.
- Microservices/queues: rejected for operational/data-flow complexity.
- Hosted backend/model/database: rejected by local-first/no-service boundary.
- Standard-library web stack: rejected because recreating mature authentication, CSRF, ORM, migrations, templates, and test tooling would increase risk.

## Consequences

Benefits: one deployable process, transaction boundaries, minimal network surface, straightforward local bootstrap, and server-side security controls. Costs: SQLite/local-filesystem concurrency, single-machine availability, and future migration work. A monolith still requires strict internal boundaries.

## Privacy and security

Local custody avoids routine third-party transfer but does not secure a compromised host or remove legal obligations. Sensitive application payloads require envelope encryption; tenant authorization is server-side. CSP and local assets preserve the no-external-resource boundary.

## Migration and rollback

Migrations are ordinary Django migrations. A future PostgreSQL path copies opaque ciphertext and verifies counts, audit chains, and signatures. Rollback uses a compatible code/database pair; never rewrite migration history.

## Verification

Bootstrap, Django checks/migrations/tests, tenant isolation, HTTP headers, offline capability checks, smoke workflow, and production fail-closed configuration must pass. Production remains blocked.
