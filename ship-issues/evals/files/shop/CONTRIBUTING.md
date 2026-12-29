# Contributing

Every commit passes `npm test` and `npm run lint`. Commit messages follow Conventional Commits.

Releases: push an annotated tag `vX.Y.Z` on `main`. `.github/workflows/release.yml` then publishes the
GitHub release with a generated changelog.
