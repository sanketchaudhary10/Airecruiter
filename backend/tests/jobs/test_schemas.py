from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.features.jobs.schemas import (
    ExperienceRequirement,
    SavedJobResponse,
    StructuredJob,
)


def test_missing_information_stays_unknown() -> None:
    job = StructuredJob()
    assert job.title is None
    assert job.company is None
    assert job.location is None
    assert job.requirements.experience.min_years is None
    assert job.requirements.experience.max_years is None


def test_nested_defaults_are_independent() -> None:
    first = StructuredJob()
    second = StructuredJob()
    first.skillset.required.append("Python")
    first.requirements.qualifications.append("Relevant qualification")
    first.metadata["source"] = "synthetic"
    assert second.skillset.required == []
    assert second.requirements.qualifications == []
    assert second.metadata == {}


@pytest.mark.parametrize("field", ["min_years", "max_years"])
@pytest.mark.parametrize("value", [-1, float("nan"), float("inf"), -float("inf")])
def test_invalid_experience_values(field: str, value: float) -> None:
    with pytest.raises(ValidationError):
        ExperienceRequirement.model_validate({field: value})


@pytest.mark.parametrize(
    "field, value",
    [
        ("id", "not-a-uuid"),
        ("created_at", "2026-10-12T09:00:00"),
    ],
)
def test_invalid_saved_record_fields(field: str, value: str) -> None:
    payload = {
        "job": {},
        "linkedin_post": "Hiring Python developers.",
        "raw_input": {"raw_jd": "Hiring Python developers."},
        "id": str(uuid4()),
        "created_at": "2026-10-12T09:00:00Z",
    }
    payload[field] = value
    with pytest.raises(ValidationError) as raised:
        SavedJobResponse.model_validate(payload)
    assert any(error["loc"] == (field,) for error in raised.value.errors())