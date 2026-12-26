# [ADR 006] Sanitize uploaded document metadata

- Status: Accepted
- Date: 2026-12-29

## Context

The journal uses double-blind review, and submitted DOCX, PDF, and LaTeX ZIP
files can carry identifying document or archive properties.

## Decision

Before private storage, remove DOCX document properties, PDF Info and XMP
metadata, and normalize ZIP archive metadata. Sanitize nested DOCX and PDF
files inside LaTeX ZIP packages. Reject files that cannot be sanitized rather
than saving their original bytes.

## Consequences

- This is metadata cleaning, not full manuscript anonymization. Authors remain
  responsible for identifying content, comments, and tracked changes.
- Password-protected PDFs are rejected.
- Rewriting a PDF invalidates embedded digital signatures.
- ZIP archives are subject to limits on expanded size, member count, and
  nesting depth.
