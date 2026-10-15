"""Baseline the existing Job 1 jobs schema without changing its contract."""

from alembic import op


revision = "0001_jobs"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE jobs (
    id UUID PRIMARY KEY,
    title TEXT,
    skillset JSONB NOT NULL,
    requirements JSONB NOT NULL,
    company TEXT,
    location TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    linkedin_post TEXT NOT NULL,
    raw_input JSONB NOT NULL,
    s3_key TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT jobs_title_not_blank
        CHECK (title IS NULL OR length(btrim(title)) > 0),
    CONSTRAINT jobs_company_not_blank
        CHECK (company IS NULL OR length(btrim(company)) > 0),
    CONSTRAINT jobs_location_not_blank
        CHECK (location IS NULL OR length(btrim(location)) > 0),
    CONSTRAINT jobs_skillset_object
        CHECK (jsonb_typeof(skillset) = 'object'),
    CONSTRAINT jobs_requirements_object
        CHECK (jsonb_typeof(requirements) = 'object'),
    CONSTRAINT jobs_metadata_object
        CHECK (jsonb_typeof(metadata) = 'object'),
    CONSTRAINT jobs_raw_input_object
        CHECK (jsonb_typeof(raw_input) = 'object'),
    CONSTRAINT jobs_linkedin_post_not_blank
        CHECK (length(btrim(linkedin_post)) > 0),
    CONSTRAINT jobs_s3_key_not_blank
        CHECK (s3_key IS NULL OR length(btrim(s3_key)) > 0)
);
""")


def downgrade() -> None:
    op.drop_table("jobs")
