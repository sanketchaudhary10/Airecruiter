# Supabase authentication implementation

Implemented on the existing `auth-layer` branch. The branch was verified before
editing and remained checked out throughout. No branches, commits, pushes,
deployments, paid-service configuration, schema migrations, or RLS changes were made.

## Behavior

- Reusable `get_current_recruiter` dependency returns a verified UUID and optional email.
- ES256-only verification uses the configured Supabase project's public JWKS,
  validates issuer/audience/expiration/subject, and rejects anonymous users,
  API/service credentials, legacy HS256, unsigned and tampered tokens.
- JWKS sets have a five-minute cache, five-second HTTP timeout and the library's
  refresh cooldown for unknown keys. Key-service failures fail closed.
- Recruitment operations in both FastAPI entry points require authentication.
  The main backend adds `GET /auth/me`.
- Public health, documentation, schema and static upload pages stay accessible.
  The local upload page sends a user access token for uploads and lists.
- CORS uses the existing `.env` settings loader and explicit allowed origins.
  Preflight requests work without credentials; bearer headers are supported.
- Shared `RESUME_API_TOKEN` authentication is removed.
- Existing data payloads, parsing, persistence and database permissions are unchanged.

## Changed files

Paths below are relative to `backend/`.

| File | Change |
| --- | --- |
| `app/core/auth.py` | Added recruiter identity and ES256/JWKS verification |
| `app/core/cors.py` | Added shared CORS setup |
| `app/core/config.py` | Added validated auth and CORS settings |
| `app/features/auth/__init__.py` | Added auth feature package |
| `app/features/auth/router.py` | Added `/auth/me` |
| `app/main.py` | Integrated auth router and CORS |
| `app/features/jobs/router.py` | Protected job APIs |
| `app/features/resumes/api.py` | Protected resume APIs in both entry points |
| `app/features/resumes/database_api.py` | Replaced shared token with recruiter auth |
| `app/features/resumes/database_settings.py` | Deleted obsolete shared-token settings |
| `app/features/resumes/upload.html` | Added bearer-token support to existing UI |
| `pyproject.toml` | Added `PyJWT[crypto]>=2.15.1,<3` |
| `.env.example` | Documented new settings; preserved unrelated pre-existing edits |
| `README.md` | Documented configuration, public routes and limits |
| `resume_migrations/NOTES.txt` | Updated authentication documentation only |
| `tests/auth/conftest.py` | Generated synthetic keys/tokens and mocked JWKS HTTP |
| `tests/auth/test_auth.py` | Added token, route coverage, cache and key-failure tests |
| `tests/auth/test_cors.py` | Added origin, preflight and configuration tests |
| `tests/auth_helpers.py` | Added explicit recruiter override for business tests |
| `tests/conftest.py` | Isolated auth settings/cache and blocked live JWKS HTTP |
| `tests/jobs/test_routes.py` | Updated authenticated business test setup |
| `tests/jobs/test_database.py` | Updated authenticated business test setup |
| `tests/jobs/test_ai_provider.py` | Updated authenticated business test setup |
| `tests/resumes/test_database_api.py` | Updated auth setup; obsolete shared-token test replaced by auth-suite coverage |
| `tests/resumes/test_resume_parser.py` | Updated authenticated business test setup |
| `tests/resumes/test_service_contract.py` | Updated authenticated business test setup |
| `tests/resumes/test_shared_api.py` | Updated authenticated business test setup |
| `tests/integration/test_candidate_resumes.py` | Updated auth setup; removed shared credentials |
| `tests/integration/test_jobs_ai_adapter.py` | Updated authenticated business test setup |
| `tests/integration/test_jobs_database_guards.py` | Updated authenticated business test setup |
| `tests/integration/test_jobs_persistence.py` | Updated authenticated business test setup |
| `AUTH_LAYER_REPORT.md` | Added this implementation handoff |

## Validation

Baseline: **256 passed, 35 skipped, 1 warning**.

Final regression command, from `backend/`:

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q --tb=short
```

Result: **354 passed, 35 skipped, 1 warning**. The 99 new auth/CORS cases use
mocked credentials/keys and real signature verification. One obsolete shared-token
test was removed; missing/invalid authentication is covered in the new suite.

All 35 skips require local PostgreSQL binaries. The warning is the pre-existing
Starlette TestClient/httpx deprecation. `git diff --check` passed. No live Supabase,
paid AI, or application-database requests were made by the tests.

`AGENTS.md` and `POC_ARCHITECTURE.md` were absent from this checkout, `sanket`,
and the available Git history. The copies in
`C:/Sanket/Projects/AI-recruiter/airecruiter/` were read; the user's explicit
Supabase/auth assignment takes precedence over their earlier workstream scope.

## Outstanding dependencies

1. Set `SUPABASE_URL` and `CORS_ALLOWED_ORIGINS` in the existing `backend/.env`
   or runtime environment. `SUPABASE_JWT_AUDIENCE` defaults to `authenticated`.
   The existing local `.env` had database settings only and was not modified.
2. Confirm the Supabase project issues ES256 tokens and exposes the corresponding
   public JWKS. No HS256 fallback is provided and no project configuration was changed.
3. Frontend signup, verification callback, login, password reset and refresh-token
   handling remain separate. Complete email/redirect configuration separately;
   no email provider or paid service was configured here.
4. Install/provide local PostgreSQL binaries via `PG_BIN_DIR` to execute the 35
   skipped disposable-database integration tests.
5. Recruiter record ownership, scoped queries and private file isolation remain
   outside this change. Authentication alone does not isolate recruiter records.
6. A credential-like value already existed in `.env.example` before this work.
   It was not reproduced here; remove it from the example and rotate it before
   sharing or committing that file. The unrelated existing edits were preserved.

JWT verification is local after key retrieval. Logout does not invalidate an
already-issued access token before its expiration; live session-revocation checks
are outside this layer.
