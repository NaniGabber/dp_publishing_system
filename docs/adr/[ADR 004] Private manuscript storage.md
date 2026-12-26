# [ADR 004] Private manuscript storage

- Status: Accepted
- Date: 2026-12-29

## Context

Submitted manuscripts and revisions are confidential and must not be served
from a public static or media URL.

## Decision

Store manuscript files in private filesystem storage and provide downloads only
through an authenticated endpoint that checks the requesting user's
submission-level access. Accept DOCX, PDF, and ZIP LaTeX packages, with a
20 MB aggregate limit per submission.

## Consequences

- Direct public file URLs are unavailable.
- Any new file access path must reuse the same authorization checks.
- File storage location, backups, and production access controls remain
  deployment responsibilities.
