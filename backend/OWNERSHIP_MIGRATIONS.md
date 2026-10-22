# Recruiter ownership: schema and application rollout

This branch adds `0002_jobs_owner` after `0001_jobs`, and
`0002_resume_owners` after `0001_candidate_resumes`. The two migration streams
and their version tables remain independent. Existing baselines are unchanged.

All three tables gain nullable `owner_id UUID` columns with no default or
automatic assignment. Existing records, IDs, documents and timestamps remain
unchanged; NULL means **ownership not established**, not shared/public ownership.
The UUIDs deliberately have no foreign key to Supabase `auth.users`, so these
migrations also run on ordinary PostgreSQL. No RLS or grants are changed.

Candidate email uniqueness becomes `(owner_id, email_normalized)`. A partial
unique index on email for NULL owners preserves uniqueness within the legacy
unassigned namespace. `(owner_id, id)` supports the resume composite foreign key.
The existing `(candidate_id, file_sha256)` resume deduplication constraint stays:
different recruiters now have different candidate rows even for the same email.

An assigned resume must reference a candidate with the same non-NULL owner.
The original `candidate_id` foreign key stays for unassigned legacy resumes.
The composite FK uses MATCH SIMPLE: NULL-owner rows are deliberately exempt
from ownership matching, so an unassigned resume can still reference an assigned
candidate during phased backfill. This is transitional, not full isolation.
API repositories now require a verified recruiter UUID and filter every lookup
by owner; NULL-owner records are inaccessible. A reviewed backfill and eventual
NOT NULL constraints close the transitional database case.

FastAPI uses the existing verified JWT subject through `CurrentRecruiter.id`.
Repositories are request-scoped and bound to that UUID, with no unscoped lookup
fallback. New jobs/candidates/resumes are assigned that owner server-side.
Candidate conflict handling uses `(owner_id, email_normalized)`; exact resume
retries remain idempotent within the owned candidate. API paths, response bodies,
and status codes are preserved; inaccessible records return the ordinary 404.

All HTTP resume operations use `RESUME_DATA_DIR/<owner_uuid>/` for JSON,
originals, history and locks. Old files at the unscoped root are neither moved
nor exposed. Content-derived parser IDs/checksums remain unchanged, but their
file collections and deduplication are independent per recruiter. CLI parsing
remains trusted local tooling, outside the HTTP authentication boundary.

## Required decisions before applying

- Approve a record-to-recruiter backfill mapping, how ambiguous records will be
  handled, and how previously shared candidate records/files will be separated.
  Do not infer recruiter identity from a candidate email, company, or current login.
- Coordinate the ownership application changes with both schema revisions.
  The old application cannot use the owner-scoped candidate conflict target;
  the new application requires the added owner columns/constraints. Pause
  affected traffic during the coordinated migration/application cutover.
- Confirm the nullable preparation phase and provider-neutral UUIDs are acceptable;
  choose any identity registry/FK and account-deletion policy separately.
- Approve a maintenance window/locking budget and backups. Both upgrades and
  downgrades use transactional PostgreSQL DDL and may block concurrent writes.
  Do not independently deploy this schema to a running unscoped backend.
- Verify each target matches the baseline, including the existing
  `candidates_email_normalized_key` constraint name. Unknown or manually modified
  schemas must be reconciled separately; do not stamp an incompatible schema.

Downgrades refuse if any owner is assigned, rather than discarding owner IDs or
deleting/merging candidates to restore global uniqueness. A downgrade with only
unassigned legacy rows preserves those rows. Operational rollback after backfill
requires a separately reviewed plan; never simply clear owner IDs to bypass it.

## Validation

Offline SQL/graph tests require no PostgreSQL or credentials. New integration
tests explicitly apply the new heads only inside disposable localhost databases
created by the existing fixture. Business integration tests now target both
ownership migration heads; only migration-preservation tests start at baselines.
Alice/Bob API tests use generated ES256 tokens and mocked JWKS, real scoped local
files, and real repository statements against an in-memory SQLite compatibility
schema. SQLite tests verify query/API behavior, not PostgreSQL migration semantics;
the latter require PostgreSQL binaries and the dedicated integration tests.

From `backend/`, preview only the follow-up SQL without connecting:

```powershell
python -m alembic upgrade 0001_jobs:head --sql
python -m alembic -c resume-alembic.ini upgrade 0001_candidate_resumes:head --sql
```

No migration has been applied to the application database or Supabase as part of
this work. Shared-database rollout needs explicit approval and the coordinated
application changes above.
