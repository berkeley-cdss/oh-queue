# Database Migrations

The schema is managed with Flask-Migrate (Alembic); migrations live in `migrations/versions`. To change the schema, edit `oh_queue/models.py`, then from the repository root:

```
flask db migrate -m "describe the change"   # generates a migration; review and edit it
flask db upgrade                             # applies it to your local database
```

`flask db migrate` compares the models with your local database, so bring that up to date first (see [Your local database](#your-local-database)).

Commit the migration with the model change. A migration must work on Postgres, which every deployment uses, and on SQLite, which local databases use by default and the tests run migrations on. SQLite can't change most things about a column in place, so keep the `op.batch_alter_table` blocks that `flask db migrate` writes. SQLite also accepts things Postgres refuses, and CI has no Postgres, so [try the migration on Postgres](#trying-a-migration-on-postgres) before merging it.

Staging runs `flask db upgrade` whenever it starts, and so does production when it's deployed by a pushed tag (`RUN_MIGRATIONS=true`). A manual run of the production workflow, such as a rollback, doesn't (see the [README](../README.md#production)). PR previews never run migrations, because they share the staging database and a migration from an unmerged PR could make it unusable for staging.

## Your local database

The app doesn't migrate your local database for you. What to do depends on how it differs from the code:

- **You pulled a new migration.** Every page returns 503 and says to run `flask db upgrade`. Run it: it applies each migration you're missing, in order, and keeps your data. To be able to go back, stop the server and copy the file first (`cp app.db app.db.bak-before-upgrade`; git ignores it).
- **You're leaving a branch that adds a migration.** Run `flask db downgrade` *before* you switch, once for each migration the branch adds, since only that branch has the code to undo them. This drops the columns and tables the branch added, with what's in them.
- **You already left it.** The app still runs, and only logs "The database is at migration …, which this version doesn't have", but `flask db upgrade` and `resetdb` fail with "Can't locate revision". Switch back and downgrade, or [start over](#starting-over).
- **Someone else's migration was merged before yours.** Once you merge main into your branch, both follow the same migration, and `flask db upgrade` fails with "Multiple head revisions". Run `flask db downgrade` to undo yours *before* merging main. Then merge, set your migration's `down_revision` to main's latest, and run `flask db upgrade`. If you change `down_revision` without downgrading, your database already counts as having your migration and everything before it, so `flask db upgrade` silently skips main's.

Don't use `python manage.py initdb` to update a database. It creates missing tables but doesn't change existing ones, then marks the database as having every migration. The 503 goes away, but pages fail on the missing columns, and `flask db upgrade` has nothing left to do. If you've done this, start over.

### Starting over

If you don't need what's in the database, or upgrading fails (a migration that fails partway on SQLite can leave some of its changes behind), make a new one. This deletes everything in it. Stop the server, then:

```
rm app.db
python manage.py initdb
python manage.py seed_data
```

A new database needs `initdb`, not `flask db upgrade`: the migrations can't build one from empty. For a local Postgres database, drop it and create it again instead of removing `app.db`. `python manage.py resetdb` also starts over, without removing the file, but it only drops tables the current code has, and fails if the database has a migration the code doesn't.

### Trying a migration on Postgres

With Postgres running locally, make a database as it is on `main`, then migrate it from your branch. Set `DATABASE_URL` in the shell, which takes precedence over `.env`:

```
createdb oh_queue_migration
export DATABASE_URL=postgresql+pg8000://<your Postgres user>@localhost/oh_queue_migration
git switch main && git pull
python manage.py initdb
python manage.py seed_data
git switch <your branch>
flask db upgrade
flask db downgrade
flask db upgrade
```

Then `python manage.py run_server` runs the app on it. When you're done, `unset DATABASE_URL` goes back to your usual database, and `dropdb oh_queue_migration` deletes this one.

## Migrations and PR Previews

As in sections, the app checks that the database's migration matches the code's latest migration (`oh_queue/schema_check.py`). While the database is behind the code, every page, API call and `/health` returns 503, rather than failing on the first query that uses a missing column. The check is repeated at most once a minute.

Outside previews, a database that is *ahead* of the code is only logged as a warning, and the app keeps serving. That's the old version during a deploy, after the new version has migrated but before traffic moves to it, or after a new version fails to start. Migrations should keep the previous version working (add columns before code uses them, and remove them only once no deployed code does).

This means **a PR that adds a migration can't be tried on its preview.** The preview shares the staging database, which only gets the migration when the PR is merged and staging deploys, so the preview shows "This is a preview of PR #N, which adds a database migration… Merge the PR to see its changes on staging." Test such a PR locally (see [Trying a migration on Postgres](#trying-a-migration-on-postgres)), then merge it and check staging.

The reverse also happens: after another PR with a migration is merged, staging's database is ahead of a preview whose branch doesn't have that migration. The preview then says to merge main into the PR's branch, which redeploys the preview with the migration.
