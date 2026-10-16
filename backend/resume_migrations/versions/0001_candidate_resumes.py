"""Store candidate identities and complete resume JSON, independently of jobs.

Initial migration is unapplied in the configured Supabase project. If another
environment already applied it, use a follow-up migration for permission changes.
"""
from alembic import op

revision = '0001_candidate_resumes'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
CREATE TABLE candidates (
    id UUID PRIMARY KEY,
    full_name TEXT,
    email_normalized TEXT NOT NULL UNIQUE,
    phone TEXT,
    location TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT candidates_email_normalized CHECK (
        email_normalized = lower(btrim(email_normalized)) AND position('@' in email_normalized) > 1)
);
CREATE TABLE resumes (
    id UUID PRIMARY KEY,
    candidate_id UUID NOT NULL REFERENCES candidates(id) ON DELETE RESTRICT,
    file_sha256 TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    document JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT resumes_candidate_file_unique UNIQUE (candidate_id, file_sha256),
    CONSTRAINT resumes_valid_hash CHECK (file_sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT resumes_document_object CHECK (jsonb_typeof(document) = 'object')
);
CREATE INDEX ix_resumes_candidate_id ON resumes(candidate_id);
ALTER TABLE candidates ENABLE ROW LEVEL SECURITY;
ALTER TABLE resumes ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE candidates, resumes, resume_alembic_version FROM PUBLIC;
DO $$
DECLARE client_role TEXT;
BEGIN
    FOREACH client_role IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = client_role) THEN
            EXECUTE format('REVOKE ALL ON TABLE candidates, resumes, resume_alembic_version FROM %I', client_role);
        END IF;
    END LOOP;
END;
$$;
""")


def downgrade():
    op.drop_table('resumes')
    op.drop_table('candidates')
