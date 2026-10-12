from typing import Annotated, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    model_validator,
)


NonEmptyText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1)
]


class JobSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ParseJDRequest(JobSchema):
    raw_jd: NonEmptyText | None = None
    skills: list[NonEmptyText] = Field(default_factory=list)
    requirements: list[NonEmptyText] = Field(default_factory=list)
    company: NonEmptyText | None = None
    location: NonEmptyText | None = None
    additional_info: NonEmptyText | None = None

    @model_validator(mode="after")
    def require_job_input(self) -> Self:
        if not (self.raw_jd or self.skills or self.requirements):
            raise ValueError(
                "Provide raw_jd, at least one skill, or at least one requirement."
            )
        return self

class SkillSet(JobSchema):
    required: list[NonEmptyText] = Field(default_factory=list)
    preferred: list[NonEmptyText] = Field(default_factory=list)


class ExperienceRequirement(JobSchema):
    min_years: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    max_years: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    text: NonEmptyText | None = None

    @model_validator(mode="after")
    def validate_range(self) -> Self:
        if self.min_years is not None and self.max_years is not None:
            if self.max_years < self.min_years:
                raise ValueError("max_years must be at least min_years.")
        return self


class JobRequirements(JobSchema):
    experience: ExperienceRequirement = Field(
        default_factory=ExperienceRequirement
    )
    qualifications: list[NonEmptyText] = Field(default_factory=list)
    other_requirements: list[NonEmptyText] = Field(default_factory=list)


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