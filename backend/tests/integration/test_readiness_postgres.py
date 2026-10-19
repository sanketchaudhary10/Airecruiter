"""Readiness on synthetic version tables in disposable localhost PostgreSQL.

No application migrations or business schemas are used by these tests.
"""
import socket
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from sqlalchemy import event, text

from app.core.config import Settings
from app.features.health import service
from app.integrations.database import Database
from app.main import create_app


pytestmark = pytest.mark.integration
EXPECTED = {"alembic_version": "0002_jobs_owner",
            "resume_alembic_version": "0002_resume_owners"}


@pytest.fixture
def readiness_database(postgres_cluster):
    assert postgres_cluster.host == "127.0.0.1"
    name = "readiness_test_" + uuid4().hex
    admin_url = postgres_cluster.set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    instance = Database(Settings(
        database_url=postgres_cluster.set(database=name).render_as_string(hide_password=False),
        database_pool_size=1, database_max_overflow=0, database_pool_timeout=0.1,
        _env_file=None,
    ))
    try:
        with instance.engine.begin() as connection:
            for table, revision in EXPECTED.items():
                connection.execute(text(f"CREATE TABLE public.{table} "
                                        "(version_num VARCHAR(32) PRIMARY KEY)"))
                connection.execute(text(f"INSERT INTO public.{table} VALUES (:revision)"),
                                   {"revision": revision})
        yield instance
    finally:
        instance.dispose()
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


@pytest.fixture
def readiness_client(readiness_database, monkeypatch):
    monkeypatch.setattr("app.features.health.router.get_database", lambda: readiness_database)
    with TestClient(create_app()) as client:
        yield client


def assert_unavailable(client):
    response = client.get("/ready")
    assert response.status_code == 503
    assert response.json() == {"detail": "Service is not ready."}
    assert "www-authenticate" not in response.headers
    assert client.get("/resumes/health").status_code == 200


def raw_settings(database):
    raw = database.engine.raw_connection()
    try:
        with raw.cursor() as cursor:
            cursor.execute("SELECT current_setting('statement_timeout'), "
                           "current_setting('lock_timeout'), current_setting('transaction_read_only')")
            return cursor.fetchone()
    finally:
        raw.rollback()
        raw.close()


def test_ready_uses_read_only_local_timeouts_and_releases_connection(
    readiness_database, readiness_client,
):
    database = readiness_database
    defaults = raw_settings(database)
    observed = []

    @event.listens_for(database.engine, "before_cursor_execute")
    def inspect_probe(connection, cursor, statement, parameters, context, executemany):
        if "FROM public.alembic_version" in statement:
            cursor.execute("SELECT current_setting('statement_timeout'), "
                           "current_setting('lock_timeout'), current_setting('transaction_read_only'), "
                           "pg_backend_pid()")
            observed.append(cursor.fetchone())

    for _ in range(2):
        response = readiness_client.get("/ready")
        assert response.status_code == 200
        assert response.json() == {"status": "ready"}
        assert database.engine.pool.checkedout() == 0
    assert len(observed) == 2
    assert observed[0][:3] == observed[1][:3] == ("1s", "250ms", "on")
    assert observed[0][3] == observed[1][3]
    assert raw_settings(database) == defaults
    with database.engine.connect() as connection:
        for table, revision in EXPECTED.items():
            assert connection.execute(text(f"SELECT version_num FROM public.{table}")).scalars().all() == [revision]


@pytest.mark.parametrize("table", list(EXPECTED))
@pytest.mark.parametrize("failure", ["missing", "empty", "extra", "outdated", "unknown"])
def test_invalid_revision_states_are_unavailable(readiness_database, readiness_client, table, failure):
    assert readiness_client.get("/ready").status_code == 200
    with readiness_database.engine.begin() as connection:
        if failure == "missing":
            connection.execute(text(f"DROP TABLE public.{table}"))
        elif failure == "empty":
            connection.execute(text(f"DELETE FROM public.{table}"))
        elif failure == "extra":
            connection.execute(text(f"INSERT INTO public.{table} VALUES ('unexpected_extra_head')"))
        else:
            revision = ("0001_jobs" if table == "alembic_version" else "0001_candidate_resumes")
            if failure == "unknown":
                revision = "unknown_future_revision"
            connection.execute(text(f"UPDATE public.{table} SET version_num=:revision"),
                               {"revision": revision})
    assert_unavailable(readiness_client)
    assert readiness_database.engine.pool.checkedout() == 0


@pytest.mark.parametrize("table", list(EXPECTED))
def test_blocked_version_query_times_out_and_recovers(readiness_database, readiness_client, table):
    database = readiness_database
    dsn = database.engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    with database.engine.connect() as connection:
        pid = connection.scalar(text("SELECT pg_backend_pid()"))
    errors = []

    @event.listens_for(database.engine, "handle_error")
    def record_error(context):
        errors.append(context.original_exception.sqlstate)

    with psycopg.connect(dsn) as blocker:
        blocker.execute(sql.SQL("LOCK TABLE public.{} IN ACCESS EXCLUSIVE MODE")
                        .format(sql.Identifier(table)))
        assert_unavailable(readiness_client)
        assert errors == ["55P03"]
        assert database.engine.pool.checkedout() == 0
    assert readiness_client.get("/ready").status_code == 200
    with database.engine.connect() as connection:
        assert connection.scalar(text("SELECT pg_backend_pid()")) == pid
    assert database.engine.pool.checkedout() == 0


def test_statement_cancellation_releases_connection_and_recovers(
    readiness_database, readiness_client, monkeypatch,
):
    database = readiness_database
    errors = []

    @event.listens_for(database.engine, "handle_error")
    def record_error(context):
        errors.append(context.original_exception.sqlstate)

    with monkeypatch.context() as patch:
        patch.setattr(service, "REVISION_QUERY", text("SELECT pg_sleep(2)"))
        assert_unavailable(readiness_client)
    assert errors == ["57014"]
    assert database.engine.pool.checkedout() == 0
    assert readiness_client.get("/ready").status_code == 200
    assert database.engine.pool.checkedout() == 0


def test_pool_exhaustion_is_unavailable_then_recovers(readiness_database, readiness_client):
    database = readiness_database
    with database.engine.connect():
        assert_unavailable(readiness_client)
        assert database.engine.pool.checkedout() == 1
    assert database.engine.pool.checkedout() == 0
    assert readiness_client.get("/ready").status_code == 200
    assert database.engine.pool.checkedout() == 0


def test_real_connection_failure_is_sanitized_then_recovers(
    readiness_database, readiness_client, monkeypatch,
):
    # Reserve a localhost port without listening, preventing another server from
    # taking it while libpq verifies a genuine connection failure.
    with socket.socket() as unavailable_port:
        unavailable_port.bind(("127.0.0.1", 0))
        url = readiness_database.engine.url.set(port=unavailable_port.getsockname()[1])
        failing = Database(Settings(database_url=url.render_as_string(hide_password=False),
                                    database_connect_timeout=1, _env_file=None))
        try:
            with monkeypatch.context() as patch:
                patch.setattr("app.features.health.router.get_database", lambda: failing)
                assert_unavailable(readiness_client)
                assert failing.engine.pool.checkedout() == 0
        finally:
            failing.dispose()
    assert readiness_client.get("/ready").status_code == 200
    assert readiness_database.engine.pool.checkedout() == 0
