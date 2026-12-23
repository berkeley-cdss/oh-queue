# Operations

How the Google Cloud projects behind the queue are set up, and where to look when something goes wrong. For how the app is built, released, rolled back and scaled, see [Deployment](../README.md#deployment).

|  | Production | Staging | PR previews |
| --- | --- | --- | --- |
| Google Cloud project | `production-cdss-web-apps` | `staging-cdss-web-apps` | `staging-cdss-web-apps` |
| Cloud Run service (`us-west1`) | `oh` | `oh-staging` | `preview-oh-pr-<number>` |
| Deployed by | `deploy-production.yml`, from a `v*` tag | Cloud Build, from each commit on `main` | `pr-staging.yml`, from each push to a PR |
| Settings kept in | the workflow | the Cloud Run service | the workflow |
| Cloud SQL instance | `production-cdss-web-apps-1` | `staging-cdss-web-apps-2` | staging's |
| Runs migrations | when deployed by a pushed tag | yes | never |
| Canvas | bCourses | bCourses | bCourses' test site (`ucberkeley.test.instructure.com`) |

seating and sections use the same two projects and the same two Cloud SQL instances, each with its own database, service accounts and secrets. The queue's database is `oh` on both instances.

## Running it

### Logs

Cloud Run sends the app's output and a line for each request to [Cloud Logging](https://console.cloud.google.com/run/detail/us-west1/oh/observability/logs?project=production-cdss-web-apps), which keeps them for 30 days. To see the last day's crashes and 5xx responses:

```
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="oh" AND severity>=ERROR' --project=production-cdss-web-apps --freshness=1d
```

The app's own warnings have no severity in Cloud Logging, so search for their text instead. Each use of an API key, and each refused one, is logged under `oh_queue.api_keys` (see [api.md](api.md)).

For staging, use its project and service in the same command.

### Errors

The server reports unexpected errors to [Sentry](https://sentry.io), in the `oh` project, from production, staging and PR previews. Each is tagged with its environment (`production`, `staging` or `preview`) and its release: the tag in production, the PR's commit in a preview, and the Cloud Run revision on staging. Every error is sent, and 1 request in 5 is traced for performance (`oh_queue/sentry.py`). Reports leave out variables, submitted forms, query strings, log lines and the addresses of requests to other services, and email addresses and database rows are cut from error messages, as any of them can hold access tokens or students' details. To reproduce an error, start from its traceback and look for the request in [the logs](#logs). The queue page's polls aren't traced. Errors in the browser aren't reported.

A deployment only reports if `SENTRY_DSN` is set. The production and preview workflows take it from the repository's `SENTRY_DSN` [Actions variable](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-variables), and on staging it's set on the service ([Staging](#staging)). Only production sets `SENTRY_ENVIRONMENT`, since all three run with `ENV=prod`; without it, errors are tagged `staging`. It isn't a secret: it only lets someone send reports, not read them.

### Alerts

There are none. If the site is down, look at the logs above and at `/health`: a 503 with a message about migrations means the database doesn't have a migration the code needs (see [migrations.md](migrations.md)). If a release caused it, roll back (see [Production](../README.md#production)).

### Backups

Cloud SQL backs up the production instance every day at 14:00 UTC and keeps the last 7 backups. It can also recover the instance as it was at any moment in the last 7 days (point-in-time recovery). Both are on [the instance's Backups page](https://console.cloud.google.com/sql/instances/production-cdss-web-apps-1/backups?project=production-cdss-web-apps). Staging has the daily backups, but not point-in-time recovery.

**Don't restore a backup over the production instance.** That puts back every database on it, so seating and sections would lose everything since the backup too. Clone the instance as it was at a time (in UTC) before the problem:

```
gcloud sql instances clone production-cdss-web-apps-1 oh-restore --project=production-cdss-web-apps --point-in-time=2026-01-31T17:00:00Z
```

Then copy what's needed from the clone's `oh` database into the real one, and delete the clone, which costs as much as the real instance while it exists. See Google's guides to [point-in-time recovery](https://cloud.google.com/sql/docs/postgres/backup-recovery/pitr) and to [exporting and importing](https://cloud.google.com/sql/docs/postgres/import-export).

### Secrets

These are in [Secret Manager](https://console.cloud.google.com/security/secret-manager?project=production-cdss-web-apps). They aren't changed on a schedule, only when one may have leaked or stops working. There's no database password: the app signs in to Cloud SQL as its service account.

| Secret | What it is | To change it |
| --- | --- | --- |
| `oh-canvas-client-id`, `oh-canvas-client-secret` | The bCourses developer key, which signs people in | A faculty or staff member emails bcourseshelp@berkeley.edu. Only faculty and staff should ask for changes to the key. |
| `oh-secret-key` | Flask's `SECRET_KEY` | Make a new random one. Nobody is signed out, since sign-ins are kept in the database. |

To put a new value in production:

1. Add it as a new version. `printf` leaves out the newline that `echo` would add to the secret, and `read -s` keeps the value out of your shell's history:

   ```
   read -rs VALUE
   printf %s "$VALUE" | gcloud secrets versions add oh-canvas-client-secret --project=production-cdss-web-apps --data-file=-
   ```
2. Deploy again, since running instances keep the value they started with: run the production workflow ("Run workflow") from the tag that's already deployed.
3. Check that you can sign in, then disable the old version in Secret Manager.

Staging and the previews have their own copies, with the same names, in `staging-cdss-web-apps`. If the developer key they use changes, add the new version there too, then deploy a new `oh-staging` revision (below) and push to any open PRs.

## Staging

The [Cloud Build trigger](https://console.cloud.google.com/cloud-build/triggers?project=staging-cdss-web-apps) for `oh-staging` runs on each push to `main`. It builds the `Dockerfile`, pushes the image to the `cloud-run-source-deploy` repository tagged with the commit SHA, and updates the service to use it. Nothing in this repository defines the trigger. Builds and their logs are in [Cloud Build's history](https://console.cloud.google.com/cloud-build/builds?project=staging-cdss-web-apps).

The trigger changes only the image. The service's variables, secrets and scaling were set by hand and carry over from one deploy to the next, so **a new variable or secret in `deploy-production.yml` or `pr-staging.yml` has to be added to staging separately**, before merging code that needs it:

```
gcloud run services update oh-staging --region=us-west1 --project=staging-cdss-web-apps --update-env-vars=NAME=value
```

For a secret, use `--update-secrets=NAME=<secret>:latest`, after letting `oh-app@staging-cdss-web-apps.iam.gserviceaccount.com` read it. To deploy a new revision without changing anything, such as to pick up a new version of a secret, use `--update-labels=redeployed=$(date +%s)`. To see the current settings:

```
gcloud run services describe oh-staging --region=us-west1 --project=staging-cdss-web-apps
```

Staging's variables are production's, except for `CLOUD_SQL_INSTANCE` and `DB_USER`, which name staging's instance and account, and `SENTRY_ENVIRONMENT` and `SENTRY_RELEASE`, which it doesn't have. `RUN_MIGRATIONS` is always `true`.

Staging's images are deleted after 14 days, except for the 15 newest of each app's `main` builds. The rule that keeps those matches the start of an image's full name, such as `oh-queue/oh-staging`, so a new app has to be added to it. A release copies its image from staging, so tag a commit while its image is still there. Production keeps its own copy of each release, for rollbacks. There, images older than 30 days are deleted, except for the 10 newest, so you can roll back through the last 10 releases, and to any others from the last 30 days.

To change either rule, pass `gcloud artifacts repositories set-cleanup-policies` a file with all of the repository's rules: it replaces them all, and drops any that are missing from the file.

## One-time setup

The production workflow can't grant itself access, so these were done once, by hand. Production doesn't deploy, or can't be used, without any one of them. seating and sections have the same setup under their own names. Redo a step only for a new project, account, secret or service.

The project, the Cloud SQL instance (with the `cloudsql.iam_authentication` flag on) and the `github` workload identity pool are shared with seating and sections, and aren't covered here.

1. **The service accounts.** The app runs as `oh-app`, and the workflow deploys as `oh-gh-actions-deployer`.

   ```
   gcloud iam service-accounts create oh-app --project=production-cdss-web-apps
   gcloud iam service-accounts create oh-gh-actions-deployer --project=production-cdss-web-apps
   ```
2. **The database, and `oh-app`'s user in it.**

   ```
   gcloud sql databases create oh --instance=production-cdss-web-apps-1 --project=production-cdss-web-apps
   gcloud sql users create oh-app@production-cdss-web-apps.iam --instance=production-cdss-web-apps-1 --project=production-cdss-web-apps --type=cloud_iam_service_account
   ```

   `oh-app` must be able to create tables. As `postgres`, in the `oh` database:

   ```
   GRANT USAGE, CREATE ON SCHEMA public TO "oh-app@production-cdss-web-apps.iam";
   ```

   Its tables come from `flask initdb`, run once before the first deploy (see [Production](../README.md#production)).
3. **The secrets.** Make `oh-canvas-client-id` and `oh-canvas-client-secret` the same way as this one, from the bCourses developer key (see [Secrets](#secrets)):

   ```
   python3 -c 'import secrets; print(secrets.token_hex(32), end="")' | gcloud secrets create oh-secret-key --project=production-cdss-web-apps --data-file=-
   ```
4. **The image repository.** The deployer writes to production's, and reads staging's to copy each release from it.

   ```
   gcloud artifacts repositories create oh --repository-format=docker --location=us-west1 --project=production-cdss-web-apps
   gcloud artifacts repositories add-iam-policy-binding oh --location=us-west1 --project=production-cdss-web-apps --member=serviceAccount:oh-gh-actions-deployer@production-cdss-web-apps.iam.gserviceaccount.com --role=roles/artifactregistry.writer
   gcloud artifacts repositories add-iam-policy-binding cloud-run-source-deploy --location=us-west1 --project=staging-cdss-web-apps --member=serviceAccount:oh-gh-actions-deployer@production-cdss-web-apps.iam.gserviceaccount.com --role=roles/artifactregistry.reader
   ```
5. **GitHub's `production` environment.** In the repository's settings, under Environments, it has required reviewers, who approve each deploy, and allows only tags matching `v*`.
6. **GitHub sends the repository's immutable subject.** Google Cloud only lets the deployer be used by `repo:berkeley-cdss@54645544/oh-queue@1348776886:environment:production`, which names the org and repository by ID, so a repository later created under the same name can't use it. GitHub sends that form only once this repository setting is on; otherwise it sends `repo:berkeley-cdss/oh-queue:...`, and the first `gcloud` command fails with `iam.serviceAccounts.getAccessToken` denied.

   ```
   gh api -X PUT repos/berkeley-cdss/oh-queue/actions/oidc/customization/sub -F use_default=true -F use_immutable_subject=true
   ```
7. **Only the `production` environment can sign in as the deployer.**

   ```
   gcloud iam service-accounts add-iam-policy-binding oh-gh-actions-deployer@production-cdss-web-apps.iam.gserviceaccount.com --project=production-cdss-web-apps --role=roles/iam.workloadIdentityUser --member=principal://iam.googleapis.com/projects/272077945922/locations/global/workloadIdentityPools/github/subject/repo:berkeley-cdss@54645544/oh-queue@1348776886:environment:production
   ```
8. **The deployer can deploy the service as `oh-app`.**

   ```
   gcloud projects add-iam-policy-binding production-cdss-web-apps --member=serviceAccount:oh-gh-actions-deployer@production-cdss-web-apps.iam.gserviceaccount.com --role=roles/run.developer --condition=None
   gcloud iam service-accounts add-iam-policy-binding oh-app@production-cdss-web-apps.iam.gserviceaccount.com --project=production-cdss-web-apps --member=serviceAccount:oh-gh-actions-deployer@production-cdss-web-apps.iam.gserviceaccount.com --role=roles/iam.serviceAccountUser
   ```
9. **`oh-app` can reach the database and read its secrets.** Without a secret, the deploy fails with "Permission denied on secret". Grant each new secret the workflow adds to `secrets` the same way.

   ```
   for role in roles/cloudsql.client roles/cloudsql.instanceUser; do
     gcloud projects add-iam-policy-binding production-cdss-web-apps --member=serviceAccount:oh-app@production-cdss-web-apps.iam.gserviceaccount.com --role=$role --condition=None
   done
   for secret in oh-canvas-client-id oh-canvas-client-secret oh-secret-key; do
     gcloud secrets add-iam-policy-binding $secret --project=production-cdss-web-apps --member=serviceAccount:oh-app@production-cdss-web-apps.iam.gserviceaccount.com --role=roles/secretmanager.secretAccessor
   done
   ```
10. **Anyone can open the service.** The first deploy creates the `oh` service private, so every visitor gets 403 until this is run, after that deploy:

    ```
    gcloud run services add-iam-policy-binding oh --region=us-west1 --project=production-cdss-web-apps --member=allUsers --role=roles/run.invoker
    ```
11. **The bCourses developer key accepts the site's address.** bCourses sends people back to `https://<site>/authorized/` after they sign in, and refuses to if the key doesn't list that address. Ask for it to be added when the site's address changes (see [Secrets](#secrets)).
