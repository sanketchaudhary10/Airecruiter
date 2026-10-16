"""Versioned JSON contract, portable to a PostgreSQL/Supabase JSONB document."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Evidence(Model):
    page: int | None = None
    line: int | None = None
    text: str
    method: str
    word_ids: list[int] = Field(default_factory=list)
    bbox: tuple[float, float, float, float] | None = None
    coordinate_system: str | None = None


class DecisionOption(Model):
    value: str
    score: int
    signals: list[str] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)


class ExtractionDecision(Model):
    field: str
    selected: str | None = None
    status: Literal['selected','ambiguous','review']
    reason: str
    alternatives: list[DecisionOption] = Field(default_factory=list)


class Warning(Model):
    code: str
    message: str
    field: str | None = None


class PartialDate(Model):
    value: str | None = None
    precision: Literal["month", "year", "present", "unknown"] = "unknown"
    raw: str


class Experience(Model):
    is_seasonal: bool = False
    date_context: str | None = None
    title: str | None = None
    company: str | None = None
    location: str | None = None
    start_date: PartialDate | None = None
    end_date: PartialDate | None = None
    is_current: bool = False
    description: list[str] = Field(default_factory=list)
    raw_text: str
    evidence: list[Evidence] = Field(default_factory=list)
    needs_review: bool = False


class Education(Model):
    end_date_expected: bool = False
    coursework: list[str] = Field(default_factory=list)
    institution: str | None = None
    degree: str | None = None
    field_of_study: str | None = None
    location: str | None = None
    start_date: PartialDate | None = None
    end_date: PartialDate | None = None
    grade: str | None = None
    raw_text: str
    evidence: list[Evidence] = Field(default_factory=list)


class Project(Model):
    name: str
    technologies: list[str] = Field(default_factory=list)
    description: list[str] = Field(default_factory=list)
    raw_text: str
    evidence: list[Evidence] = Field(default_factory=list)
    needs_review: bool = False


class Skill(Model):
    name: str
    category: str
    evidence: list[Evidence] = Field(default_factory=list)


class Contact(Model):
    emails: list[str] = Field(default_factory=list)
    phones: list[str] = Field(default_factory=list)
    links: list[str] = Field(default_factory=list)


class Candidate(Model):
    full_name: str | None = None
    headline: str | None = None
    location: str | None = None
    summary: str | None = None
    contact: Contact = Field(default_factory=Contact)


class ExperienceTotal(Model):
    stated_years: float | None = None
    stated_qualifier: str | None = None
    calculated_months: int | None = None
    calculated_years: float | None = None
    range_min_months: int | None = None
    range_max_months: int | None = None
    as_of: str
    included_roles: int = 0
    excluded_roles: int = 0
    method: str = "Union of dated work intervals; calendar months inclusive; no overlap double-counting. Year-only dates produce bounds, not an exact total. Seasonal roles without actual working months are excluded."
    is_complete: bool = False


class LayoutWord(Model):
    id: int
    text: str
    bbox: tuple[float, float, float, float]
    font_name: str
    font_size: float
    bold_hint: bool = False
    upright: bool = True


class TextPage(Model):
    page: int
    text: str
    method: str
    width: float | None = None
    height: float | None = None
    words: list[LayoutWord] = Field(default_factory=list)
    coordinate_system: str | None = None


class Extraction(Model):
    pages: list[TextPage] = Field(default_factory=list)
    links: list[str] = Field(default_factory=list)
    warnings: list[Warning] = Field(default_factory=list)
    needs_ocr: bool = False


class Source(Model):
    filename: str
    sha256: str
    size_bytes: int
    format: str
    stored_path: str


class ParseMetadata(Model):
    engine: str = "local_rules"
    parser_version: str
    language_scope: str = "English section labels; Unicode text preserved"
    status: Literal["parsed", "needs_review", "needs_ocr"]
    created_at: str
    warnings: list[Warning] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    verified: bool = False


class ResumeRecord(Model):
    id: str
    schema_version: str
    source: Source
    candidate: Candidate
    skills: list[Skill] = Field(default_factory=list)
    experience: list[Experience] = Field(default_factory=list)
    activities: list[Experience] = Field(default_factory=list)
    research_experience: list[Experience] = Field(default_factory=list)
    leadership_experience: list[Experience] = Field(default_factory=list)
    experience_total: ExperienceTotal
    education: list[Education] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
    project_records: list[Project] = Field(default_factory=list)
    projects: list[str] = Field(default_factory=list)
    languages: list[str] = Field(default_factory=list)
    sections: dict[str, list[str]] = Field(default_factory=dict)
    field_evidence: dict[str, list[Evidence]] = Field(default_factory=dict)
    document_links: list[str] = Field(default_factory=list)
    extraction_decisions: list[ExtractionDecision] = Field(default_factory=list)
    raw_text: str
    pages: list[TextPage]
    parsing: ParseMetadata
