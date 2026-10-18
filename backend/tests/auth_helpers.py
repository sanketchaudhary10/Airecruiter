"""Explicit authentication override for business-logic regression tests only.

The tests/auth suite uses real ES256 signatures and mocked JWKS transport instead.
"""
from uuid import UUID

from fastapi import FastAPI

from app.core.auth import CurrentRecruiter, get_current_recruiter


def authenticated_app(app: FastAPI) -> FastAPI:
    app.dependency_overrides[get_current_recruiter] = lambda: CurrentRecruiter(
        id=UUID("12345678-1234-4234-8234-123456789abc"), email="recruiter@example.com",
    )
    return app
