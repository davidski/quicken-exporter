# Contributing

Issues and pull requests are welcome. For questions or anything private, see
[Contact](README.md#contact).
Everyone taking part follows the [Code of Conduct](CODE_OF_CONDUCT.md).

## Never share real financial data

This repository is public. Issues, pull requests, test fixtures and examples
use invented account, payee and personal names. Never attach a QDF, QHI or
SQLite export, a log, or a screenshot that shows real data.

## Commit messages

Pull request titles and commit messages follow
[Conventional Commits](https://www.conventionalcommits.org/). The changelog is
built from them, so the type matters:

- `feat:` for new behavior, `fix:` for bug fixes, `docs:` for documentation.
- `chore:`, `ci:`, `test:`, `refactor:` and `build:` for changes that don't
  belong in the changelog.

Mark a breaking change with `!` (for example, `feat!: rename a schema column`)
or a `BREAKING CHANGE:` footer.

## Schema changes

The SQLite schema has its own version, separate from the package version. A
change to the export schema updates `schema_version`,
[docs/sqlite-schema.md](docs/sqlite-schema.md) (or
[docs/qhi-sqlite-schema.md](docs/qhi-sqlite-schema.md) for Home Inventory) and
the [query skill](skills/quicken-sqlite-query/SKILL.md). These describe only the
current schema. Leave history to the changelog. Also check
[`demos/dashboard.html`](demos/dashboard.html) and
[`demos/wrapped.html`](demos/wrapped.html) against the new schema.
