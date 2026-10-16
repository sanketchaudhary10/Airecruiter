"""Candidate identities and immutable parsed resume versions."""
from sqlalchemy import Column, Table, Text, DateTime, ForeignKey, UniqueConstraint, CheckConstraint, MetaData, text
from sqlalchemy.dialects.postgresql import UUID, JSONB
metadata = MetaData()

candidates = Table(
    'candidates', metadata,
    Column('id', UUID(as_uuid=True), primary_key=True),
    Column('full_name', Text),
    Column('email_normalized', Text, nullable=False, unique=True),
    Column('phone', Text),
    Column('location', Text),
    Column('created_at', DateTime(timezone=True), nullable=False, server_default=text('CURRENT_TIMESTAMP')),
    CheckConstraint("email_normalized = lower(btrim(email_normalized)) AND position('@' in email_normalized) > 1", name='candidates_email_normalized'),
)

resumes = Table(
    'resumes', metadata,
    Column('id', UUID(as_uuid=True), primary_key=True),
    Column('candidate_id', UUID(as_uuid=True), ForeignKey('candidates.id', ondelete='RESTRICT'), nullable=False, index=True),
    Column('file_sha256', Text, nullable=False),
    Column('original_filename', Text, nullable=False),
    Column('document', JSONB, nullable=False),
    Column('created_at', DateTime(timezone=True), nullable=False, server_default=text('CURRENT_TIMESTAMP')),
    UniqueConstraint('candidate_id', 'file_sha256', name='resumes_candidate_file_unique'),
    CheckConstraint("file_sha256 ~ '^[0-9a-f]{64}$'", name='resumes_valid_hash'),
    CheckConstraint("jsonb_typeof(document) = 'object'", name='resumes_document_object'),
)
