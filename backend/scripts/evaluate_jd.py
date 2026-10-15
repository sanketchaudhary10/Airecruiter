"""Evaluate synthetic JD cases manually, only after paid calls are approved.

From backend/: python -m scripts.evaluate_jd --help
The CLI requires --allow-paid-ai and an explicit output path. It never reads
or writes the application database. Reference checks are a limited rubric;
passing them still requires human review of the actual model output.
"""

import argparse
import asyncio
import json
from pathlib import Path
from typing import TypedDict

from pydantic import JsonValue

from app.core.config import get_settings
from app.features.jobs.parser import JDParserService
from app.features.jobs.schemas import ParseJDRequest, ParseJDResponse, StructuredJob
from app.integrations.ai_provider import (
    AIProviderError,
    AIProviderUnavailableError,
    JobAIProvider,
    UnconfiguredJobAIProvider,
    get_job_ai_provider,
)


class QualityCase(TypedDict):
    id: str
    input: dict[str, JsonValue]
    expected_job: dict[str, JsonValue]
    post: str
    post_contains: list[str]
    post_excludes: list[str]


def reference_issues(case: QualityCase, result: ParseJDResponse) -> list[str]:
    """Compare supplied facts and post fragments, beyond schema validity.

    Exact wording checks can flag valid paraphrases for review. They cannot
    detect every invented fact, omission, or misleading requirement.
    """
    expected = StructuredJob.model_validate(case["expected_job"]).model_dump()
    actual = result.job.model_dump()
    issues = [f"job.{field}" for field, value in expected.items() if actual[field] != value]
    for fragment in case["post_contains"]:
        if fragment.casefold() not in result.linkedin_post.casefold():
            issues.append(f"post missing: {fragment}")
    for fragment in case["post_excludes"]:
        if fragment.casefold() in result.linkedin_post.casefold():
            issues.append(f"post unsupported: {fragment}")
    return issues


async def evaluate_cases(
    cases: list[QualityCase], provider: JobAIProvider,
) -> list[dict[str, JsonValue]]:
    # Validate all synthetic inputs before spending any API calls.
    requests = [ParseJDRequest.model_validate(case["input"]) for case in cases]
    for case in cases:
        StructuredJob.model_validate(case["expected_job"])
    results: list[dict[str, JsonValue]] = []
    service = JDParserService(provider)
    unavailable = False
    for case, request in zip(cases, requests, strict=True):
        if unavailable:
            results.append({"id": case["id"], "status": "not_run"})
            continue
        try:
            parsed = await service.parse(request)
        except AIProviderError as exc:
            # Stop after an availability failure to avoid repeatedly billing
            # against an unreachable/misconfigured provider. Never report raw
            # exception text, credentials, or HTTP diagnostics.
            unavailable = isinstance(exc, AIProviderUnavailableError)
            results.append({
                "id": case["id"], "status": "error", "error": type(exc).__name__,
            })
            continue
        issues = reference_issues(case, parsed)
        results.append({
            "id": case["id"],
            "status": "needs_review" if issues else "passed_reference_checks",
            "issues": issues,
            "result": parsed.model_dump(mode="json"),
        })
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--allow-paid-ai", action="store_true",
        help="Explicitly authorize paid calls for this manual run (up to two per case).",
    )
    parser.add_argument("--output", type=Path, required=True, help="New JSON report path.")
    args = parser.parse_args(argv)
    if not args.allow_paid_ai:
        parser.error("Paid evaluation requires explicit approval and --allow-paid-ai.")
    provider = get_job_ai_provider()
    if isinstance(provider, UnconfiguredJobAIProvider):
        parser.error("Configure AI_PROVIDER, AI_MODEL, and OPENAI_API_KEY first.")
    case_path = Path(__file__).resolve().parents[1] / "tests/jobs/fixtures/jd_quality_cases.json"
    cases: list[QualityCase] = json.loads(case_path.read_text(encoding="utf-8"))
    # Reserve a new report before calling AI; avoid paying for a run whose
    # results cannot be written, or overwriting a previous evaluation.
    with args.output.open("x", encoding="utf-8") as report:
        results = asyncio.run(evaluate_cases(cases, provider))
        json.dump({
            "provider": get_settings().ai_provider,
            "model": get_settings().ai_model,
            "requires_human_review": True,
            "cases": results,
        }, report, indent=2, ensure_ascii=False, allow_nan=False)
        report.write("\n")
    return 0 if all(case["status"] == "passed_reference_checks" for case in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
