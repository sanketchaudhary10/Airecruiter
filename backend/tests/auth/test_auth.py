import io
import json
import time
from urllib.error import URLError

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from app.core.auth import get_jwks_client
from app.core.config import get_settings
from app.features.resumes.storage import LocalResumeStore
from app.main import create_app


def authorization(token):
    return {"Authorization": f"Bearer {token}"}


def test_me_identifies_verified_recruiter(credentials, tmp_path):
    with TestClient(create_app(resume_store=LocalResumeStore(tmp_path))) as client:
        response = client.get("/auth/me", headers=authorization(credentials.token()))
    assert response.status_code == 200
    assert response.json() == {"id": credentials.user_id, "email": "recruiter@example.com"}
    request = credentials.opener.open.call_args.args[0]
    assert request.full_url == f"{credentials.project}/auth/v1/.well-known/jwks.json"
    assert "Authorization" not in request.headers


@pytest.mark.parametrize("changes,omit", [
    ({"exp": int(time.time()) - 60}, ()),
    ({"iss": "https://other.supabase.co/auth/v1"}, ()),
    ({"aud": "wrong-project"}, ()),
    ({"sub": "not-a-uuid"}, ()),
    ({"sub": ""}, ()),
    ({"sub": 123}, ()),
    ({"role": "anon"}, ()),
    ({"role": "service_role"}, ()),
    ({"is_anonymous": "false"}, ()),
    ({"email": {"unexpected": "object"}}, ()),
    ({"nbf": int(time.time()) + 600}, ()),
    ({}, ("iss",)), ({}, ("aud",)), ({}, ("exp",)), ({}, ("sub",)),
    ({}, ("role",)), ({}, ("is_anonymous",)),
])
def test_invalid_claims_rejected(api, credentials, changes, omit):
    response = api.get("/api/v1/resumes", headers=authorization(credentials.token(changes, omit=omit)))
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json() == {"detail": "Invalid or expired access token."}


@pytest.mark.parametrize("headers", [
    {}, {"Authorization": "Bearer"}, {"Authorization": "Basic abc"},
    {"Authorization": "Bearer malformed"},
    {"Authorization": "Bearer old-shared-token"},
    {"Authorization": "Bearer sb_publishable_fake"},
])
def test_missing_or_malformed_token(api, credentials, headers, monkeypatch):
    monkeypatch.setenv("RESUME_API_TOKEN", "old-shared-token")
    response = api.get("/api/v1/resumes", headers=headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    credentials.opener.open.assert_not_called()


def test_signature_and_payload_tampering_rejected(api, credentials):
    other_key = ec.generate_private_key(ec.SECP256R1())
    response = api.get("/api/v1/resumes", headers=authorization(credentials.token(key=other_key)))
    assert response.status_code == 401
    token = credentials.token()
    header, _, signature = token.split(".")
    from jwt.utils import base64url_encode
    payload = jwt.decode(token, options={"verify_signature": False})
    payload["sub"] = "00000000-0000-0000-0000-000000000000"
    forged = f"{header}.{base64url_encode(json.dumps(payload).encode()).decode()}.{signature}"
    assert api.get("/api/v1/resumes", headers=authorization(forged)).status_code == 401


def test_anonymous_user_cannot_use_recruitment_api(api, credentials):
    response = api.get("/api/v1/resumes", headers=authorization(credentials.token({"is_anonymous": True})))
    assert response.status_code == 403


@pytest.mark.parametrize("algorithm", ["HS256", "none", "ES384"])
def test_only_es256_is_accepted(api, credentials, algorithm):
    key = ("synthetic-test-secret-at-least-32-bytes" if algorithm == "HS256" else
           ec.generate_private_key(ec.SECP384R1()) if algorithm == "ES384" else None)
    token = jwt.encode({"sub": credentials.user_id}, key, algorithm=algorithm, headers={"kid": "test-key"})
    assert api.get("/api/v1/resumes", headers=authorization(token)).status_code == 401
    credentials.opener.open.assert_not_called()


@pytest.mark.parametrize("header", [{"kid": ""}, {"kid": 123}, {"kid": "unknown-key"}])
def test_invalid_key_id(api, credentials, header):
    from jwt.utils import base64url_encode
    _, payload, signature = credentials.token().split(".")
    token = f'{base64url_encode(json.dumps({"alg": "ES256", **header}).encode()).decode()}.{payload}.{signature}'
    assert api.get("/api/v1/resumes", headers=authorization(token)).status_code == 401


def test_token_cannot_select_jwks_url(api, credentials):
    token = credentials.token(headers={"jku": "https://attacker.example/keys", "x5u": "file:///private"})
    assert api.get("/api/v1/resumes", headers=authorization(token)).status_code == 200
    assert credentials.opener.open.call_args.args[0].full_url.startswith(credentials.project)


def test_jwks_unavailable_fails_closed(api, credentials):
    credentials.opener.open.side_effect = URLError("private infrastructure details")
    response = api.get("/api/v1/resumes", headers=authorization(credentials.token()))
    assert response.status_code == 503
    assert "private" not in response.text


@pytest.mark.parametrize("payload", [b'not-json', b'{"keys":[]}', b'{"keys":[{"kty":"EC"}]}'])
def test_malformed_jwks_fails_closed(api, credentials, payload):
    credentials.opener.open.side_effect = lambda *args, **kwargs: io.BytesIO(payload)
    response = api.get("/api/v1/resumes", headers=authorization(credentials.token()))
    assert response.status_code == 503
    assert response.json() == {"detail": "Authentication verification is unavailable."}


def test_old_shared_token_does_not_authenticate_database_routes(credentials, tmp_path, monkeypatch):
    monkeypatch.setenv("RESUME_API_TOKEN", "old-shared-token")
    with TestClient(create_app(resume_store=LocalResumeStore(tmp_path))) as client:
        response = client.get("/api/v1/database/resumes/00000000-0000-0000-0000-000000000000",
                              headers=authorization("old-shared-token"))
    assert response.status_code == 401
    credentials.opener.open.assert_not_called()


def test_valid_recruiter_reaches_jobs_and_database_handlers(credentials, tmp_path):
    with TestClient(create_app(resume_store=LocalResumeStore(tmp_path))) as client:
        for path in ("/jobs/00000000-0000-0000-0000-000000000000",
                     "/api/v1/database/resumes/00000000-0000-0000-0000-000000000000"):
            response = client.get(path, headers=authorization(credentials.token()))
            assert response.status_code == 503
            assert "database" in response.json()["detail"].lower() or "repository" in response.json()["detail"].lower()
    assert credentials.opener.open.call_count == 1


def test_unconfigured_auth_fails_closed_but_health_works(api, credentials, monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "")
    get_settings.cache_clear()
    response = api.get("/api/v1/resumes", headers=authorization(credentials.token()))
    assert response.status_code == 503
    assert api.get("/resumes/health").status_code == 200
    credentials.opener.open.assert_not_called()


def test_jwks_cache_and_key_rotation(api, credentials):
    headers = authorization(credentials.token())
    assert api.get("/api/v1/resumes", headers=headers).status_code == 200
    assert api.get("/api/v1/resumes", headers=headers).status_code == 200
    assert credentials.opener.open.call_count == 1
    key = ec.generate_private_key(ec.SECP256R1())
    jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(key.public_key()))
    jwk.update(kid="rotated-key", alg="ES256", use="sig")
    credentials.payload["keys"].append(jwk)
    client = get_jwks_client(credentials.project)
    # Simulate the library's refresh cooldown elapsing; no wall-clock sleep.
    client._last_successful_fetch -= 31
    rotated = credentials.token(key=key, headers={"kid": "rotated-key"})
    assert api.get("/api/v1/resumes", headers=authorization(rotated)).status_code == 200
    assert credentials.opener.open.call_count == 2


def test_every_recruiter_route_requires_authentication(api, credentials):
    public = {"/", "/resumes/ui", "/resumes/health", "/health", "/schema", "/api/v1/schema"}
    paths = api.get("/openapi.json").json()["paths"]
    protected_count = 0
    for route_path, operations in paths.items():
        if route_path == "/ready":
            # Public readiness is unavailable when the test database is unconfigured.
            assert not operations["get"].get("security")
            response = api.get(route_path)
            assert response.status_code == 503
            assert response.json() == {"detail": "Service is not ready."}
            credentials.opener.open.assert_not_called()
            continue
        if route_path in public:
            assert api.get(route_path).status_code == 200
            continue
        protected_count += 1
        path = route_path.replace("{resume_id}", "00000000-0000-0000-0000-000000000000")
        path = path.replace("{candidate_id}", "00000000-0000-0000-0000-000000000000")
        path = path.replace("{job_id}", "00000000-0000-0000-0000-000000000000")
        for method, operation in operations.items():
            assert operation.get("security"), (method, path)
            response = api.request(method, path)
            assert response.status_code == 401, (method, path, response.text)
    assert protected_count >= 6
    for path in ("/docs", "/openapi.json"):
        assert api.get(path).status_code == 200
    upload_page = "/resumes/ui" if "/auth/me" in paths else "/"
    assert api.get(upload_page).status_code == 200


def test_authenticated_parse_preserves_existing_contract(api, credentials):
    response = api.post("/api/v1/parse", headers=authorization(credentials.token()),
                        files={"file": ("resume.txt", b"Jordan Taylor\nPython Developer\njordan@example.com\n")})
    assert response.status_code == 200
    assert response.json()["persisted"] is False
    assert response.json()["document"]["candidate"]["full_name"] == "Jordan Taylor"
