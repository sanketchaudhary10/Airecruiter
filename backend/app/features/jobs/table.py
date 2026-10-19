from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    MetaData,
    Table,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID


metadata = MetaData()

jobs = Table(
    "jobs",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("owner_id", UUID(as_uuid=True), nullable=True, index=True),
    Column("title", Text),
    Column("skillset", JSONB, nullable=False),
    Column("requirements", JSONB, nullable=False),
    Column("company", Text),
    Column("location", Text),
    Column("metadata", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("linkedin_post", Text, nullable=False),
    Column("raw_input", JSONB, nullable=False),
    Column("s3_key", Text),
    Column(
        "created_at",
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    ),
    CheckConstraint(
        "title IS NULL OR length(btrim(title)) > 0", name="jobs_title_not_blank"
    ),
    CheckConstraint(
        "company IS NULL OR length(btrim(company)) > 0", name="jobs_company_not_blank"
    ),
    CheckConstraint(
        "location IS NULL OR length(btrim(location)) > 0", name="jobs_location_not_blank"
    ),
    CheckConstraint("jsonb_typeof(skillset) = 'object'", name="jobs_skillset_object"),
    CheckConstraint(
        "jsonb_typeof(requirements) = 'object'", name="jobs_requirements_object"
    ),
    CheckConstraint("jsonb_typeof(metadata) = 'object'", name="jobs_metadata_object"),
    CheckConstraint("jsonb_typeof(raw_input) = 'object'", name="jobs_raw_input_object"),
    CheckConstraint("length(btrim(linkedin_post)) > 0", name="jobs_linkedin_post_not_blank"),
    CheckConstraint(
        "s3_key IS NULL OR length(btrim(s3_key)) > 0", name="jobs_s3_key_not_blank"
    ),
)
