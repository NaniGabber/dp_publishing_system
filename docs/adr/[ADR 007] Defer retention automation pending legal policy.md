# [ADR 007] Defer retention automation pending legal policy

- Status: Accepted
- Date: 2026-12-29

## Context

The system needs GDPR-related data handling, but approved retention periods,
the controller identity, lawful bases, and the scope of legal holds have not
been supplied.

## Decision

Keep retention policies configurable, but leave automatic deletion and
anonymization disabled until the required legal and operational decisions are
approved. Provide user data export and queue erasure requests for manual
review; do not delete scholarly records automatically.

## Consequences

- The current behavior is a technical safeguard, not a claim of GDPR
  compliance or a legal retention schedule.
- Enabling scheduled deletion or anonymization requires the open questions in
  `docs/open_questions.txt` to be resolved first.
