"""Conservative source checks, not a claim of general semantic verification.

Extraction must copy factual phrases. Posts may use prose, but contacts,
experience bounds, credentials and requirement lists must remain supported.
"""
import re
import unicodedata

from .schemas import ParseJDRequest, StructuredJob


def normalized(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"\s+", " ", value.translate(str.maketrans("–—−’", "---'"))).strip()


def source_text(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return "\n".join(source_text(item) for item in value.values())
    if isinstance(value, list):
        return "\n".join(source_text(item) for item in value)
    return ""


def supported(phrase: str, source: str) -> bool:
    # Permit a pluralized final word, while avoiding Python matching Pythonista.
    return bool(re.search(r"(?<!\w)" + re.escape(normalized(phrase)) + r"s?(?!\w)", normalized(source)))


def experience_bounds(text: str) -> tuple[float | None, float | None] | None:
    text = normalized(text)
    number = r"(\d+(?:\.\d+)?)"
    if re.search(r"\b(?:no|zero) (?:prior |previous )?experience", text):
        return 0, None
    match = re.search(number + r"\s*(?:-|to)\s*" + number + r"\s*(?:years?|yrs?)\b", text)
    if match:
        return float(match[1]), float(match[2])
    match = re.search(r"(?:up to|at most|maximum(?: of)?)\s+" + number + r"\s*(?:years?|yrs?)\b", text)
    if match:
        return None, float(match[1])
    match = re.search(r"(?:at least|minimum(?: of)?)\s+" + number + r"\s*(?:years?|yrs?)\b", text)
    if match:
        return float(match[1]), None
    match = re.search(number + r"\s*\+\s*(?:years?|yrs?)\b", text)
    if match:
        return float(match[1]), None
    match = re.search(number + r"\s*(?:years?|yrs?)\b", text)
    if match:
        return float(match[1]), float(match[1])
    return None


def validate_extraction(job: StructuredJob, request: ParseJDRequest) -> None:
    ambiguous = {item.field.removeprefix("requirements.") for item in job.requirements.ambiguities}
    for name in ("title", "company", "location"):
        supplied, extracted = getattr(request, name), getattr(job, name)
        if name in ambiguous:
            if extracted is not None:
                raise ValueError("An ambiguous scalar must remain unknown.")
        elif supplied:
            if extracted is not None and normalized(extracted) != normalized(supplied):
                raise ValueError("Explicit hiring fields must not be replaced.")
            setattr(job, name, supplied)
    for name in ("responsibilities", "qualifications"):
        if name not in ambiguous:
            values = getattr(job.requirements, name)
            values.extend(value for value in getattr(request, name) if value not in values)
    if "application_details" not in ambiguous:
        for name, supplied in request.application_details.model_dump().items():
            extracted = getattr(job.requirements.application_details, name)
            if supplied:
                if extracted is not None and normalized(extracted) != normalized(supplied):
                    raise ValueError("Explicit application details must not be replaced.")
                setattr(job.requirements.application_details, name, supplied)
    elif job.requirements.application_details.has_method():
        raise ValueError("An ambiguous application method must remain unknown.")
    if request.experience is not None and job.requirements.experience.model_dump() == {"min_years": None, "max_years": None, "text": None} and "experience" not in ambiguous:
        job.requirements.experience = request.experience.model_copy(deep=True)
    source = source_text(request.model_dump())
    facts = [job.title, job.company, job.location, *job.skillset.required,
             *job.skillset.preferred, *job.requirements.qualifications,
             *job.requirements.other_requirements, *job.requirements.responsibilities]
    facts.extend(value for value in job.requirements.application_details.model_dump().values() if value)
    for ambiguity in job.requirements.ambiguities:
        if len({normalized(statement) for statement in ambiguity.statements}) < 2:
            raise ValueError("Ambiguous information requires distinct source statements.")
        facts.extend(ambiguity.statements)
    unclassified = job.metadata.get("unclassified_skills", [])
    if not isinstance(unclassified, list) or any(not isinstance(value, str) for value in unclassified):
        raise ValueError("Unclassified skills must be a list of source phrases.")
    facts.extend(unclassified)
    if any(value and not supported(value, source) for value in facts):
        raise ValueError("Extracted facts must be supported by the hiring input.")
    required = {normalized(value) for value in job.skillset.required}
    if required.intersection(normalized(value) for value in job.skillset.preferred):
        raise ValueError("A skill cannot be both required and preferred.")
    for skill in job.skillset.required:
        escaped = re.escape(normalized(skill))
        if re.search(escaped + r"\s+(?:is |are )?(?:preferred|optional|nice.to.have)\b", normalized(source)):
            raise ValueError("A preferred skill cannot become required.")
        # A bare skills list supplies no evidence of a mandatory requirement.
        if skill in request.skills and not supported(skill, "\n".join(filter(None, [request.raw_jd, *request.requirements, request.additional_info]))):
            raise ValueError("Unclassified skills cannot become mandatory.")
    experience = job.requirements.experience
    if experience.text and not supported(experience.text, source):
        raise ValueError("Experience wording must come from the source.")
    actual = (experience.min_years, experience.max_years)
    if actual != (None, None):
        if request.experience is not None:
            expected = (request.experience.min_years, request.experience.max_years)
        else:
            expected = experience_bounds(experience.text or source)
        if expected is None or actual != expected:
            raise ValueError("Experience bounds must preserve the supplied range and qualifiers.")


def record_missing_information(job: StructuredJob) -> None:
    fields = {
        "title": job.title, "company": job.company, "location": job.location,
        "skills": job.skillset.required or job.skillset.preferred or job.metadata.get("unclassified_skills"),
        "experience": job.requirements.experience.text or job.requirements.experience.min_years is not None
                      or job.requirements.experience.max_years is not None,
        "qualifications": job.requirements.qualifications,
        "responsibilities": job.requirements.responsibilities,
        "application_details": job.requirements.application_details.has_method(),
    }
    job.requirements.missing_fields = [name for name, value in fields.items() if not value]


CONTACT = re.compile(r"https?://[^\s<>]+|www\.[^\s<>]+|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", re.I)
CTA = re.compile(r"\b(?:apply|submit|send|email|contact|dm|message|click|visit|register|call|upload)\b", re.I)
EXPERIENCE_CLAIM = re.compile(
    r"(?:(?:at least|up to|at most|minimum(?: of)?|maximum(?: of)?)\s+)?"
    r"\d+(?:\.\d+)?\s*(?:\+|(?:-|to)\s*\d+(?:\.\d+)?)?\s*(?:years?|yrs?)\b",
    re.I,
)


def validate_post(post: str, job: StructuredJob) -> None:
    if len(post) > 3_000:
        raise ValueError("LinkedIn post exceeds 3000 characters.")
    application = job.requirements.application_details
    included_facts = [job.title, job.company, job.location, *job.skillset.required,
                      *job.skillset.preferred, *job.requirements.qualifications,
                      *job.requirements.other_requirements, *job.requirements.responsibilities]
    if any(value and not supported(value, post) for value in included_facts):
        raise ValueError("The post omits a supplied job field or requirement.")
    allowed_contacts = {match.group().rstrip(".,;!?)").casefold()
                        for match in CONTACT.finditer(source_text(application.model_dump()))}
    if any(match.group().rstrip(".,;!?)").casefold() not in allowed_contacts for match in CONTACT.finditer(post)):
        raise ValueError("The post contains an unsupported application contact.")
    if CTA.search(post) and allowed_contacts and not any(contact in post.casefold() for contact in allowed_contacts):
        raise ValueError("The application call to action omits the supplied contact.")
    if not application.has_method():
        for sentence in re.split(r"[\n.!]", post):
            if CTA.search(sentence) and not supported(sentence.strip(), source_text(job.requirements.responsibilities)):
                raise ValueError("An application call to action requires a supplied application method.")
    if re.search(r"\b(?:dm|message|comment)\b", post, re.I) and not re.search(
        r"\b(?:dm|message|comment)\b", application.instructions or "", re.I
    ):
        raise ValueError("The post invents an application channel.")
    facts = source_text({
        "title": job.title, "skills": job.skillset.model_dump(),
        "requirements": job.requirements.model_dump(exclude={"missing_fields", "ambiguities"}),
    })
    for credential in re.findall(r"\b(?:Ph\.?D\.?|MSc|BSc|MBA|bachelor\w*|master\w*|doctorate|degree|certification)\b", post, re.I):
        if not supported(credential, facts):
            raise ValueError("The post invents a qualification.")
    for marker in ("salary", "benefits", "remote", "visa", "sponsorship"):
        if re.search(r"\b" + marker + r"\b", post, re.I) and not supported(marker, source_text(job.model_dump())):
            raise ValueError("The post introduces an unsupported employment claim.")
    for claim in EXPERIENCE_CLAIM.finditer(normalized(post)):
        if experience_bounds(claim.group()) != (job.requirements.experience.min_years, job.requirements.experience.max_years):
            raise ValueError("The post changes the experience requirement.")
    for amount in re.findall(r"[$£€]\s*\d[\d,.]*(?:\s*[kKmM])?", post):
        if not supported(amount, source_text(job.model_dump())):
            raise ValueError("The post invents compensation.")
    # Explicit requirement lists must copy supported phrases, with their labels.
    for match in re.finditer(r"(?:^|[\n.!])\s*(required|mandatory|must have|preferred|qualifications?|requirements?)\s*:\s*([^\n.!]+)", post, re.I):
        category, content = match.groups()
        allowed = facts
        if category.casefold() in {"required", "mandatory", "must have"}:
            allowed = source_text([*job.skillset.required, *job.requirements.qualifications, *job.requirements.other_requirements])
        for phrase in re.split(r",|;|\band\b", content):
            if phrase.strip() and not supported(phrase.strip(), allowed):
                raise ValueError("The post contains an unsupported requirement or category.")
    for match in re.finditer(r"\b(?:must (?:have|know|hold|possess)|we require|you (?:need|require))\s+([^\n.!]+)", post, re.I):
        for phrase in re.split(r",|;|\band\b", match[1]):
            allowed = source_text([*job.skillset.required, *job.requirements.qualifications, *job.requirements.other_requirements])
            if phrase.strip() and not supported(phrase.strip(), allowed):
                raise ValueError("The post introduces an unsupported mandatory requirement.")
