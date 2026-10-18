import io
import json
import time
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.features.resumes.api import create_app as create_resume_app
from app.features.resumes.storage import LocalResumeStore
from app.main import create_app


@pytest.fixture
def credentials(monkeypatch, isolate_database_configuration):
    project = "https://test-project.supabase.co"
    monkeypatch.setenv("SUPABASE_URL", project)
    get_settings.cache_clear()
    private_key = ec.generate_private_key(ec.SECP256R1())
    jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(private_key.public_key()))
    jwk.update(kid="test-key", alg="ES256", use="sig")
    payload = {"keys": [jwk]}

    # Mock urllib at the HTTP boundary; key parsing, caching, and JWT verification run normally.
    opener = Mock()
    opener.open.side_effect = lambda *args, **kwargs: io.BytesIO(json.dumps(payload).encode())
    monkeypatch.setattr("urllib.request.build_opener", lambda *args: opener)
    user_id = str(uuid4())

    def token(changes=None, *, omit=(), key=None, headers=None, algorithm="ES256"):
        now = int(time.time())
        claims = dict(iss=f"{project}/auth/v1", aud="authenticated", exp=now + 300,
                      iat=now - 1, sub=user_id, role="authenticated", is_anonymous=False,
                      email="recruiter@example.com")
        claims.update(changes or {})
        for name in omit:
            claims.pop(name, None)
        return jwt.encode(claims, key or private_key, algorithm=algorithm,
                          headers={"kid": "test-key", **(headers or {})})

    return SimpleNamespace(project=project, key=private_key, payload=payload,
                           opener=opener, token=token, user_id=user_id)


@pytest.fixture(params=["shared", "standalone"])
def api(request, tmp_path, credentials):
    if request.param == "shared":
        app = create_app(resume_store=LocalResumeStore(tmp_path))
    else:
        app = create_resume_app(tmp_path)
    with TestClient(app) as client:
        yield client
