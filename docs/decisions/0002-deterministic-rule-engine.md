# ADR 0002 — Deterministic local rule engine

Date: 2026-07-26  
Status: Accepted

## Context

Care4 scenarios need reproducible, reviewable behavior tied to authorized profile facts, safety rules, and versioned rubrics. Hosted/generative behavior would add privacy, injection, nondeterminism, licensing, availability, and governance risk.

## Decision

The only active adapter is a deterministic local compiler and state machine. Inputs pin published profile, ontology, template, rubric, policy/schema versions, categories, difficulty distribution, explicit seed, and mode. Output records included/excluded facts, assumptions, transitions, safety boundary, rubric mapping, and versions and is schema validated before persistence.

## Alternatives considered

- Hosted LLM generation: rejected for no-external-service boundary and unvalidated output.
- Local downloaded model: rejected because no model/runtime download or approved model license/evidence exists.
- Free-form prompt scripts: rejected because prompts are not enforceable policy or a formal ontology.
- Static identical scenario list: insufficient for authorized profile variation and adaptive evidence.

## Consequences

Identical valid snapshots and seed are materially reproducible; the engine cannot improvise natural language beyond authored structures. Content coverage and quality depend on human authors and governance. A second risk or hidden fact appears only when authored.

## Safety and privacy

Speculation is excluded by default, conflicts/uncertainty remain, protected proxies are not inputs, profile injection text is data, and free-form candidate rationale is never automatically evaluated. Safe paths refer to the care plan/organizational escalation rather than universal clinical advice.

## Migration and rollback

Assigned instances retain version snapshots. New definitions create versions; retirement stops new assignment without rewriting history. Rollback republishes a reviewed compatible definition/version rather than editing completed records.

## Verification

Test deterministic repetition/different seeds, six-to-ten output, closed schema, source exclusions, unpublished/retired versions, hidden reveal, safety/prohibited transitions, injection-like text, and absence of automatic scoring/diagnosis/proxy use.
