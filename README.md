# IEAS Publication System

A Django application for submitting and reviewing scholarly manuscripts. It
supports multiple journals in one installation, contextual editorial
memberships, double-blind review, issue publication, and a public read-only
archive of published issues.

## Features

- Django registration, login, logout, password reset, and account profiles.
- One user identity can author submissions, review papers, or hold editorial
  memberships for different journals.
- Manuscript submission and revision, reviewer invitations, review forms, and
  editorial decisions.
- Journal, volume, issue, and published issue management.
- Private manuscript storage with scoped downloads and upload metadata
  sanitization for supported document formats.
- Public HTML issue archive and read-only JSON endpoints.
- Audit events and user data export; erasure requests are queued for manual
  review. Automatic retention enforcement is disabled pending an approved
  policy.

Architecture decisions and the detailed authentication/data model are
documented in [docs/adr/](docs/adr/README.md) and
[docs/authentication.md](docs/authentication.md).

## Requirements

- Docker Engine
- Docker Compose v2 (`docker compose`)

The Compose setup runs Django and PostgreSQL. It is configured for local
development, not production.

## Run locally with Docker

From the repository root:

```shell
docker compose up --build
```

The web container applies migrations, collects static files, and starts the
Django development server. Open <http://localhost:8000/>.

Useful local URLs:

| URL | Purpose |
| --- | --- |
| `/register/` | Create an account |
| `/login/` | Sign in |
| `/password-reset/` | Request a password reset |
| `/submissions/` | Signed-in submission workspace |
| `/accounts/profile/` | Signed-in profile settings |
| `/issues/` | Public archive of published issues |
| `/api/public/issues/` | Public read-only issue API |
| `/admin/` | Django administration |

To create an administrator account:

```shell
docker compose exec web python manage.py createsuperuser
```

Stop the containers with `Ctrl+C`, or run `docker compose down`. The named
PostgreSQL volume is preserved by `docker compose down`.

## Tests and checks

Run the Django checks and test suite inside the web container:

```shell
docker compose exec web python manage.py check
docker compose exec web python manage.py test
```

Development tooling is declared in the optional `dev` dependency group. With
Python 3.12 or later installed, set it up from the repository root:

```shell
python -m pip install ".[dev]"
pre-commit install
pre-commit run --all-files
```

The pre-commit hooks run Ruff linting, Ruff formatting checks, and strict mypy
for the Django application.

## Project layout

```text
publishing_system/
  accounts/          Authentication, profiles, and account-related views
  publications/      Journals, submissions, reviews, and issue workflows
  publishing_system/ Django settings and root URL configuration
docs/
  adr/               Architecture decision records
  authentication.md  Data model, workflows, and operational notes
docker-compose.yml   Local Django and PostgreSQL services
```

## Configuration and production note

`.env.example` lists supported Django settings. Local Compose uses development
defaults; configure environment variables explicitly when changing them. Do
not use the local Compose credentials, Django development server, development
secret-key fallback, or console email backend for production. Production
deployment must provide its own secret, database credentials, allowed hosts,
HTTPS settings, email backend, and private persistent storage. SMTP values are
intentionally not included in this repository.
