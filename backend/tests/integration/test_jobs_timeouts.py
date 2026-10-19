"""Timeout enforcement and recovery against the disposable localhost cluster."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import OperationalError

from auth_helpers import authenticated_app
from app.core.config import Settings
from app.features.jobs.table import jobs
from app.integrations.database import Database
from app.main import create_app


pytestmark = pytest.mark.integration
JOB = {"job": {"title": "Synthetic timeout test"},
       "linkedin_post": "Synthetic hiring post", "raw_input": {"skills": ["Python"]}}


@pytest.fixture
def timeout_database(database, request):
    assert database.engine.url.host == "127.0.0.1"
    instance = Database(Settings(
        database_url=database.engine.url.render_as_string(hide_password=False),
        database_pool_size=1, database_max_overflow=0,
        database_statement_timeout_ms=250, database_lock_timeout_ms=100,
        _env_file=None,
    ).model_copy(update=getattr(request, "param", {})))
    try:
        yield instance
    finally:
        instance.dispose()


def session_timeouts(database):
    """Inspect session defaults without triggering the transaction-local hook."""
    raw = database.engine.raw_connection()
    try:
        with raw.cursor() as cursor:
            cursor.execute("SELECT current_setting('statement_timeout'), current_setting('lock_timeout')")
            return cursor.fetchone()
    finally:
        raw.rollback()
        raw.close()


@pytest.mark.parametrize("finish", ["commit", "rollback"])
def test_timeouts_are_local_and_reapplied_on_reused_connections(timeout_database, finish):
    database = timeout_database
    defaults = session_timeouts(database)
    with database.engine.connect() as connection:
        pid = connection.scalar(text("SELECT pg_backend_pid()"))
        assert connection.scalar(text("SHOW statement_timeout")) == "250ms"
        assert connection.scalar(text("SHOW lock_timeout")) == "100ms"
        connection.execute(text("SELECT set_config('statement_timeout', '9s', true), "
                                "set_config('lock_timeout', '8s', true)"))
        getattr(connection, finish)()
        assert connection.scalar(text("SHOW statement_timeout")) == "250ms"
        assert connection.scalar(text("SHOW lock_timeout")) == "100ms"
        assert connection.scalar(text("SELECT pg_backend_pid()")) == pid
    assert database.engine.pool.checkedout() == 0
    assert session_timeouts(database) == defaults


def test_statement_timeout_cancels_query_and_connection_recovers(timeout_database):
    database = timeout_database
    # Commit the temporary table first so it survives the later rollback.
    # Its connection-local lifetime ends when this fixture's engine is disposed.
    with database.engine.begin() as connection:
        connection.execute(text("CREATE TEMPORARY TABLE timeout_rollback_probe "
                                "(id INTEGER PRIMARY KEY) ON COMMIT PRESERVE ROWS"))
    inserted_id = None
    with pytest.raises(OperationalError) as raised:
        with database.engine.begin() as connection:
            pid = connection.scalar(text("SELECT pg_backend_pid()"))
            inserted_id = connection.scalar(text(
                "INSERT INTO pg_temp.timeout_rollback_probe (id) VALUES (1) RETURNING id"
            ))
            connection.execute(text("SELECT pg_sleep(2)"))
    assert raised.value.orig.sqlstate == "57014"
    assert inserted_id == 1  # The write succeeded before the later cancellation.
    assert database.engine.pool.checkedout() == 0
    with database.engine.connect() as connection:
        assert connection.scalar(text("SELECT pg_backend_pid()")) == pid
        assert connection.scalar(text("SELECT count(*) FROM pg_temp.timeout_rollback_probe")) == 0
        assert connection.scalar(text("SELECT 1")) == 1
        assert connection.scalar(text("SHOW statement_timeout")) == "250ms"
    assert database.engine.pool.checkedout() == 0


@pytest.mark.parametrize("timeout_database,expected_state", [
    ({"database_statement_timeout_ms": 250, "database_lock_timeout_ms": 2_000}, "57014"),
    ({"database_statement_timeout_ms": 2_000, "database_lock_timeout_ms": 250}, "55P03"),
], indirect=["timeout_database"])
def test_blocked_job_requests_return_503_then_recover(
    database, timeout_database, expected_state, monkeypatch,
):
    instance = timeout_database
    monkeypatch.setattr("app.features.jobs.router.get_database", lambda: instance)
    application = authenticated_app(create_app())
    errors = []

    @event.listens_for(instance.engine, "handle_error")
    def record_sqlstate(context):
        errors.append(context.original_exception.sqlstate)

    with TestClient(application) as client:
        saved_response = client.post("/save-jd-db", json=JOB)
        assert saved_response.status_code == 201
        saved = saved_response.json()
        with database.engine.begin() as blocker:
            blocker.execute(text("LOCK TABLE jobs IN ACCESS EXCLUSIVE MODE"))
            for response in (client.get(f"/jobs/{saved['id']}"),
                             client.post("/save-jd-db", json=JOB)):
                assert response.status_code == 503
                assert response.json() == {"detail": "Job repository is unavailable."}
            assert errors == [expected_state, expected_state]
            assert instance.engine.pool.checkedout() == 0

        assert client.get(f"/jobs/{saved['id']}").json() == saved
        assert client.post("/save-jd-db", json=JOB).status_code == 201

    assert instance.engine.pool.checkedout() == 0
    with database.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(jobs)) == 2
