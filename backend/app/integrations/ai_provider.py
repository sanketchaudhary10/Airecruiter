from typing import Protocol

from pydantic import JsonValue

from app.features.jobs.schemas import ParseJDRequest, StructuredJob


class AIProviderError(Exception):
    """Base error for AI-provider operations."""


class AIProviderUnavailableError(AIProviderError):
    """The provider is unconfigured, unreachable, or temporarily unavailable."""


class InvalidAIResponseError(AIProviderError):
    """The provider returned unusable or invalid output."""


class JobAIProvider(Protocol):
    async def extract_job(
        self, request: ParseJDRequest
    ) -> dict[str, JsonValue]:
        """Return extracted job fields for validation by the service."""
        ...

    async def generate_linkedin_post(self, job: StructuredJob) -> str:
        """Generate post content from validated job information."""
        ...


class UnconfiguredJobAIProvider:
    async def extract_job(
        self, request: ParseJDRequest
    ) -> dict[str, JsonValue]:
        raise AIProviderUnavailableError("AI provider is not configured.")

    async def generate_linkedin_post(self, job: StructuredJob) -> str:
        raise AIProviderUnavailableError("AI provider is not configured.")