"""Explicit authentication override for business-logic regression tests only.

The tests/auth suite uses real ES256 signatures and mocked JWKS transport instead.
"""
from uuid import UUID

from fastapi import FastAPI

from app.core.auth import CurrentRecruiter, get_current_recruiter

TEST_OWNER = UUID("12345678-1234-4234-8234-123456789abc")


def authenticated_app(app: FastAPI, owner_id: UUID = TEST_OWNER) -> FastAPI:
    app.dependency_overrides[get_current_recruiter] = lambda: CurrentRecruiter(
        id=owner_id, email="recruiter@example.com",
    )
    return app
