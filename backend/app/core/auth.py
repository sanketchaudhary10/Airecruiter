"""Supabase user authentication. No passwords, sessions, or database writes."""
from functools import lru_cache
from typing import Annotated
from uuid import UUID

import jwt
from cryptography.hazmat.primitives.asymmetric.ec import EllipticCurvePublicKey
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient
from jwt.exceptions import (
    InvalidTokenError, PyJWKClientConnectionError, PyJWKClientError, PyJWKError, PyJWKSetError,
)
from pydantic import BaseModel, ConfigDict, ValidationError

from app.core.config import get_settings


class CurrentRecruiter(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True)

    id: UUID
    email: str | None = None


bearer = HTTPBearer(auto_error=False, bearerFormat="JWT")


@lru_cache(maxsize=8)
def get_jwks_client(project_url: str) -> PyJWKClient:
    # Only the configured project selects the URL. Token jku/x5u headers are ignored.
    # Cache the set for five minutes; do not cache individual keys indefinitely.
    return PyJWKClient(
        f"{project_url}/auth/v1/.well-known/jwks.json",
        cache_keys=False, lifespan=300, timeout=5,
    )


def invalid_credentials() -> HTTPException:
    return HTTPException(
        401, "Invalid or expired access token.", headers={"WWW-Authenticate": "Bearer"},
    )


def resolve_signing_key(project_url: str, kid: str) -> jwt.PyJWK:
    try:
        return get_jwks_client(project_url).get_signing_key(kid)
    except PyJWKClientConnectionError:
        raise HTTPException(503, "Authentication verification is unavailable.") from None
    except PyJWKClientError:
        # Includes a key ID not present in the project's signing key set.
        raise invalid_credentials() from None
    except (PyJWKError, PyJWKSetError, ValueError, TypeError, KeyError):
        # Malformed data from the configured key service is not a user error.
        raise HTTPException(503, "Authentication verification is unavailable.") from None


def get_current_recruiter(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> CurrentRecruiter:
    """Runs in FastAPI's thread pool, including any bounded JWKS network fetch."""
    if credentials is None:
        raise HTTPException(
            401, "Bearer access token required.", headers={"WWW-Authenticate": "Bearer"},
        )
    settings = get_settings()
    if settings.supabase_url is None:
        raise HTTPException(503, "Authentication is not configured.")

    try:
        header = jwt.get_unverified_header(credentials.credentials)
        if header.get("alg") != "ES256" or not isinstance(header.get("kid"), str) or not header["kid"]:
            raise invalid_credentials()
        signing_key = resolve_signing_key(settings.supabase_url, header["kid"])
        key = signing_key.key
        if (signing_key.algorithm_name != "ES256"
                or not isinstance(key, EllipticCurvePublicKey)
                or key.curve.name != "secp256r1"):
            raise invalid_credentials()
        claims = jwt.decode(
            credentials.credentials, key, algorithms=["ES256"],
            issuer=f"{settings.supabase_url}/auth/v1",
            audience=settings.supabase_jwt_audience,
            options={"require": ["iss", "aud", "exp", "sub", "role", "is_anonymous"]},
        )
        if claims["role"] != "authenticated" or type(claims["is_anonymous"]) is not bool:
            raise invalid_credentials()
        recruiter = CurrentRecruiter(id=UUID(claims["sub"]), email=claims.get("email"))
        if claims["is_anonymous"]:
            raise HTTPException(403, "A registered recruiter account is required.")
        return recruiter
    except (InvalidTokenError, ValidationError, ValueError, TypeError):
        raise invalid_credentials() from None


Recruiter = Annotated[CurrentRecruiter, Depends(get_current_recruiter)]
