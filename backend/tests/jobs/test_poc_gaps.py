"""Source grounding and additive Job 1 input contracts, with synthetic AI only."""
import asyncio
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.features.jobs.parser import JDParserService
from app.features.jobs.linkedin_post import LinkedInPostService
from app.features.jobs.schemas import ParseJDRequest, StructuredJob
from app.integrations.ai_provider import InvalidAIResponseError, JobAIProvider


@pytest.mark.parametrize("payload", [
    {"raw_jd": "x" * 50_001},
    {"raw_jd": "x" * 50_000, "additional_info": "y" * 50_000},
    {"skills": ["Python"] * 101},
    {"title": "x" * 2_001},
    {"responsibilities": "Build APIs"},
    {"qualifications": [123]},
    {"title": "Developer", "application_details": {"url": "javascript:alert(1)"}},
    {"title": "Developer", "application_details": {"url": "https://user:password@example.com/"}},
    {"title": "Developer", "application_details": {"email": "invalid"}},
    {"experience": {}},
    {"title": "Developer", "experience": {"min_years": True}},
    {"title": "Developer", "experience": {"min_years": "3"}},
])
def test_invalid_or_oversized_input_is_rejected(payload):
    with pytest.raises(ValidationError):
        ParseJDRequest.model_validate(payload)


def parse(request, extracted, post="Hiring a Developer."):
    provider = AsyncMock(spec=JobAIProvider)
    provider.extract_job.return_value = extracted
    provider.generate_linkedin_post.return_value = post
    return asyncio.run(JDParserService(provider).parse(ParseJDRequest.model_validate(request)))


@pytest.mark.parametrize("extracted", [
    {"title": "Developer", "requirements": {"qualifications": ["PhD"]}},
    {"title": "Developer", "skillset": {"required": ["Rust"]}},
    {"title": "Developer", "requirements": {"responsibilities": ["Lead the finance team"]}},
    {"title": "Developer", "requirements": {"application_details": {"email": "invented@example.com"}}},
    {"title": "Developer", "requirements": {"experience": {"min_years": 5}}},
    {"title": "Developer", "requirements": {"experience": {"min_years": 2, "max_years": 5, "text": "At least 2 years"}}},
    {"title": "Developer", "skillset": {"required": ["Python"]}},
])
def test_schema_valid_inventions_and_strengthened_requirements_are_rejected(extracted):
    with pytest.raises(InvalidAIResponseError):
        parse({"raw_jd": "Developer. Python preferred. At least 2 years."}, extracted)


def test_uncategorized_skill_cannot_become_mandatory():
    with pytest.raises(InvalidAIResponseError):
        parse({"skills": ["Python"]}, {"skillset": {"required": ["Python"]}})


def test_explicit_fields_survive_omission_and_missing_fields_are_calculated():
    result = parse({
        "title": "Developer", "company": "Example Labs", "responsibilities": ["Build APIs"],
        "qualifications": ["MSc"], "application_details": {"url": "https://example.com/jobs"},
    }, {"title": "Developer"}, "Example Labs is hiring a Developer. Build APIs. MSc. Apply at https://example.com/jobs")
    assert result.job.company == "Example Labs"
    assert result.job.requirements.responsibilities == ["Build APIs"]
    assert result.job.requirements.qualifications == ["MSc"]
    assert result.job.requirements.application_details.url == "https://example.com/jobs"
    assert result.job.requirements.missing_fields == ["location", "skills", "experience"]


def test_conflicting_location_is_preserved_and_left_unknown():
    result = parse({"raw_jd": "Developer. Location: Austin. Location: Boston."}, {
        "title": "Developer", "requirements": {"ambiguities": [
            {"field": "location", "statements": ["Location: Austin", "Location: Boston"]},
        ]},
    })
    assert result.job.location is None
    assert "location" in result.job.requirements.missing_fields
    assert len(result.job.requirements.ambiguities) == 1


def test_ambiguity_cannot_be_silently_resolved():
    with pytest.raises(InvalidAIResponseError):
        parse({"raw_jd": "Developer. Location: Austin. Location: Boston."}, {
            "title": "Developer", "location": "Austin", "requirements": {"ambiguities": [
                {"field": "location", "statements": ["Location: Austin", "Location: Boston"]},
            ]},
        })


@pytest.mark.parametrize("post", [
    "Hiring a Developer. Apply now!",
    "Hiring a Developer. Send your resume to invented@example.com",
    "Hiring a Developer. DM me your CV.",
    "Hiring a Developer. Apply at https://invented.example/jobs",
    "Hiring a Developer. PhD required.",
    "Hiring a Developer. Required: Python, Rust.",
    "Hiring a Developer. You must know Rust.",
    "Hiring a Developer. Compensation: $500000.",
    "Hiring a Developer. Experience: at least 5 years.",
    "Hiring a Developer. Remote role with benefits.",
    "x" * 3_001,
])
def test_posts_reject_unsupported_contacts_requirements_and_claims(post):
    provider = AsyncMock(spec=JobAIProvider)
    provider.generate_linkedin_post.return_value = post
    job = StructuredJob.model_validate({"title": "Developer", "skillset": {"required": ["Python"]}})
    with pytest.raises(InvalidAIResponseError):
        asyncio.run(LinkedInPostService(provider).generate(job))


def test_supplied_application_email_is_allowed_but_another_contact_is_rejected():
    job = StructuredJob.model_validate({"requirements": {"application_details": {"email": "jobs@example.com"}}})
    provider = AsyncMock(spec=JobAIProvider)
    provider.generate_linkedin_post.return_value = "Apply by email: jobs@example.com"
    assert asyncio.run(LinkedInPostService(provider).generate(job)) == "Apply by email: jobs@example.com"
    provider.generate_linkedin_post.return_value = "Apply by email: other@example.com"
    with pytest.raises(InvalidAIResponseError):
        asyncio.run(LinkedInPostService(provider).generate(job))


def test_each_experience_claim_is_checked():
    job = StructuredJob.model_validate({"requirements": {"experience": {"min_years": 2}}})
    provider = AsyncMock(spec=JobAIProvider)
    provider.generate_linkedin_post.return_value = "At least 2 years of Python. At least 10 years of SQL."
    with pytest.raises(InvalidAIResponseError):
        asyncio.run(LinkedInPostService(provider).generate(job))


def test_application_verb_in_supplied_responsibilities_is_not_a_cta():
    job = StructuredJob.model_validate({"requirements": {"responsibilities": ["Apply machine learning techniques"]}})
    provider = AsyncMock(spec=JobAIProvider)
    provider.generate_linkedin_post.return_value = "Hiring. Apply machine learning techniques."
    assert asyncio.run(LinkedInPostService(provider).generate(job)) == "Hiring. Apply machine learning techniques."


@pytest.mark.parametrize("job,post", [
    ({"title": "Developer"}, "We are hiring."),
    ({"company": "Example Labs"}, "We are hiring."),
    ({"requirements": {"responsibilities": ["Build APIs"]}}, "We are hiring."),
    ({"requirements": {"application_details": {"email": "jobs@example.com"}}}, "Apply now!"),
])
def test_post_must_include_supplied_fields_and_an_actionable_contact(job, post):
    provider = AsyncMock(spec=JobAIProvider)
    provider.generate_linkedin_post.return_value = post
    with pytest.raises(InvalidAIResponseError):
        asyncio.run(LinkedInPostService(provider).generate(StructuredJob.model_validate(job)))
