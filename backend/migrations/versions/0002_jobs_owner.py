"""Prepare nullable, provider-neutral recruiter ownership without assigning legacy data.

This is a schema preparation step, not application-level data isolation.
"""
from alembic import op


revision = "0002_jobs_owner"
down_revision = "0001_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
ALTER TABLE jobs ADD COLUMN owner_id UUID;
CREATE INDEX ix_jobs_owner_id ON jobs (owner_id);
""")


def downgrade() -> None:
    # Never silently discard an assigned owner, even if there are no other changes.
    # The lock keeps the guard and column removal atomic against concurrent writes.
    op.execute("""
LOCK TABLE jobs IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM jobs WHERE owner_id IS NOT NULL) THEN
        RAISE EXCEPTION 'Cannot downgrade jobs ownership: assigned owners exist. Preserve ownership before rollback.';
    END IF;
END;
$$;
DROP INDEX ix_jobs_owner_id;
ALTER TABLE jobs DROP COLUMN owner_id;
""")
