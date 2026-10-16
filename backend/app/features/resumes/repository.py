"""PostgreSQL persistence; no Supabase API key or paid AI calls required."""
import re
from uuid import uuid4
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from .tables import candidates, resumes


class ResumeDatabaseUnavailable(Exception):
    pass


def candidate_email(record, supplied=None):
    emails = {email.strip().lower() for email in record.candidate.contact.emails}
    if supplied is not None:
        email = supplied.strip().lower()
    elif len(emails) == 1:
        email = emails.pop()
    else:
        raise ValueError('Provide candidate_email when the resume has no email or multiple emails.')
    if len(email) > 254 or not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email):
        raise ValueError('Provide a valid candidate_email.')
    return email


class PostgresResumeRepository:
    def __init__(self, sessions):
        self.sessions = sessions

    def save(self, record, email):
        """One transaction; unique constraints also handle concurrent retries.

        Candidate details are the initial profile, not an automatic overwrite.
        Each document preserves the contact/details extracted from that version.
        """
        # Persist the parser's complete schema, including evidence and diagnostics.
        # The compact UI export is intentionally not used for database storage.
        document = record.model_dump(mode='json')
        try:
            with self.sessions() as session, session.begin():
                candidate_id = session.scalar(insert(candidates).values(
                    id=uuid4(), full_name=record.candidate.full_name,
                    email_normalized=email,
                    phone=next(iter(record.candidate.contact.phones), None),
                    location=record.candidate.location,
                ).on_conflict_do_nothing(index_elements=['email_normalized']).returning(candidates.c.id))
                if candidate_id is None:
                    candidate_id = session.scalar(select(candidates.c.id).where(candidates.c.email_normalized == email))
                row = session.execute(insert(resumes).values(
                    id=uuid4(), candidate_id=candidate_id, file_sha256=record.source.sha256,
                    original_filename=record.source.filename, document=document,
                ).on_conflict_do_nothing(constraint='resumes_candidate_file_unique').returning(resumes)).mappings().one_or_none()
                created = row is not None
                if row is None:
                    row = session.execute(select(resumes).where(
                        resumes.c.candidate_id == candidate_id,
                        resumes.c.file_sha256 == record.source.sha256,
                    )).mappings().one()
                result = dict(row)
            return result, created
        except SQLAlchemyError:
            raise ResumeDatabaseUnavailable('Resume database is unavailable.') from None

    def get_resume(self, resume_id):
        try:
            with self.sessions() as session:
                row = session.execute(select(resumes).where(resumes.c.id == resume_id)).mappings().one_or_none()
                return dict(row) if row else None
        except SQLAlchemyError:
            raise ResumeDatabaseUnavailable('Resume database is unavailable.') from None

    def get_candidate(self, candidate_id):
        try:
            with self.sessions() as session:
                row = session.execute(select(candidates).where(candidates.c.id == candidate_id)).mappings().one_or_none()
                return dict(row) if row else None
        except SQLAlchemyError:
            raise ResumeDatabaseUnavailable('Resume database is unavailable.') from None
