from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.features.jobs.repository import PostgresJobRepository
from app.features.jobs.table import jobs
from app.features.resumes.repository import PostgresResumeRepository
from app.features.resumes.service import ingest, parse_document
from app.features.resumes.storage import LocalResumeStore
from app.features.resumes.tables import candidates, resumes


SAMPLE = b"Jordan Taylor\njordan@example.com\nPython Developer\nSkills\nPython, SQL\n"
ALICE = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
BOB = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
JOB = {"job": {"title": "Python Developer", "company": "Same company"},
       "linkedin_post": "Hiring Python developers.", "raw_input": {"skills": ["Python"]}}


def upload(client, headers, data=SAMPLE, filename="resume.txt", path="/api/v1/database/resumes"):
    return client.post(path, headers=headers, files={"file": (filename, data)})


def test_jobs_are_saved_with_verified_owner_and_other_users_get_404(api, headers, isolation_database):
    alice_job = api.post("/save-jd-db", json=JOB, headers=headers(ALICE))
    bob_job = api.post("/save-jd-db", json=JOB, headers=headers(BOB))
    assert alice_job.status_code == bob_job.status_code == 201
    for owner, other, saved in ((ALICE, BOB, alice_job.json()), (BOB, ALICE, bob_job.json())):
        path = f"/jobs/{saved['id']}"
        assert api.get(path, headers=headers(owner)).json() == saved
        assert api.get(path, headers=headers(other)).status_code == 404
        assert "owner_id" not in saved
    with isolation_database.sessions() as session:
        assert set(session.scalars(select(jobs.c.owner_id))) == {ALICE, BOB}
    spoofed = {**JOB, "owner_id": str(BOB)}
    assert api.post("/save-jd-db", json=spoofed, headers=headers(ALICE)).status_code == 422


def test_candidate_email_and_resume_retries_are_owner_scoped(api, headers, isolation_database):
    saved = {}
    for owner in (ALICE, BOB):
        first = upload(api, headers(owner))
        assert first.status_code == 201, first.text
        saved[owner] = first.json()["resume"]
        retry = upload(api, headers(owner))
        assert retry.status_code == 200
        assert retry.json() == {"created": False, "resume": saved[owner]}
        assert "owner_id" not in saved[owner]
    assert saved[ALICE]["candidate_id"] != saved[BOB]["candidate_id"]
    assert saved[ALICE]["id"] != saved[BOB]["id"]
    for owner, other in ((ALICE, BOB), (BOB, ALICE)):
        row = saved[owner]
        for resource, field in (("resumes", "id"), ("candidates", "candidate_id")):
            path = f"/api/v1/database/{resource}/{row[field]}"
            own = api.get(path, headers=headers(owner))
            assert own.status_code == 200
            assert "owner_id" not in own.json()
            assert api.get(path, headers=headers(other)).status_code == 404
        changed = upload(api, headers(owner), SAMPLE + b"Docker\n")
        assert changed.status_code == 201
        assert changed.json()["resume"]["candidate_id"] == row["candidate_id"]
    with isolation_database.sessions() as session:
        assert set(session.scalars(select(candidates.c.owner_id))) == {ALICE, BOB}
        assert set(session.scalars(select(resumes.c.owner_id))) == {ALICE, BOB}


def test_null_owner_rows_are_hidden_and_uploads_never_adopt_them(api, headers, isolation_database):
    legacy_job, legacy_candidate, legacy_resume = uuid4(), uuid4(), uuid4()
    record = parse_document(SAMPLE, "legacy.txt")
    with isolation_database.engine.begin() as connection:
        connection.execute(jobs.insert().values(
            id=legacy_job, skillset={}, requirements={}, linkedin_post="Legacy",
            raw_input={"skills": ["Python"]},
        ))
        connection.execute(candidates.insert().values(id=legacy_candidate, email_normalized="jordan@example.com"))
        connection.execute(resumes.insert().values(
            id=legacy_resume, candidate_id=legacy_candidate, file_sha256=record.source.sha256,
            original_filename="legacy.txt", document=record.model_dump(mode="json"),
        ))
    for owner in (ALICE, BOB):
        for path in (f"/jobs/{legacy_job}", f"/api/v1/database/candidates/{legacy_candidate}",
                     f"/api/v1/database/resumes/{legacy_resume}"):
            assert api.get(path, headers=headers(owner)).status_code == 404
        uploaded = upload(api, headers(owner))
        assert uploaded.status_code == 201
        assert uploaded.json()["resume"]["candidate_id"] != str(legacy_candidate)
    with isolation_database.sessions() as session:
        assert session.scalar(select(candidates.c.owner_id).where(candidates.c.id == legacy_candidate)) is None
        assert session.scalar(select(resumes.c.owner_id).where(resumes.c.id == legacy_resume)) is None


def test_caller_cannot_override_verified_owner_with_query_or_form(api, headers, isolation_database):
    response = api.post(f"/api/v1/database/resumes?owner_id={BOB}", headers=headers(ALICE),
                        files={"file": ("resume.txt", SAMPLE)}, data={"owner_id": str(BOB)})
    assert response.status_code == 201
    assert api.get(f"/api/v1/database/resumes/{response.json()['resume']['id']}",
                   headers=headers(BOB)).status_code == 404
    with isolation_database.sessions() as session:
        assert list(session.scalars(select(resumes.c.owner_id))) == [ALICE]


def test_reusing_sessions_does_not_leak_repository_identity(isolation_database):
    alice = PostgresResumeRepository(isolation_database.sessions, ALICE)
    bob = PostgresResumeRepository(isolation_database.sessions, BOB)
    row, _ = alice.save(parse_document(SAMPLE, "resume.txt"), "jordan@example.com")
    for _ in range(3):
        assert bob.get_resume(row["id"]) is None
        assert bob.get_candidate(row["candidate_id"]) is None
        assert alice.get_resume(row["id"]) == row


@pytest.mark.parametrize("factory", [PostgresJobRepository, PostgresResumeRepository])
@pytest.mark.parametrize("owner", [None, "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"])
def test_repositories_cannot_be_created_without_a_typed_owner(factory, owner):
    with pytest.raises(ValueError, match="verified recruiter UUID"):
        factory(None, owner)


def test_local_lists_gets_and_diagnostics_hide_other_users_and_legacy(local_api, headers, tmp_path):
    legacy_store = LocalResumeStore(tmp_path)
    legacy, _ = ingest(SAMPLE + b"Legacy content\n", "legacy.txt", legacy_store)
    response = upload(local_api, headers(ALICE), path="/api/v1/parse?persist=true")
    assert response.status_code == 201
    document = response.json()["document"]
    record_id = document["id"]
    for path in ("/resumes", "/api/v1/resumes"):
        assert local_api.get(path, headers=headers(ALICE)).json()["total"] == 1
        assert local_api.get(path, headers=headers(BOB)).json()["total"] == 0
    for path in (f"/resumes/{record_id}", f"/api/v1/resumes/{record_id}",
                 f"/api/v1/resumes/{record_id}/diagnostics"):
        assert local_api.get(path, headers=headers(ALICE)).status_code == 200
        assert local_api.get(path, headers=headers(BOB)).status_code == 404
    for owner in (ALICE, BOB):
        assert local_api.get(f"/resumes/{legacy.id}", headers=headers(owner)).status_code == 404
    assert legacy_store.get(legacy.id) == legacy
    assert (tmp_path / str(ALICE) / "resumes" / f"{record_id}.json").is_file()


def test_identical_local_uploads_have_independent_files_locks_and_history(local_api, headers, tmp_path):
    root = LocalResumeStore(tmp_path)
    first = upload(local_api, headers(ALICE), filename="alice.txt", path="/resumes")
    assert first.status_code == 201
    record_id = first.json()["id"]
    alice = root.for_owner(ALICE)
    bob = root.for_owner(BOB)
    alice_json = alice.documents / f"{record_id}.json"
    alice_original = alice.originals / f"{record_id}.txt"
    snapshot = alice_json.read_bytes(), alice_original.read_bytes()
    with alice.lock(record_id):
        response = upload(local_api, headers(BOB), filename="bob.txt", path="/resumes")
        assert response.status_code == 201
    assert response.json()["source"]["filename"] == "bob.txt"
    retry = upload(local_api, headers(BOB), filename="bob.txt", path="/resumes")
    assert retry.status_code == 200
    reparse = upload(local_api, headers(BOB), filename="bob.txt", path="/resumes?reparse=true")
    assert reparse.status_code == 200
    assert alice.get(record_id).source.filename == "alice.txt"
    assert bob.get(record_id).source.filename == "bob.txt"
    assert (alice_json.read_bytes(), alice_original.read_bytes()) == snapshot
    assert len(list((bob.root / "history" / record_id).glob("*.json"))) == 1
    assert not (alice.root / "history").exists()


def test_stateless_parse_does_not_persist_for_any_owner(local_api, headers, tmp_path):
    for owner in (ALICE, BOB):
        response = upload(local_api, headers(owner), path="/api/v1/parse")
        assert response.status_code == 200
        assert response.json()["persisted"] is False
    assert not list(tmp_path.iterdir())
