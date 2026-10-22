"""Execute the real repository queries on an isolated in-memory SQL backend.

SQLite is used only to test ownership predicates and API wiring without local
PostgreSQL binaries. Its small compatibility schema is not a migration test;
the PostgreSQL integration suite checks the actual migrations and constraints.
"""
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.features.resumes.api import create_app as create_resume_app
from app.features.resumes.storage import LocalResumeStore
from app.main import create_app
from jwt_helpers import credentials


@pytest.fixture
def isolation_database(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    with engine.begin() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        connection.exec_driver_sql("""
            CREATE TABLE jobs (
                id CHAR(32) PRIMARY KEY, owner_id CHAR(32), title TEXT,
                skillset JSON, requirements JSON, company TEXT, location TEXT,
                metadata JSON DEFAULT '{}', linkedin_post TEXT, raw_input JSON,
                s3_key TEXT, created_at TIMESTAMP DEFAULT '2026-10-18 12:00:00+00:00')
        """)
        connection.exec_driver_sql("""
            CREATE TABLE candidates (
                id CHAR(32) PRIMARY KEY, owner_id CHAR(32), full_name TEXT,
                email_normalized TEXT NOT NULL, phone TEXT, location TEXT,
                created_at TIMESTAMP DEFAULT '2026-10-18 12:00:00+00:00',
                UNIQUE(owner_id, email_normalized), UNIQUE(owner_id, id))
        """)
        connection.exec_driver_sql("""
            CREATE UNIQUE INDEX candidates_legacy_email_unique
            ON candidates(email_normalized) WHERE owner_id IS NULL
        """)
        connection.exec_driver_sql("""
            CREATE TABLE resumes (
                id CHAR(32) PRIMARY KEY, owner_id CHAR(32), candidate_id CHAR(32) NOT NULL,
                file_sha256 TEXT, original_filename TEXT, document JSON,
                created_at TIMESTAMP DEFAULT '2026-10-18 12:00:00+00:00',
                UNIQUE(candidate_id, file_sha256),
                FOREIGN KEY(candidate_id) REFERENCES candidates(id),
                FOREIGN KEY(owner_id, candidate_id) REFERENCES candidates(owner_id, id))
        """)
    database = SimpleNamespace(engine=engine, sessions=sessionmaker(engine))
    monkeypatch.setattr("app.features.jobs.router.get_database", lambda: database)
    monkeypatch.setattr("app.features.resumes.database_api.get_database", lambda: database)
    yield database
    engine.dispose()


@pytest.fixture
def api(tmp_path, credentials, isolation_database):
    with TestClient(create_app(resume_store=LocalResumeStore(tmp_path))) as client:
        yield client


@pytest.fixture(params=["shared", "standalone"])
def local_api(request, tmp_path, credentials):
    app = (create_app(resume_store=LocalResumeStore(tmp_path)) if request.param == "shared"
           else create_resume_app(tmp_path))
    with TestClient(app) as client:
        yield client


@pytest.fixture
def headers(credentials):
    def for_owner(owner_id):
        return {"Authorization": f"Bearer {credentials.token({'sub': str(owner_id)})}"}
    return for_owner
