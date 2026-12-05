# Migrations

Alembic migrations for the app's database live in `versions/`. See [docs/migrations.md](../docs/migrations.md) for how to make, review and deploy one.

The history starts at `7857a34ef101` (March 2020), which revises nothing. Migrations from before the queue served every course from one database are in the git history, not this folder: no database runs them, since new databases are made by `python manage.py initdb`, which creates the tables from the models and stamps them at the latest migration.
