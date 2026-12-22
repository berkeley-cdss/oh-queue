# Contributing

To set up the app on your computer, see [Installation](README.md#installation). For how the code fits together, see [docs/development.md](docs/development.md).

If you're a new developer, you can make changes in a fork, or ask for write access to this repository on Slack. PRs from forks don't get a preview.

## Making a change

1. Make your changes on a branch, not on `main`, in this repository or your fork.
2. Add tests with your change. Before you push, run what CI does (see [Running tests](README.md#running-tests)). `yarn format` formats the frontend with Prettier, which CI doesn't check.
3. Open a PR into this repository's `main`. If its branch is in this repository, a preview is deployed to staging, and its URL is commented on the PR. A PR with a migration can't be tried there (see [migrations.md](docs/migrations.md)).
4. To merge, the PR needs an approving review, and these checks to pass: the server, frontend, end to end and accessibility tests, flake8, and the dependency checks.
5. Squash and merge. The commit on `main` is named after the PR, or after its commit if it has only one, so make both say what the change does. A branch in this repository is then deleted, and staging deploys the change.

Codecov also comments on each PR, and its check fails if the PR lowers the server tests' total coverage. That check isn't required to merge, but add tests rather than ignore it.

Some changes need something more:

- **A new page** has to be added to the accessibility audit, or its tests fail (see [a11y.md](docs/a11y.md)).
- **A new environment variable** goes in `.env.example`, both deployment workflows (`deploy-production.yml` and `pr-staging.yml`), and staging's Cloud Run service, whose variables are set by hand.
- **A script, style or font from another site** is blocked by the Content-Security-Policy (`oh_queue/security_headers.py`). Bundle it instead.

## Releases

Merging doesn't change production. To release, publish a GitHub Release with a new tag on a commit that staging has deployed, numbered after the last one (`v1.0.3`, then `v1.0.4`). Someone listed as a reviewer has to approve the deploy. See [Production](README.md#production) first, for rolling back and for when not to release.
