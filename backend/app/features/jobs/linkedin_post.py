from pydantic import TypeAdapter, ValidationError
from app.features.jobs.grounding import validate_post

from app.features.jobs.schemas import NonEmptyText, StructuredJob
from app.integrations.ai_provider import (
    AIProviderUnavailableError,
    InvalidAIResponseError,
    JobAIProvider,
)


_post_text_adapter = TypeAdapter(NonEmptyText)


class LinkedInPostService:
    def __init__(self, provider: JobAIProvider) -> None:
        self._provider = provider

    async def generate(self, job: StructuredJob) -> str:
        try:
            # Provider code must not change the validated extraction returned
            # to the caller or subsequently saved to the database.
            post = await self._provider.generate_linkedin_post(job.model_copy(deep=True))
        except TimeoutError as exc:
            raise AIProviderUnavailableError(
                "LinkedIn post generation timed out."
            ) from exc

        try:
            post = _post_text_adapter.validate_python(post, strict=True)
            validate_post(post, job)
            return post
        except (ValidationError, ValueError) as exc:
            raise InvalidAIResponseError(
                "The AI provider returned invalid LinkedIn post content."
            ) from exc
