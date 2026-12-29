# [ADR 005] Read-only public issue API

- Status: Accepted
- Date: 2026-12-29

## Context

The public journal website needs publication dates and issue contents from the
editorial system without gaining access to private submissions or editorial
workflows.

## Decision

Expose published issue data through read-only JSON GET endpoints. Return only
published issues and their current contents, include the journal ID, name, and
acronym, and allow the configured `https://jieas.org` browser origin.

## Consequences

- The API does not expose drafts, reviews, reviewer identities, or private
  manuscript files.
- The public website must consume this API; that integration is separate from
  the Django implementation.
- Any additional allowed browser origin must be explicitly configured.
