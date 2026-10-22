from typing import Annotated, Self
import re
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    model_validator,
    field_validator,
)


NonEmptyText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50_000)
]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2_000)]
TextList = Annotated[list[ShortText], Field(max_length=100)]
MAX_INPUT_CHARS = 100_000


class JobSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ApplicationDetails(JobSchema):
    url: ShortText | None = None
    email: ShortText | None = None
    instructions: ShortText | None = None

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str | None) -> str | None:
        if value is not None:
            url = urlsplit(value)
            if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password:
                raise ValueError("Application URL must be an HTTP(S) URL without credentials.")
        return value

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("Application email must be a valid email address.")
        return value

    def has_method(self) -> bool:
        return any((self.url, self.email, self.instructions))


class SkillSet(JobSchema):
    required: list[NonEmptyText] = Field(default_factory=list)
    preferred: list[NonEmptyText] = Field(default_factory=list)


class ExperienceRequirement(JobSchema):
    min_years: float | None = Field(default=None, ge=0, allow_inf_nan=False, strict=True)
    max_years: float | None = Field(default=None, ge=0, allow_inf_nan=False, strict=True)
    text: NonEmptyText | None = None

    @model_validator(mode="after")
    def validate_range(self) -> Self:
        if self.min_years is not None and self.max_years is not None:
            if self.max_years < self.min_years:
                raise ValueError("max_years must be at least min_years.")
        return self


class ParseJDRequest(JobSchema):
    raw_jd: NonEmptyText | None = None
    title: ShortText | None = None
    skills: TextList = Field(default_factory=list)
    requirements: TextList = Field(default_factory=list)
    qualifications: TextList = Field(default_factory=list)
    responsibilities: TextList = Field(default_factory=list)
    experience: ExperienceRequirement | None = None
    application_details: ApplicationDetails = Field(default_factory=ApplicationDetails)
    company: ShortText | None = None
    location: ShortText | None = None
    additional_info: NonEmptyText | None = None

    @model_validator(mode="after")
    def require_job_input(self) -> Self:
        has_experience = self.experience is not None and any(
            value is not None for value in self.experience.model_dump().values()
        )
        if not (self.raw_jd or self.title or self.skills or self.requirements
                or self.qualifications or self.responsibilities or has_experience):
            raise ValueError("Provide job text, title, skills, responsibilities, or requirements.")
        if len(self.model_dump_json()) > MAX_INPUT_CHARS:
            raise ValueError(f"Combined hiring input exceeds {MAX_INPUT_CHARS} characters.")
        return self


class AmbiguousInformation(JobSchema):
    field: ShortText
    statements: Annotated[list[ShortText], Field(min_length=2, max_length=20)]


class JobRequirements(JobSchema):
    experience: ExperienceRequirement = Field(
        default_factory=ExperienceRequirement
    )
    qualifications: list[NonEmptyText] = Field(default_factory=list)
    other_requirements: list[NonEmptyText] = Field(default_factory=list)
    # These additions live in the existing requirements JSONB column. No DDL is needed.
    responsibilities: TextList = Field(default_factory=list)
    application_details: ApplicationDetails = Field(default_factory=ApplicationDetails)
    missing_fields: TextList = Field(default_factory=list)
    ambiguities: Annotated[list[AmbiguousInformation], Field(max_length=100)] = Field(default_factory=list)


class StructuredJob(JobSchema):
    title: NonEmptyText | None = None
    company: NonEmptyText | None = None
    location: NonEmptyText | None = None
    skillset: SkillSet = Field(default_factory=SkillSet)
    requirements: JobRequirements = Field(default_factory=JobRequirements)
    metadata: dict[str, JsonValue] = Field(default_factory=dict)


class ParseJDResponse(JobSchema):
    job: StructuredJob
    linkedin_post: NonEmptyText
    raw_input: ParseJDRequest


class SaveJDRequest(ParseJDResponse):
    s3_key: NonEmptyText | None = None


class SavedJobResponse(SaveJDRequest):
    id: UUID
    created_at: AwareDatetime
