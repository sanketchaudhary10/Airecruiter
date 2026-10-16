"""Typed responses for database-backed resume endpoints."""
from datetime import datetime
from uuid import UUID
from .models import Model, ResumeRecord


class SavedCandidate(Model):
    id: UUID
    full_name: str | None
    email_normalized: str
    phone: str | None
    location: str | None
    created_at: datetime


class SavedResume(Model):
    id: UUID
    candidate_id: UUID
    file_sha256: str
    original_filename: str
    document: ResumeRecord
    created_at: datetime


class DatabaseUploadResponse(Model):
    created: bool
    resume: SavedResume
