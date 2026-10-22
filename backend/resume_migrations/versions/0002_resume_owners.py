"""Prepare candidate/resume ownership, retaining unassigned legacy records.

Nullable owners are temporary. The composite FK enforces ownership for assigned
resumes; the original candidate_id FK still protects unassigned legacy resumes.
No ownership is inferred, and no Supabase-specific tables or roles are required.
"""
from alembic import op


revision = "0002_resume_owners"
down_revision = "0001_candidate_resumes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
ALTER TABLE candidates ADD COLUMN owner_id UUID;
ALTER TABLE resumes ADD COLUMN owner_id UUID;

ALTER TABLE candidates ADD CONSTRAINT candidates_owner_email_unique
    UNIQUE (owner_id, email_normalized);
ALTER TABLE candidates ADD CONSTRAINT candidates_owner_id_unique
    UNIQUE (owner_id, id);
CREATE UNIQUE INDEX candidates_legacy_email_unique
    ON candidates (email_normalized) WHERE owner_id IS NULL;
ALTER TABLE candidates DROP CONSTRAINT candidates_email_normalized_key;

CREATE INDEX ix_resumes_owner_id ON resumes (owner_id);
ALTER TABLE resumes ADD CONSTRAINT fk_resumes_owner_candidate
    FOREIGN KEY (owner_id, candidate_id)
    REFERENCES candidates (owner_id, id) MATCH SIMPLE
    ON DELETE RESTRICT;
""")


def downgrade() -> None:
    # Do not lose ownership or merge/delete candidates to restore global uniqueness.
    # Lock both tables before the guard so concurrent assignments cannot be lost.
    op.execute("""
LOCK TABLE candidates, resumes IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM candidates WHERE owner_id IS NOT NULL)
       OR EXISTS (SELECT 1 FROM resumes WHERE owner_id IS NOT NULL) THEN
        RAISE EXCEPTION 'Cannot downgrade resume ownership: assigned owners exist. Preserve ownership before rollback.';
    END IF;
END;
$$;
ALTER TABLE candidates ADD CONSTRAINT candidates_email_normalized_key
    UNIQUE (email_normalized);
ALTER TABLE resumes DROP CONSTRAINT fk_resumes_owner_candidate;
DROP INDEX ix_resumes_owner_id;
ALTER TABLE resumes DROP COLUMN owner_id;
DROP INDEX candidates_legacy_email_unique;
ALTER TABLE candidates DROP CONSTRAINT candidates_owner_id_unique;
ALTER TABLE candidates DROP CONSTRAINT candidates_owner_email_unique;
ALTER TABLE candidates DROP COLUMN owner_id;
""")
