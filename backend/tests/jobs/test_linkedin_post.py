import asyncio
from unittest.mock import AsyncMock

import pytest

from app.features.jobs.linkedin_post import LinkedInPostService
from app.features.jobs.schemas import StructuredJob
from app.integrations.ai_provider import (
    AIProviderUnavailableError,
    InvalidAIResponseError,
    JobAIProvider,
)


def test_valid_post_is_trimmed() -> None:
    provider = AsyncMock(spec=JobAIProvider)
    provider.generate_linkedin_post.return_value = "  Hiring Python developers.  "
    job = StructuredJob(title="Python Developer")
    result = asyncio.run(LinkedInPostService(provider).generate(job))
    assert result == "Hiring Python developers."
    provider.generate_linkedin_post.assert_awaited_once_with(job)


def test_provider_cannot_mutate_validated_job() -> None:
    provider = AsyncMock(spec=JobAIProvider)
    job = StructuredJob.model_validate({
        "title": "Developer", "skillset": {"preferred": ["Python"]},
        "metadata": {"source": {"note": "Supplied facts"}},
    })
    original = job.model_copy(deep=True)

    async def mutate_source(source: StructuredJob) -> str:
        source.title = "Invented title"
        source.skillset.required.append("PhD")
        source.metadata["source"]["note"] = "Invented facts"
        return "Hiring a Developer. Python preferred."

    provider.generate_linkedin_post.side_effect = mutate_source
    result = asyncio.run(LinkedInPostService(provider).generate(job))
    assert result == "Hiring a Developer. Python preferred."
    assert job == original
    assert provider.generate_linkedin_post.await_args.args[0] is not job


@pytest.mark.parametrize("post", ["", "   ", None, 123, b"Hiring"])
def test_invalid_post_is_rejected(post: object) -> None:
    provider = AsyncMock(spec=JobAIProvider)
    provider.generate_linkedin_post.return_value = post
    with pytest.raises(InvalidAIResponseError):
        asyncio.run(LinkedInPostService(provider).generate(StructuredJob()))


@pytest.mark.parametrize(
    "error, expected_type",
    [
        (TimeoutError(), AIProviderUnavailableError),
        (AIProviderUnavailableError("Offline"), AIProviderUnavailableError),
        (InvalidAIResponseError("Bad response"), InvalidAIResponseError),
    ],
)
def test_provider_errors(
    error: Exception, expected_type: type[Exception]
) -> None:
    provider = AsyncMock(spec=JobAIProvider)
    provider.generate_linkedin_post.side_effect = error
    with pytest.raises(expected_type) as raised:
        asyncio.run(LinkedInPostService(provider).generate(StructuredJob()))
    if isinstance(error, TimeoutError):
        assert raised.value.__cause__ is error
    else:
        assert raised.value is error
