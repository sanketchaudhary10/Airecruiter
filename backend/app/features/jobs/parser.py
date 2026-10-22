from pydantic import ValidationError
from app.features.jobs.grounding import validate_extraction, record_missing_information

from app.features.jobs.linkedin_post import LinkedInPostService
from app.features.jobs.schemas import (
    ParseJDRequest,
    ParseJDResponse,
    StructuredJob,
)
from app.integrations.ai_provider import (
    AIProviderUnavailableError,
    InvalidAIResponseError,
    JobAIProvider,
)

class JDParserService:
    def __init__(self, provider: JobAIProvider) -> None:
        self._provider = provider
        self._post_service = LinkedInPostService(provider)

    async def parse(self, request: ParseJDRequest) -> ParseJDResponse:
        raw_input = request.model_copy(deep=True)
        try:
            extracted = await self._provider.extract_job(
                raw_input.model_copy(deep=True)
            )
        except TimeoutError as exc:
            raise AIProviderUnavailableError(
                "Job extraction timed out."
            ) from exc

        if not isinstance(extracted, dict) or not extracted:
            raise InvalidAIResponseError(
                "Job extraction must return a nonempty JSON object."
            )

        try:
            job = StructuredJob.model_validate(extracted, strict=True)
            validate_extraction(job, raw_input)
            record_missing_information(job)
        except (ValidationError, ValueError) as exc:
            raise InvalidAIResponseError(
                "The AI provider returned invalid job fields."
            ) from exc

        post = await self._post_service.generate(job)
        return ParseJDResponse(
            job=job,
            linkedin_post=post,
            raw_input=raw_input,
        )
