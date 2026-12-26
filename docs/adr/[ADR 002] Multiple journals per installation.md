# [ADR 002] Multiple journals per installation

- Status: Accepted
- Date: 2026-12-29

## Context

The platform may need to serve more than one scholarly journal from the same
installation.

## Decision

Support multiple `Journal` records in one installation. Sections, volumes,
issues, submissions, editorial memberships, review criteria, audit events, and
outbound email records are associated with a journal. Journal-specific
permissions and editorial lists must remain scoped to that journal.

## Consequences

- Journal acronyms are unique and identify journals in the public API.
- The public issues API identifies the journal for each published issue.
- Adding another journal does not require a separate deployment or user account
  system.
