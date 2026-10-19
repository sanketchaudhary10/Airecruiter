"""Signed JWTs through real jobs routes and migrated disposable PostgreSQL."""
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.features.jobs.table import jobs
from app.main import create_app
from jwt_helpers import credentials


pytestmark = pytest.mark.integration
JOB = {
    "job": {"title": "Python Developer", "company": "Same company"},
    "linkedin_post": "Hiring Python developers.",
    "raw_input": {"skills": ["Python"]},
}


def test_verified_jwt_owners_are_isolated_on_postgresql(
    credentials, database, monkeypatch,
):
    alice, bob, legacy_id = uuid4(), uuid4(), uuid4()
    headers = {
        owner: {"Authorization": f"Bearer {credentials.token({'sub': str(owner)})}"}
        for owner in (alice, bob)
    }
    # Only infrastructure is replaced; JWT dependencies and repositories run normally.
    monkeypatch.setattr("app.features.jobs.router.get_database", lambda: database)
    with database.engine.begin() as connection:
        assert connection.scalars(text(
            "SELECT version_num FROM public.alembic_version"
        )).all() == ["0002_jobs_owner"]
        connection.execute(jobs.insert().values(
            id=legacy_id, skillset={}, requirements={}, linkedin_post="Legacy",
            raw_input={"skills": ["Python"]},
        ))

    application = create_app()
    assert not application.dependency_overrides
    saved = {}
    with TestClient(application) as client:
        for response in (
            client.post("/save-jd-db", json=JOB),
            client.get(f"/jobs/{legacy_id}"),
        ):
            assert response.status_code == 401
            assert response.headers["WWW-Authenticate"] == "Bearer"
        credentials.opener.open.assert_not_called()

        for owner, other in ((alice, bob), (bob, alice)):
            me = client.get("/auth/me", headers=headers[owner])
            assert me.status_code == 200
            assert me.json()["id"] == str(owner)
            created = client.post("/save-jd-db", json=JOB, headers=headers[owner])
            assert created.status_code == 201, created.text
            saved[owner] = created.json()
            assert "owner_id" not in saved[owner]
            for spoofed in (
                {**JOB, "owner_id": str(other)},
                {**JOB, "job": {**JOB["job"], "owner_id": str(other)}},
            ):
                rejected = client.post("/save-jd-db", json=spoofed, headers=headers[owner])
                assert rejected.status_code == 422
                assert any(error["type"] == "extra_forbidden"
                           and error["loc"][-1] == "owner_id"
                           for error in rejected.json()["detail"])

        for owner, other in ((alice, bob), (bob, alice)):
            path = f"/jobs/{saved[owner]['id']}"
            own = client.get(path, headers=headers[owner])
            assert own.status_code == 200
            assert own.json() == saved[owner]
            assert client.get(path, headers=headers[other]).status_code == 404
            assert client.get(f"/jobs/{legacy_id}", headers=headers[owner]).status_code == 404
            assert client.get(path).status_code == 401

    with database.engine.connect() as connection:
        assert dict(connection.execute(select(jobs.c.id, jobs.c.owner_id)).all()) == {
            UUID(saved[alice]["id"]): alice,
            UUID(saved[bob]["id"]): bob,
            legacy_id: None,
        }
    credentials.opener.open.assert_called_once()
    request = credentials.opener.open.call_args.args[0]
    assert request.full_url == f"{credentials.project}/auth/v1/.well-known/jwks.json"
    assert not application.dependency_overrides
    assert database.engine.pool.checkedout() == 0
