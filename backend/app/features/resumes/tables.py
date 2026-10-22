"""Candidate identities and immutable parsed resume versions."""
from sqlalchemy import Column, Table, Text, DateTime, ForeignKey, ForeignKeyConstraint, UniqueConstraint, CheckConstraint, Index, MetaData, text
from sqlalchemy.dialects.postgresql import UUID, JSONB
metadata = MetaData()

candidates = Table(
    'candidates', metadata,
    Column('id', UUID(as_uuid=True), primary_key=True),
    Column('owner_id', UUID(as_uuid=True), nullable=True),
    Column('full_name', Text),
    Column('email_normalized', Text, nullable=False),
    Column('phone', Text),
    Column('location', Text),
    Column('created_at', DateTime(timezone=True), nullable=False, server_default=text('CURRENT_TIMESTAMP')),
    UniqueConstraint('owner_id', 'email_normalized', name='candidates_owner_email_unique'),
    UniqueConstraint('owner_id', 'id', name='candidates_owner_id_unique'),
    Index('candidates_legacy_email_unique', 'email_normalized', unique=True,
          postgresql_where=text('owner_id IS NULL')),
    CheckConstraint("email_normalized = lower(btrim(email_normalized)) AND position('@' in email_normalized) > 1", name='candidates_email_normalized'),
)

resumes = Table(
    'resumes', metadata,
    Column('id', UUID(as_uuid=True), primary_key=True),
    Column('owner_id', UUID(as_uuid=True), nullable=True, index=True),
    Column('candidate_id', UUID(as_uuid=True), ForeignKey('candidates.id', ondelete='RESTRICT'), nullable=False, index=True),
    Column('file_sha256', Text, nullable=False),
    Column('original_filename', Text, nullable=False),
    Column('document', JSONB, nullable=False),
    Column('created_at', DateTime(timezone=True), nullable=False, server_default=text('CURRENT_TIMESTAMP')),
    UniqueConstraint('candidate_id', 'file_sha256', name='resumes_candidate_file_unique'),
    ForeignKeyConstraint(['owner_id', 'candidate_id'], ['candidates.owner_id', 'candidates.id'],
                         name='fk_resumes_owner_candidate', match='SIMPLE', ondelete='RESTRICT'),
    CheckConstraint("file_sha256 ~ '^[0-9a-f]{64}$'", name='resumes_valid_hash'),
    CheckConstraint("jsonb_typeof(document) = 'object'", name='resumes_document_object'),
)
