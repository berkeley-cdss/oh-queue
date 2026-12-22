# Office Hours Queue

## Overview

Provides a web-based interface for requesting help during office hours.

Students request help on an assignment and question number from a location.

Students and staff sign in with bCourses, and a person's staff role in each course comes from their bCourses enrollment.

One site serves every course, with seating's and sections' routes: after signing in, `/offerings` lists your courses, and each course's queue is at `/offerings/<bCourses course id>/`. Course staff set up a queue for one of their bCourses courses with **Import courses from Canvas**. A course moved from one of the old per-course sites keeps its data under its old key (such as `cs61a`): a maintainer links it to its bCourses course with `python manage.py link-offering <bCourses course id> <key> "<name>"`.

Scripts can get a course's tickets, locations and assignments with an API key that a course admin makes on the Admin page; see [docs/api.md](docs/api.md).

## Installation

Requires Python 3.14 and Node 24 (`mise install` picks both up from `mise.toml`). On Windows, use [WSL](https://learn.microsoft.com/en-us/windows/wsl/install). From the repository root:

```
cp .env.example .env
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
yarn install
python manage.py initdb
python manage.py seed_data
yarn dev
```

`yarn dev` runs the Flask server on port 3000 and Vite's dev server on port 5173, which serves the React app in `src/` to the Flask page and updates it as you edit. (`python manage.py run_server` on its own serves the last `yarn build` instead.) Then open http://localhost:3000/offerings/1234567/ (the course `seed_data` sets up) and sign in. The database is SQLite (`app.db`) unless `.env` sets `DATABASE_URL`.

In development, Canvas is mocked by default, as in seating and sections: signing in goes to `/dev_login/`, which lists the fake Canvas's users (`oh_queue/fake_canvas_data`, the same as sections') and their roles, with a button to sign in as each. Yu Long is a TA, Oski Bear a teacher, and Jimmy Xu a student in CS 169A (Canvas course 1234567). To sign in with bCourses instead, set `MOCK_CANVAS=false` and set `CANVAS_CLIENT_ID` and `CANVAS_CLIENT_SECRET` in `.env` to the UC Berkeley sandbox's developer key. `seed_data`'s course is the fake Canvas's, so with bCourses, import one of your sandbox courses instead.

| Environment | Canvas |
| --- | --- |
| Production and staging | bCourses |
| PR previews | test bCourses, [ucberkeley.test.instructure.com](https://ucberkeley.test.instructure.com/) |
| Local development | mocked, or the [Canvas sandbox](https://ucberkeleysandbox.instructure.com/) with `MOCK_CANVAS=false` |

To get access to the Canvas sandbox, ask the maintainers on Slack. You'll be an admin there, so you can create developer keys and make your own courses. The sandbox must not hold real student data.

Test bCourses is a separate copy of bCourses, which Instructure overwrites with bCourses' data once a month ([on the third Saturday](https://community.instructure.com/en/kb/articles/664262)). So a course, enrollment or role changed in bCourses since then doesn't show on a preview. To try something with one, change it in test bCourses, which doesn't affect bCourses and lasts until the next overwrite, then sign in to the preview again. Test bCourses has real student data, so treat it as you would bCourses.

`seed_data` adds sample assignments, locations, students and tickets.

When you pull a change that adds a migration, every page says to run `flask db upgrade`, which updates your database and keeps its data. Before you switch away from a branch with a migration of its own, undo it with `flask db downgrade`. See [Your local database](docs/migrations.md#your-local-database), which also says how to start over.

If your database was seeded before the fake Canvas, it still has the old seeded course (Canvas course 157, under the key `cs61a`), which no fake Canvas user is enrolled in, so you can't open it. To get a database with only CS 169A, [start over](docs/migrations.md#starting-over).

## Deployment

The app runs on Google Cloud Run, like seating and sections, from the `Dockerfile`: one non-root gunicorn worker with threads, with a health check at `/health`. The image builds the frontend with Vite (`yarn build`, into `oh_queue/static/dist/`), and Flask adds the bundle to the course page (`oh_queue/vite.py`). It connects to Cloud SQL as the service account it runs as (`CLOUD_SQL_INSTANCE`, `DB_USER`, `DB_NAME`), so no database password is stored, and gets its other secrets from Secret Manager.

Each pull request from a branch in this repository, except Dependabot's, is deployed as a preview on the staging project (`.github/workflows/pr-staging.yml`), and the preview's URL is commented on the PR. Previews share the staging database and never run migrations; see [docs/migrations.md](docs/migrations.md).

Staging (`oh-staging`) is built and deployed from every commit on `main` by a Cloud Build trigger in `staging-cdss-web-apps`, which tags its image with the commit SHA.

### Production

Pushing a `v*` tag, or publishing a GitHub Release that creates one, runs `.github/workflows/deploy-production.yml`. It waits for a reviewer's approval in the `production` environment. The first time a commit is released, it copies staging's image of that commit, with the same digest, into the `oh` repository in `production-cdss-web-apps`. It then deploys that image to the `oh` service, so production runs exactly what staging ran. Tag a commit on `main` that staging has built. A pushed tag runs migrations when the new revision starts.

To roll back, run the workflow from an older tag ("Run workflow", then choose the tag). It deploys production's own copy of that image, so it works even after staging has deleted old images. A manual run doesn't run migrations: the older code keeps working on the newer database (see [docs/migrations.md](docs/migrations.md)), and couldn't migrate it anyway.

**Don't deploy a new release by hand.** Run the workflow manually only to roll back or to redeploy what's already running. A release whose migrations the database doesn't have yet would start without migrating, and the schema check (`oh_queue/schema_check.py`) would return 503 for every page, API call and `/health` until someone migrated. So a manual run first compares the tag with the commit production's running revision was deployed from, and refuses the tag if it adds migrations that commit doesn't have. A tag's push run can miss its deploy: it may be rejected, or cancelled while waiting (GitHub keeps one waiting run, so a third tag cancels the second's run). To deploy that tag, re-run its push run from the Actions tab ("Re-run all jobs"): a re-run counts as a push, so it runs migrations.

**Don't roll back by re-running an older tag's push run.** For the same reason, that re-run counts as a push, so the older code runs `flask db upgrade` on a database with migrations it doesn't know. Alembic fails ("Can't locate revision"), the new revision never starts, and production stays where it was. Roll back with "Run workflow" instead.

A rollback runs the workflow as it was in the tag you choose, not as it is on `main`. Since that file sets the service's whole configuration, rolling back also restores that tag's scaling flags, environment variables and secrets, and an older tag may lack checks added since (such as the migration check above). After a rollback, compare the tag's workflow with `main`'s, and fix anything production still needs in a new release.

**"Run workflow" doesn't work from v1.0.0, v1.0.1 or v1.0.2.** Their workflow checks out the code after signing in to Google Cloud, which deletes the credentials, so a manual run fails at its first `gcloud` command and production stays where it was. To go back to one of them, deploy production's copy of its image by hand, with migrations off:

```
gcloud run services update oh --region=us-west1 --project=production-cdss-web-apps --image=us-west1-docker.pkg.dev/production-cdss-web-apps/oh/oh:v1.0.2 --update-env-vars=RUN_MIGRATIONS=false
```

This keeps the service's current scaling, variables and secrets, and the next release sets them all again. Don't send traffic back to an old revision instead: revisions deployed by a pushed tag have `RUN_MIGRATIONS=true`, so once the database has a newer migration, their new instances fail to start.

Production uses the `oh` database on `production-cdss-web-apps-1`, which sections and seating share, as `oh-app@production-cdss-web-apps.iam`. That account can create tables in the database's `public` schema, and owns the tables it creates through migrations.

The migrations can't build a database from empty: the first one changes tables that already exist. A new database gets its tables from `flask initdb`, which creates them from the models and marks the database as having every migration. Run it once, before the first deploy, as `oh-app` so that it owns the tables, for example with a Cloud Run job using the released image, the service's account and its variables and secrets: `gcloud run jobs create oh-initdb --image=<image> --service-account=oh-app@production-cdss-web-apps.iam.gserviceaccount.com --command=flask --args=initdb ...`, then `gcloud run jobs execute oh-initdb --wait`, then delete the job.

### One-time setup

The workflow can't grant itself access, so these were done once, by hand. Production doesn't deploy, or can't be opened, without any one of them. seating and sections have the same setup under their own names. Redo a step only for a new project, account, secret or service.

1. **GitHub sends the repository's immutable subject.** Google Cloud only lets the deployer be used by `repo:berkeley-cdss@54645544/oh-queue@1348776886:environment:production`, which names the org and repository by ID, so a repository later created under the same name can't use it. GitHub sends that form only once this repository setting is on; otherwise it sends `repo:berkeley-cdss/oh-queue:...`, and the first `gcloud` command fails with `iam.serviceAccounts.getAccessToken` denied.

   ```
   gh api -X PUT repos/berkeley-cdss/oh-queue/actions/oidc/customization/sub -F use_default=true -F use_immutable_subject=true
   ```
2. **Only the `production` environment can sign in as the deployer.**

   ```
   gcloud iam service-accounts add-iam-policy-binding oh-gh-actions-deployer@production-cdss-web-apps.iam.gserviceaccount.com --project=production-cdss-web-apps --role=roles/iam.workloadIdentityUser --member=principal://iam.googleapis.com/projects/272077945922/locations/global/workloadIdentityPools/github/subject/repo:berkeley-cdss@54645544/oh-queue@1348776886:environment:production
   ```
3. **The deployer can deploy the service as `oh-app`.**

   ```
   gcloud projects add-iam-policy-binding production-cdss-web-apps --member=serviceAccount:oh-gh-actions-deployer@production-cdss-web-apps.iam.gserviceaccount.com --role=roles/run.developer --condition=None
   gcloud iam service-accounts add-iam-policy-binding oh-app@production-cdss-web-apps.iam.gserviceaccount.com --project=production-cdss-web-apps --member=serviceAccount:oh-gh-actions-deployer@production-cdss-web-apps.iam.gserviceaccount.com --role=roles/iam.serviceAccountUser
   ```
4. **`oh-app` can reach the database and read its secrets.** Without a secret, the deploy fails with "Permission denied on secret". Grant each new secret the workflow adds to `secrets` the same way.

   ```
   for role in roles/cloudsql.client roles/cloudsql.instanceUser; do
     gcloud projects add-iam-policy-binding production-cdss-web-apps --member=serviceAccount:oh-app@production-cdss-web-apps.iam.gserviceaccount.com --role=$role --condition=None
   done
   for secret in oh-canvas-client-id oh-canvas-client-secret oh-secret-key; do
     gcloud secrets add-iam-policy-binding $secret --project=production-cdss-web-apps --member=serviceAccount:oh-app@production-cdss-web-apps.iam.gserviceaccount.com --role=roles/secretmanager.secretAccessor
   done
   ```
5. **Anyone can open the service.** The first deploy creates the `oh` service private, so every visitor gets 403 until this is run, after that deploy:

   ```
   gcloud run services add-iam-policy-binding oh --region=us-west1 --project=production-cdss-web-apps --member=allUsers --role=roles/run.invoker
   ```

### Production scaling

The workflow's `flags` set production's scaling. Change them there, not in the Cloud Run console, because each deploy applies them again. Removing a flag doesn't reset it, because Cloud Run keeps settings a deploy doesn't mention. To undo one, set its new value (say `--min-instances=0`).

- **Min instances 1:** one instance stays warm, so nobody waits for a cold start.
- **Concurrency 8:** the image runs one gunicorn worker with 8 threads, so an instance handles 8 requests at a time. More would queue inside the instance instead of making Cloud Run start another one.
- **Max instances 10:** each instance holds up to 9 database connections, so the queue uses at most 90: one per thread for its request, plus one for session cleanup, which opens a second connection so its commits leave the request's session alone. `config.py` caps each worker's pool at that (`pool_size` is `GUNICORN_THREADS`, `max_overflow` 1), so more threads, or more `WEB_CONCURRENCY` workers, raise it. `production-cdss-web-apps-1` allows 200 (`max_connections`), shared with sections (up to 80) and seating. While a deploy shifts traffic, the old revision's instances keep their connections, so a deploy during a rush can briefly need twice as many. Avoid releasing during office hours.

## Running tests

With the packages installed as above:

```
pytest
flake8
```

The tests set their own settings and database, so they don't need a `.env` or Node. For the frontend:

```
yarn typecheck
yarn lint
yarn test
yarn build
```

`yarn test` runs the frontend's unit tests (`src/*.test.ts`) with Vitest.

The end to end tests use a course in headless Chrome, as staff and as students: they open its pages, request and resolve tickets, work in groups, chat, change settings, and check how often the page polls and redraws. They need Chrome and the build, so `pytest` leaves them out:

```
yarn build
pytest tests/e2e
```

The accessibility audit checks every page against WCAG 2.1 AA with axe-core, also in headless Chrome: `pytest tests/a11y`, after `yarn build`. See [docs/a11y.md](docs/a11y.md).

CI runs all of these on every pull request, the server tests with coverage (`.github/workflows/test.yml`, `e2e.yml`, `a11y.yml`), along with flake8, a dependency audit, and CodeQL.
