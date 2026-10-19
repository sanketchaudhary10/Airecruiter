import pytest
from fastapi.testclient import TestClient

from app.features.resumes.api import create_app as create_resume_app
from app.features.resumes.storage import LocalResumeStore
from app.main import create_app
from jwt_helpers import credentials


@pytest.fixture(params=["shared", "standalone"])
def api(request, tmp_path, credentials):
    if request.param == "shared":
        app = create_app(resume_store=LocalResumeStore(tmp_path))
    else:
        app = create_resume_app(tmp_path)
    with TestClient(app) as client:
        yield client
