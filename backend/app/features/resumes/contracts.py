"""Versioned application response, separate from extraction diagnostics."""
from copy import deepcopy
from pydantic import Field, create_model
from .models import (Model, Candidate, Experience, Education, Project, Skill, Source,
                     ExperienceTotal, ParseMetadata, ResumeRecord)


def compact_type(name, original, excluded):
    return create_model(name, __base__=Model, **{
        key: (field.annotation, deepcopy(field))
        for key, field in original.model_fields.items() if key not in excluded})


CompactSkill = compact_type('CompactSkill', Skill, {'evidence'})
CompactExperience = compact_type('CompactExperience', Experience, {'evidence','raw_text'})
CompactEducation = compact_type('CompactEducation', Education, {'evidence','raw_text'})
CompactProject = compact_type('CompactProject', Project, {'evidence','raw_text'})
CompactSource = compact_type('CompactSource', Source, {'stored_path'})


class CandidateDocument(Model):
    contract_version: str = '1.0'
    id: str
    schema_version: str
    source: CompactSource
    candidate: Candidate
    skills: list[CompactSkill]
    experience: list[CompactExperience]
    research_experience: list[CompactExperience]
    leadership_experience: list[CompactExperience]
    activities: list[CompactExperience]
    experience_total: ExperienceTotal
    education: list[CompactEducation]
    projects: list[CompactProject]
    certifications: list[str]
    languages: list[str]
    parsing: ParseMetadata


class ParseResponse(Model):
    persisted: bool
    created: bool
    document: CandidateDocument
    diagnostics_url: str | None = None


def candidate_document(record: ResumeRecord) -> CandidateDocument:
    source=record.model_dump(mode='json')
    output={key:source[key] for key in CandidateDocument.model_fields
            if key in source and key not in ('projects',)}
    output['source'].pop('stored_path',None)
    for key in ('skills','experience','education','research_experience','leadership_experience','activities'):
        for item in output[key]:
            item.pop('evidence',None)
            item.pop('raw_text',None)
    output['projects']=[p.model_dump(exclude={'evidence','raw_text'}) for p in record.project_records]
    return CandidateDocument.model_validate(output)
