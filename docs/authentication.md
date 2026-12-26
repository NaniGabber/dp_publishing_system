# Authentication and journal data model

Accepted architecture decisions are recorded in the [ADR index](./adr/README.md).

## Authentication and authorization

The project keeps Django's `django.contrib.auth.User`; the configured
`AUTH_USER_MODEL` is not replaced. Registration creates a regular account,
stores passwords with Django's salted password hashers, and does not grant
staff or superuser privileges. Tests verify the raw password is not stored and
that identical passwords receive different salts. Login, POST-only logout,
password reset, and the authenticated home page use Django's built-in auth
views and protections.

There is one account model. Authors and reviewers are users connected to
submissions and review assignments. Editorial roles are contextual
`EditorialMembership` records:

- Associate Editor: scoped to one journal section.
- Editor-in-Chief and Managing Editor: scoped to the journal.
- Administrator: Django `is_staff`, `is_superuser`, groups, and permissions;
  no custom global administrator role.

Profile photos are validated as images and served only through an
authenticated endpoint for the signed-in user's own profile. They do not use
a public media URL, because the configured media root also contains private
manuscript files.

## Journal relationship diagram

```mermaid
erDiagram
    USER ||--o| PROFILE : has
    JOURNAL ||--o{ JOURNAL_SECTION : contains
    JOURNAL ||--o{ VOLUME : publishes
    VOLUME ||--o{ ISSUE : contains
    JOURNAL ||--o{ EDITORIAL_MEMBERSHIP : grants
    USER ||--o{ EDITORIAL_MEMBERSHIP : holds
    JOURNAL_SECTION o|--o{ EDITORIAL_MEMBERSHIP : scopes
    ISSUE ||--o{ SUBMISSION : target
    JOURNAL_SECTION ||--o{ SUBMISSION : classifies
    USER ||--o{ SUBMISSION : submits
    SUBMISSION ||--o{ SUBMISSION_AUTHOR : credits
    USER o|--o{ SUBMISSION_AUTHOR : may_match
    SUBMISSION ||--o{ SUBMISSION_KEYWORD : tags
    SUBMISSION ||--o{ SUBMISSION_REVISION : versions
    USER ||--o{ SUBMISSION_REVISION : submits
    SUBMISSION_REVISION ||--o{ SUBMISSION_FILE : contains
    USER ||--o{ SUBMISSION_FILE : uploads
    SUBMISSION_REVISION ||--o{ REVIEW_ASSIGNMENT : receives
    USER o|--o{ REVIEW_ASSIGNMENT : reviews
    REVIEW_ASSIGNMENT ||--o| REVIEW : receives
    JOURNAL ||--o{ REVIEW_CRITERION : defines
    REVIEW ||--o{ REVIEW_SCORE : scores
    REVIEW_CRITERION ||--o{ REVIEW_SCORE : evaluates
    SUBMISSION ||--o{ CONFLICT_OF_INTEREST : records
    USER ||--o{ CONFLICT_OF_INTEREST : has
    SUBMISSION_REVISION ||--o{ EDITORIAL_DECISION : records
    USER ||--o{ EDITORIAL_DECISION : decides
    ISSUE ||--o{ ISSUE_ARTICLE : orders
    SUBMISSION ||--o{ ISSUE_ARTICLE : placed_in
    JOURNAL ||--o{ OUTBOUND_EMAIL : archives
    SUBMISSION o|--o{ OUTBOUND_EMAIL : concerns
    JOURNAL ||--o{ AUDIT_EVENT : records
    SUBMISSION o|--o{ AUDIT_EVENT : concerns
    USER o|--o{ AUDIT_EVENT : acts
    USER o|--o{ RETENTION_POLICY : updates
    USER ||--o{ PRIVACY_REQUEST : submits
```

`IssueArticle` keeps placement/removal history, while its database constraints
allow only one current issue placement per submission. Reviewer assignments
may initially contain only an email address, allowing invitations before a
reviewer has an account. Manuscript files use private filesystem storage and
do not expose a public storage URL. The service layer enforces a 20 MB
aggregate file limit, author exclusion, active conflict exclusion, and
pre-publication issue transfer. File download routes check the user's
submission scope before returning a file.

Uploads are sanitized before private storage. DOCX core, extended, custom,
and thumbnail properties are removed; PDF Info and XMP metadata are removed;
ZIP timestamps, comments, extra fields, and host attributes are normalized.
PDF and DOCX files contained in LaTeX ZIP packages are sanitized as well.
This does not remove identifying names, affiliations, comments, or tracked
changes from the manuscript content, so authors still need to inspect their
documents for double-blind review. Invalid, encrypted, or excessively large
archives are rejected rather than stored without sanitization. Rewriting a
PDF also invalidates any embedded digital signatures.

## Journal workflows and endpoints

- Authors submit a manuscript, authors, keywords, and a file; they can upload a
  numbered revision after a revision decision.
- Associate Editors and the Editor-in-Chief can invite reviewers and record
  decisions; the Managing Editor and Editor-in-Chief can set intake status and
  manage issue dates and contents.
- Reviewer invitations are signed, email-bound links. A reviewer without an
  account can register with the invited email and accept or decline. Review
  forms include journal criteria and a separate confidential-comments field.
- Editors can filter submissions and export the same scoped list as CSV.
- Review invitations and decision emails use text templates and are archived
  with delivery status. Development uses Django's console email backend.
- Audit events are recorded for submission, file, review, decision, issue, and
  intake actions.

Published issue data is available as read-only JSON:

- `GET /issues/` (public HTML archive of published issues)
- `GET /api/public/issues/`
- `GET /api/public/issues/<issue-id>/`

Only published issues and current contents are returned. The default CORS
origin is `https://jieas.org`, configurable with
`PUBLIC_ISSUES_ALLOWED_ORIGIN`. The API returns issue number, volume, year,
publication date, article order, title, section, and author names. Each issue
also includes its journal ID, name, and acronym so a multi-journal site can
identify the publication.

## GDPR and retention configuration

`RetentionPolicy` stores category, start event, period, post-expiry action, and
legal hold. Example durations in tests are inactive test data only, not a
production retention schedule or legal recommendation.
`RETENTION_POLICY_ENFORCEMENT_ENABLED` defaults to false. No scheduled
deletion or anonymization job is implemented or should be enabled until the
controller, lawful bases, approved periods, and legal-hold scope are reviewed.
Signed-in users can export their account data as JSON and submit an erasure
request. Erasure requests are queued for manual review; no data is erased
automatically because the lawful retention rules have not been approved.
The profile still contains legacy optional personal fields; whether to remove
them and their retention needs confirmation.

## Local setup and tests

Start the application and database from the repository root:

```shell
docker-compose up --build
```

From `publishing_system`, run:

```shell
python manage.py check
python manage.py test
```

The authentication end-to-end test uses Django's HTTP client with CSRF checks
to cover registration, login, logout, protected-page access, password-reset
email delivery, password replacement, and subsequent login. Journal workflow
tests cover author submission and revisions, external reviewer invitation and
review, role and cross-journal scope, editorial decisions and email archive,
issue management and publication API, private downloads, scoped CSV, audit
events, data export, and erasure request safety. The complete suite was run in
the Docker PostgreSQL container.

Install development tools from the repository root with
`python -m pip install ".[dev]"`, then install hooks with `pre-commit install`.
Run `pre-commit run --all-files` for Ruff, formatter, and mypy checks. From
`publishing_system`, run `mypy .` for strict type checking of the complete
project, including its tests and configuration. Generated migrations are
excluded.
Run `python manage.py test` for the integration and negative test suite.

Daily backups, a measured two-second list response, and full browser-automation
tests still need deployment or acceptance criteria.
