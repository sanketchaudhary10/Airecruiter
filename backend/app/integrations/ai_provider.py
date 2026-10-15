import asyncio
import json
import math
from typing import Protocol

import httpx
from pydantic import JsonValue

from app.core.config import Settings, get_settings
from app.features.jobs.prompts import (
    JobPrompt,
    build_extraction_prompt,
    build_linkedin_prompt,
)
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


def _reject_json_constant(value: str) -> None:
    raise ValueError("Non-finite JSON numbers are not supported.")


def _finite_json_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite JSON numbers are not supported.")
    return number


def _unique_json_object(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON keys are not supported.")
        result[key] = value
    return result


def _load_json(value: str | bytes) -> JsonValue:
    try:
        return json.loads(
            value,
            parse_constant=_reject_json_constant,
            parse_float=_finite_json_float,
            object_pairs_hook=_unique_json_object,
        )
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise InvalidAIResponseError("The AI provider returned invalid JSON.") from exc


def _response_text(payload: JsonValue) -> str:
    if not isinstance(payload, dict):
        raise InvalidAIResponseError("The AI provider returned an invalid response.")
    if payload.get("status") == "failed":
        raise AIProviderUnavailableError("AI response generation failed.")
    if payload.get("status") != "completed" or payload.get("error") is not None:
        raise InvalidAIResponseError("The AI provider did not complete its response.")
    output = payload.get("output")
    if not isinstance(output, list):
        raise InvalidAIResponseError("The AI provider returned invalid output.")
    fragments: list[str] = []
    for item in output:
        if not isinstance(item, dict):
            raise InvalidAIResponseError("The AI provider returned an invalid output item.")
        # Reasoning items can precede the assistant message. They are not post
        # content and must never be exposed as extracted job information.
        if item.get("type") == "reasoning":
            continue
        if (item.get("type") != "message" or item.get("role") != "assistant"
                or item.get("status") != "completed"):
            raise InvalidAIResponseError("The AI provider returned an invalid message.")
        content = item.get("content")
        if not isinstance(content, list) or not content:
            raise InvalidAIResponseError("The AI provider returned empty content.")
        for part in content:
            if (not isinstance(part, dict) or part.get("type") != "output_text"
                    or not isinstance(part.get("text"), str)):
                # Includes refusals, even when accompanied by partial text.
                raise InvalidAIResponseError("The AI provider returned unusable content.")
            fragments.append(part["text"])
    text = "".join(fragments).strip()
    if not text:
        raise InvalidAIResponseError("The AI provider returned empty text.")
    return text


class OpenAIJobAIProvider:
    """Responses API adapter; model selection remains entirely in settings.

    Clients are closed after each call. There are no automatic retries or
    model fallbacks: a failed parse must not silently multiply paid requests.
    """

    def __init__(
        self, settings: Settings, *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if settings.openai_api_key is None or not settings.ai_model:
            raise AIProviderUnavailableError("AI credentials and model are required.")
        self._api_key = settings.openai_api_key
        self._model = settings.ai_model
        self._timeout = settings.ai_timeout_seconds
        self._max_output_tokens = settings.ai_max_output_tokens
        self._transport = transport

    async def _generate(self, prompt: JobPrompt, *, json_output: bool) -> str:
        body: dict[str, JsonValue] = {
            "model": self._model,
            "instructions": prompt.instructions,
            "input": [{"role": "user", "content": prompt.source}],
            "store": False,
            "max_output_tokens": self._max_output_tokens,
            "text": {"format": {"type": "json_object" if json_output else "text"}},
        }
        # JSON mode intentionally preserves the existing arbitrary metadata
        # contract. OpenAI strict schemas require closed objects; the service
        # validates the full StructuredJob schema before generating a post.
        try:
            async with asyncio.timeout(self._timeout):
                async with httpx.AsyncClient(
                    timeout=self._timeout, transport=self._transport,
                    follow_redirects=False,
                ) as client:
                    response = await client.post(
                        "https://api.openai.com/v1/responses",
                        headers={"Authorization": f"Bearer {self._api_key.get_secret_value()}"},
                        json=body,
                    )
                    response.raise_for_status()
        except (TimeoutError, httpx.HTTPError) as exc:
            raise AIProviderUnavailableError("The AI provider is unavailable.") from exc
        return _response_text(_load_json(response.content))

    async def extract_job(self, request: ParseJDRequest) -> dict[str, JsonValue]:
        text = await self._generate(build_extraction_prompt(request), json_output=True)
        extracted = _load_json(text)
        if not isinstance(extracted, dict) or not extracted:
            raise InvalidAIResponseError("Job extraction must return a nonempty JSON object.")
        return extracted

    async def generate_linkedin_post(self, job: StructuredJob) -> str:
        return await self._generate(build_linkedin_prompt(job), json_output=False)


def get_job_ai_provider(settings: Settings | None = None) -> JobAIProvider:
    settings = settings if settings is not None else get_settings()
    if (settings.ai_provider != "openai" or settings.openai_api_key is None
            or not settings.ai_model):
        return UnconfiguredJobAIProvider()
    return OpenAIJobAIProvider(settings)
