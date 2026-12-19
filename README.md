# Open MES

Open MES is an open-source **Manufacturing Execution System** (ISA-95 level 3) for small and
medium plants. It runs **on-premise**, is written in **Python**, and is released under the
**MIT** license.

> **Status: pre-alpha.** This repository contains the MVP skeleton (accounts and roles, audit
> trail, translations, work orders) and the master data (lot 1). The MVP targets **discrete** production;
> batch and continuous modes, and machine data collection, come in V1.

## Features in this version

- **Local accounts** with three base roles: operator, team lead, admin (Argon2id password
  hashing, lockout after repeated failures, password policy, admin password reset, forced
  change at next sign-in).
- **Audit trail** from day one: every creation, change, status change and sign-in (successful
  or not) is written in the same transaction as the change. Entries are append-only, enforced by
  the ORM and by a database trigger. Searchable by user, object and period, exportable to CSV.
- **User interface in English and French**, from one JSON file per language. Adding a language
  means dropping a file (see [Translations](#translations)).
- **First-start wizard** (`/setup`, shown while no account exists): language, site and time
  zone, first administrator, then starting data (default reason set, demo line, or nothing).
  It also checks the database and the migrations.
- **Plant model** (ISA-95): site › areas › lines › stations › equipment. Codes are unique within
  their parent; elements are archived, never deleted. Each line has an execution model
  (discrete in the MVP). Weekly **shift calendar** per site, giving the OEE opening time.
- **Materials** with unit, type and tracking rule (none, lot, serial), **versioned routings**
  (operations with station, standard and setup time, expected parameters) and **versioned bills
  of materials** (components, quantity, consuming operation), each with its own version
  numbers. A version goes draft → validated → obsolete; only a draft can be changed and "New
  version" copies the current one. Work orders can only be made for materials with a validated
  routing.
- **Downtime and scrap reasons**: category › reason tree, planned / unplanned on the category,
  reasons offered on chosen stations, tablet display order, archiving instead of deleting.
- **CSV import** of materials and work orders, **all or nothing**: a preview lists every line
  with its errors and nothing is imported while one line is invalid. Headers and values are
  recognised in every loaded language (`quantité`, `Produit fini`...), separator `;` or `,`.
- Master data is changed by administrators only; team leads can read it. Entered labels are
  not translated.
- **Work orders** with their lifecycle:
  `created → planned → released → in progress ⇄ suspended → completed → closed` (+ `cancelled`).
- **Server-rendered UI** with HTMX and Jinja2 (no JavaScript build), and a **JSON REST API**
  with OpenAPI docs at `/api/v1/docs`. Both use the same service layer and permission checks.

## Quick start (Docker Compose)

```bash
cp .env.example .env          # set OPENMES_SECRET_KEY (and POSTGRES_PASSWORD)
docker compose up -d
docker compose exec app openmes create-admin
```

Then open <http://localhost:8000>. Put a reverse proxy with TLS in front of it in production and
set `OPENMES_SECURE_COOKIES=true`.

## Development

Requirements: Python 3.12+, PostgreSQL 16+ (only for running the app; tests use SQLite).

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"

export OPENMES_DATABASE_URL=postgresql+psycopg://openmes:openmes@localhost:5432/openmes
openmes db upgrade            # apply migrations
openmes create-admin          # create the site and a first administrator
openmes serve --reload        # http://127.0.0.1:8000
```

Checks run by CI:

```bash
ruff check src tests && ruff format --check src tests
mypy
openmes i18n check
pytest                                                      # SQLite, in memory
OPENMES_TEST_DATABASE_URL=postgresql+psycopg://... pytest   # same suite on PostgreSQL
```

The PostgreSQL test run **drops and recreates the `public` schema** of the database it is given:
use a dedicated database.

### Database migrations

Migrations live in `src/openmes/migrations` (Alembic). After changing a model:

```bash
alembic revision --autogenerate -m "describe the change"
```

Review the generated file: migrations must work on PostgreSQL and SQLite. A test fails if the
models and the migrations drift apart.

## Configuration

All settings are environment variables prefixed with `OPENMES_` (or a `.env` file), see
[`.env.example`](.env.example) and `src/openmes/core/config.py`.

## Translations

Translations are JSON files with English hierarchical keys, one per language:
[`src/openmes/locales/en.json`](src/openmes/locales/en.json) (reference) and `fr.json`.

```json
{
  "work_order": {
    "status": { "released": "Lancé" },
    "count": { "one": "{n} ordre de fabrication", "other": "{n} ordres de fabrication" }
  }
}
```

- Parameters use `{name}`; plurals use CLDR categories (`one`, `other`, ...) chosen from `n`.
- To **add a language**, drop `<code>.json` (for example `de.json`) in the folder set by
  `OPENMES_LOCALES_DIR` and restart: no code change, no build. Files there can also override
  existing keys.
- Missing keys fall back to English. `openmes i18n check` lists missing and extra keys per
  language (it runs in CI).
- Language choice: user profile, then the browser's language, then the site default, then English.
- Business data typed by users (item names, notes) is not translated.

## Project layout

```
src/openmes/
  core/         settings, database, security, i18n, errors, migrations runner
  users/        sites, accounts, roles and permissions, login and admin pages
  audit/        append-only audit trail, viewer and CSV export
  materials/    material definitions (items)
  workorders/   work orders and their lifecycle (pages, API)
  web/          application factory, request context, templating
  templates/    Jinja2 templates (HTMX)
  static/       CSS and vendored front-end libraries (htmx, Pico CSS)
  locales/      translation files
  migrations/   Alembic migrations
tests/
```

Each business module follows the same pattern: `models.py` (SQLAlchemy), `schemas.py`
(Pydantic), `service.py` (business rules, permission checks, audit), `web.py` (HTML pages) and
`api.py` (JSON API).

## Specification

The functional and technical specification (vision, requirements, data model, architecture
decisions, roadmap) is maintained separately by the project. Key architecture decisions:
modular monolith, PostgreSQL in production and SQLite for tests, local accounts with an
`AuthBackend` to add LDAP in V1, JSON translation files, audit trail from the MVP.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and [GOVERNANCE.md](GOVERNANCE.md).

## License

[MIT](LICENSE)
