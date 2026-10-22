import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.integrations.ai_provider import (
    AIProviderUnavailableError,
    InvalidAIResponseError,
    JobAIProvider,
    OpenAIJobAIProvider,
)
from scripts.evaluate_jd import QualityCase, evaluate_cases, main


CASES: list[QualityCase] = json.loads(
    (Path(__file__).parent / "fixtures/jd_quality_cases.json").read_text(encoding="utf-8")
)


def test_evaluation_exercises_adapter_with_all_reference_cases() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        index = len(seen)
        seen.append(request)
        case = CASES[index // 2]
        text = json.dumps(case["expected_job"]) if index % 2 == 0 else case["post"]
        return httpx.Response(200, json={
            "status": "completed", "output": [{
                "type": "message", "role": "assistant", "status": "completed",
                "content": [{"type": "output_text", "text": text}],
            }],
        })

    provider = OpenAIJobAIProvider(Settings(
        ai_provider="openai", ai_model="gpt-6-astra",
        openai_api_key="synthetic-test-key", _env_file=None,
    ), transport=httpx.MockTransport(handle))
    results = asyncio.run(evaluate_cases(CASES, provider))
    assert len(seen) == 14
    assert len(results) == 7
    assert all(result["status"] == "passed_reference_checks" for result in results)
    for case, result in zip(CASES, results, strict=True):
        assert result["id"] == case["id"]
        assert result["issues"] == []
        assert result["result"]["raw_input"]["raw_jd"] == case["input"].get("raw_jd")


def test_evaluation_rejects_schema_valid_inventions() -> None:
    provider = AsyncMock(spec=JobAIProvider)
    provider.extract_job.return_value = {"title": "Developer", "company": "Invented"}
    provider.generate_linkedin_post.return_value = CASES[0]["post"]
    results = asyncio.run(evaluate_cases(CASES[:1], provider))
    assert results[0]["status"] == "error"
    assert results[0]["error"] == "InvalidAIResponseError"
    provider.generate_linkedin_post.assert_not_awaited()


def test_evaluation_stops_after_unavailable_provider() -> None:
    provider = AsyncMock(spec=JobAIProvider)
    provider.extract_job.side_effect = AIProviderUnavailableError("private diagnostics")
    results = asyncio.run(evaluate_cases(CASES, provider))
    assert results[0] == {
        "id": CASES[0]["id"], "status": "error", "error": "AIProviderUnavailableError",
    }
    assert all(result["status"] == "not_run" for result in results[1:])
    provider.extract_job.assert_awaited_once()
    assert "private" not in json.dumps(results)


def test_evaluation_records_invalid_output() -> None:
    provider = AsyncMock(spec=JobAIProvider)
    provider.extract_job.side_effect = InvalidAIResponseError("private diagnostics")
    results = asyncio.run(evaluate_cases(CASES[:1], provider))
    assert results[0]["error"] == "InvalidAIResponseError"
    assert "private" not in json.dumps(results)


def test_evaluation_validates_all_inputs_before_ai() -> None:
    provider = AsyncMock(spec=JobAIProvider)
    invalid = {**CASES[1], "input": {}}
    with pytest.raises(ValidationError):
        asyncio.run(evaluate_cases([CASES[0], invalid], provider))
    provider.extract_job.assert_not_awaited()


def test_cli_requires_explicit_paid_opt_in(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as raised:
        main(["--output", str(tmp_path / "report.json")])
    assert raised.value.code == 2
    assert not (tmp_path / "report.json").exists()


def test_cli_rejects_unconfigured_provider(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as raised:
        main(["--allow-paid-ai", "--output", str(tmp_path / "report.json")])
    assert raised.value.code == 2


def test_cli_writes_report_with_mock_provider(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    provider = AsyncMock(spec=JobAIProvider)
    provider.extract_job.side_effect = [case["expected_job"] for case in CASES]
    provider.generate_linkedin_post.side_effect = [case["post"] for case in CASES]
    monkeypatch.setattr("scripts.evaluate_jd.get_job_ai_provider", lambda: provider)
    path = tmp_path / "report.json"
    assert main(["--allow-paid-ai", "--output", str(path)]) == 0
    report = json.loads(path.read_text(encoding="utf-8"))
    assert report["requires_human_review"] is True
    assert len(report["cases"]) == 7
    assert "synthetic-test-key" not in path.read_text(encoding="utf-8")
    # A second run cannot overwrite the report or call the provider again.
    provider.reset_mock()
    with pytest.raises(FileExistsError):
        main(["--allow-paid-ai", "--output", str(path)])
    provider.extract_job.assert_not_awaited()
