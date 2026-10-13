# Backend Development

Run commands from `backend/` with the backend virtual environment active.

## PostgreSQL Configuration

Install project dependencies with `python -m pip install -e ".[dev]"`.
Copy the settings from `.env.example` into your local, ignored `.env` and
set `DATABASE_URL` to the team's PostgreSQL connection URL. PostgreSQL URLs
using `postgres://`, `postgresql://`, and `postgresql+psycopg://` are accepted.
Keep credentials out of version control. Provider-specific TLS settings can
be supplied as URL query parameters, for example `sslmode=require`.

The engine connects lazily; application startup does not run migrations.
Without a URL, persistence endpoints return 503, preserving prior behavior.
Sessions are per operation, transactions commit before returning saved jobs,
and connections are released on application shutdown. Blocking database work
runs in worker threads.

## Migrations

The Alembic baseline reproduces `migrations/001_create_jobs.sql` without
changing its columns, defaults, or constraints.

Inspect generated SQL without connecting to a database:

```powershell
python -m alembic upgrade head --sql
```

For a new, approved local database, confirm your `DATABASE_URL` points to that
database before explicitly running:

```powershell
python -m alembic upgrade head
```

If `jobs` was already created manually, do not run the baseline creation
migration over it. First verify that the complete existing schema exactly
matches `001_create_jobs.sql`. Only then mark that baseline as applied with
`python -m alembic stamp 0001_jobs`. Stamping does not verify or repair tables.
Schema differences require team approval; never stamp an incompatible schema.
Shared database migrations require explicit approval and a coordinated rollout.
Downgrading the baseline deletes `jobs` and its records.

## Endpoints

- `POST /save-jd-db`: existing `SaveJDRequest` to `SavedJobResponse`, status 201.
- `GET /jobs/{job_id}`: same `SavedJobResponse`; 404 for unknown UUIDs,
  422 for invalid UUIDs, 503 for unavailable storage, 500 for repository failures.

AI parsing and S3 integrations are unchanged.

## Tests

```powershell
python -B -m pytest -p no:cacheprovider
python -B -m pytest -p no:cacheprovider -m "not integration"
```

Integration tests require local PostgreSQL server binaries (`initdb`,
`pg_ctl`, `postgres`). They find binaries on PATH or in standard Windows
installations. For portable/custom installations:

```powershell
$env:PG_BIN_DIR = "C:\path\to\postgresql\bin"
python -B -m pytest -p no:cacheprovider -m integration
```

Tests initialize a temporary localhost-only cluster on a free port and create
an isolated database per test. They apply migrations only there, stop the
cluster afterward, and never use your application `DATABASE_URL` as a test
target. Tests skip integration coverage if binaries are unavailable; an
invalid explicitly configured `PG_BIN_DIR` fails instead of silently skipping.
