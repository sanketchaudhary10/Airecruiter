"""Shared explicit-origin CORS configuration for both API entry points."""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import Settings, get_settings


def configure_cors(app: FastAPI, origins: list[str] | None = None) -> None:
    allowed = (get_settings().cors_allowed_origins if origins is None
               else Settings(cors_allowed_origins=origins, _env_file=None).cors_allowed_origins)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )
