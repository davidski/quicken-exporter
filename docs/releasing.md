# Releasing

This is maintainer guidance; users installing the project can follow the
[release instructions in the README](../README.md#quick-install-from-the-latest-release).

The release workflow runs on pushes to `main`. Release Please uses
[Conventional Commits](https://www.conventionalcommits.org/) to open or update a
release pull request with the version, changelog, and package metadata changes.
Merging that pull request creates the GitHub release. The workflow then builds
`qdf-export-bundle.zip` from the release tag and uploads it with a SHA-256 file.

Mark breaking changes with `!` (for example, `feat!: change export schema`) or
a `BREAKING CHANGE:` footer. The package release version and the exported
SQLite schema versions are maintained separately; update the relevant schema
documentation and version constants when changing an export schema.
