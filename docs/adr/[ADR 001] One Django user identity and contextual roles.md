# [ADR 001] One Django user identity and contextual roles

- Status: Accepted
- Date: 2026-12-29

## Context

A person may submit papers, review submissions, or serve on editorial teams.
Those activities can overlap and should not require separate accounts. Django's
existing `User` model is already in use.

## Decision

Keep one Django user model. Represent authorship, reviewer assignments, and
editorial membership as relationships to that user. Scope Associate Editors to
journal sections and Editor-in-Chief / Managing Editor memberships to journals.
Use Django staff status, superuser status, groups, and permissions for global
administration rather than a custom global role system.

## Consequences

- A user can hold multiple journal-specific responsibilities at once.
- Access checks must evaluate the relevant journal, section, submission, and
  assignment relationships.
- Replacing `AUTH_USER_MODEL` is not part of this work.
