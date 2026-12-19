# Contributing to Open MES

Thank you for your interest! Open MES is at an early stage, so discussing a change in an issue
before writing a lot of code saves everyone time.

## Ground rules

- Code, identifiers, comments, commit messages, API and technical docs are in **English**.
- No user-facing text in code or templates: use translation keys (`t("...")`) and add the key
  to **every** file in `src/openmes/locales/` (English is the reference).
- Business rules and permission checks live in the module's `service.py`, never in routes,
  so that the HTML pages and the JSON API behave the same.
- Every change to business or reference data writes an audit entry, in the same transaction.
- Store timestamps in UTC; store statuses and types as codes, translated at display time.
- The schema must work on PostgreSQL and SQLite: use generic SQLAlchemy types and add an
  Alembic migration for every model change.
- Dependencies must have a license compatible with MIT (MIT, BSD, Apache-2.0...).

## Workflow

1. Fork, create a branch, make your change with tests.
2. Run `ruff check src tests`, `ruff format src tests`, `mypy`, `openmes i18n check`, `pytest`.
3. Open a pull request describing the change and the requirement it covers (for example
   `EF-OF-02`), if any.

## Adding a translation

Copy `src/openmes/locales/en.json` to `<language-code>.json`, translate the values (not the
keys), and run `openmes i18n check`. You can test it without touching the code by putting the
file in the folder set by `OPENMES_LOCALES_DIR`.
