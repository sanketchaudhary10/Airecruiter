import asyncio
from unittest.mock import AsyncMock

import pytest
from pydantic import JsonValue

from app.features.jobs.parser import JDParserService
from app.features.jobs.schemas import ParseJDRequest
from app.integrations.ai_provider import (
    AIProviderUnavailableError,
    InvalidAIResponseError,
    JobAIProvider,
)


def test_successful_parse() -> None:
    provider = AsyncMock(spec=JobAIProvider)
    provider.extract_job.return_value = {"title": "Python Developer"}
    provider.generate_linkedin_post.return_value = "  Hiring Python developers.  "
    request = ParseJDRequest(raw_jd="Hiring a Python developer.")
    result = asyncio.run(JDParserService(provider).parse(request))
    assert result.job.title == "Python Developer"
    assert result.job.requirements.experience.min_years is None
    assert result.linkedin_post == "Hiring Python developers."
    assert result.raw_input == request
    assert result.raw_input is not request
    provider.extract_job.assert_awaited_once_with(request)
    provider.generate_linkedin_post.assert_awaited_once_with(result.job)


@pytest.mark.parametrize(
    "extracted",
    [
        None,
        [],
        {},
        {"title": " "},
        {"unexpected": True},
        {"requirements": {"experience": {"min_years": -1}}},
        {"requirements": {"experience": {"min_years": 5, "max_years": 2}}},
        {"requirements": {"experience": {"min_years": "3"}}},
        {"requirements": {"experience": {"max_years": float("inf")}}},
        {"requirements": {"qualifications": [" "]}},
        {"skillset": {"required": "Python"}},
        {"skillset": {"preferred": [" "]}},
    ],
)
def test_invalid_extraction_stops_pipeline(extracted: object) -> None:
    provider = AsyncMock(spec=JobAIProvider)
    provider.extract_job.return_value = extracted
    request = ParseJDRequest(raw_jd="Hiring a Python developer.")
    with pytest.raises(InvalidAIResponseError):
        asyncio.run(JDParserService(provider).parse(request))
    provider.generate_linkedin_post.assert_not_awaited()


def test_extraction_cannot_mutate_original_input() -> None:
    provider = AsyncMock(spec=JobAIProvider)
    request = ParseJDRequest(raw_jd="Python preferred.", skills=["Python"])
    original = request.model_copy(deep=True)

    async def mutate_input(source: ParseJDRequest) -> dict[str, JsonValue]:
        source.raw_jd = "Invented requirements"
        source.skills.append("PhD")
        return {"skillset": {"preferred": ["Python"]}}

    provider.extract_job.side_effect = mutate_input
    provider.generate_linkedin_post.return_value = "Hiring. Python preferred."
    result = asyncio.run(JDParserService(provider).parse(request))
    assert request == original
    assert result.raw_input == original
    assert result.job.skillset.required == []
    assert result.job.skillset.preferred == ["Python"]


def test_extraction_timeout_stops_pipeline() -> None:
    provider = AsyncMock(spec=JobAIProvider)
    error = TimeoutError()
    provider.extract_job.side_effect = error
    request = ParseJDRequest(raw_jd="Hiring a Python developer.")
    with pytest.raises(AIProviderUnavailableError) as raised:
        asyncio.run(JDParserService(provider).parse(request))
    assert raised.value.__cause__ is error
    provider.generate_linkedin_post.assert_not_awaited()
