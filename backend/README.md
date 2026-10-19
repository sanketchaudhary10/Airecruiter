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

Configure database execution timeouts in the ignored `.env` (values are integer
milliseconds):

```dotenv
DATABASE_STATEMENT_TIMEOUT_MS=30000
DATABASE_LOCK_TIMEOUT_MS=5000
```

These defaults limit each statement to 30 seconds and each lock wait to 5 seconds.
Both accept integers from 1 through 2147483647; zero does not disable a timeout.
Normally keep the lock timeout below the statement timeout so lock waits fail
first. The engine reapplies transaction-local settings on every transaction;
they reset on commit/rollback rather than persisting on pooled sessions. The
configured direct PostgreSQL connection does not need startup options or server
configuration changes. Restart the backend after changing these values. Job
timeout failures return a sanitized 503 and the failed transaction is rolled back.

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

## Supabase authentication and CORS

Both `app.main:app` and the standalone `app.features.resumes.api:app` require
a Supabase user access token for recruitment operations. Configure these values
in the existing `backend/.env` (environment variables take precedence):

```dotenv
SUPABASE_URL=https://<project-ref>.supabase.co
SUPABASE_JWT_AUDIENCE=authenticated
CORS_ALLOWED_ORIGINS=["http://localhost:3000","https://<frontend>.vercel.app"]
```

The Supabase project must issue **ES256** tokens. FastAPI fetches only public
keys from the configured project's `/auth/v1/.well-known/jwks.json` endpoint;
HS256, unsigned tokens, anonymous users, and service/API credentials are rejected.
No Supabase service-role key, JWT signing secret, passwords, or refresh tokens
are needed by this backend. `RESUME_API_TOKEN` has been removed and is ignored.

Send `Authorization: Bearer <access_token>` to the API. `GET /auth/me` on the
shared backend returns `{"id": "<user-uuid>", "email": "<email>"}` from verified
claims without querying the application database. The reusable
`app.core.auth.get_current_recruiter` dependency provides that identity to routes.
Jobs, uploads, parsing, resume/candidate retrieval, lists, and diagnostics require
authentication, including the standalone resume API. Their payloads and storage
behavior are unchanged.

Public endpoints intentionally include `/docs`, `/openapi.json`, `/schema`,
`/api/v1/schema`, `/resumes/health`, and the static upload page (`/resumes/ui`
on the shared backend; `/` on standalone). Standalone `/health` is also public.
The shared backend retains FastAPI's public `/redoc` page. The static upload
page accepts a user access token in memory for uploads and listing; it does not
implement login or store the token in browser storage.

Missing/invalid credentials return 401 with `WWW-Authenticate: Bearer`;
registered-account restrictions return 403 for anonymous users. Missing auth
configuration or unavailable key verification returns 503, never open access.
JWKS sets are cached for five minutes with bounded network timeouts and key
rotation refresh. Unknown key IDs have the library's 30-second refresh cooldown.
Locally verified tokens remain usable until expiration even after logout;
immediate session revocation is not checked by this layer.

CORS permits explicit configured origins, Authorization/Content-Type headers,
and API methods, with unauthenticated browser preflight. Cookie credentials are
disabled. An empty origin list allows no cross-origin browser access. JSON lists
or comma-separated origins are supported; `RESUME_ALLOWED_ORIGINS` remains a
legacy alias when `CORS_ALLOWED_ORIGINS` is unset. CORS does not replace auth.

The future frontend uses Supabase for signup, email confirmation, login, password
reset and session refresh, then attaches its current access token to FastAPI
requests. Those frontend flows, project/email configuration, and recruiter record
ownership are separate work. This change does not isolate one recruiter's data
from another authenticated recruiter's data or change database schemas/RLS.

Authentication tests generate synthetic ES256 keys and mock the JWKS HTTP
transport. Existing business regression tests explicitly override the recruiter
dependency. No live Supabase account or credentials are used by either suite.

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
