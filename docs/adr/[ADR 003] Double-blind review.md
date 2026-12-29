# [ADR 003] Double-blind review

- Status: Accepted
- Date: 2026-12-29

## Context

The review process requires authors not to see reviewer identities and
reviewers not to see author identities.

## Decision

Use a double-blind workflow. Reviewer assignments are separate from author
records, confidential reviewer comments are separate from comments to authors,
and private manuscript access is checked through the submission permissions.

## Consequences

- The application must not expose reviewer names in author-facing pages or
  responses.
- Uploaded manuscript content still needs author review: automated metadata
  cleaning does not remove names, affiliations, comments, or tracked changes
  from the document content.
