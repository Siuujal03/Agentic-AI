from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from io import BytesIO
from typing import Any

import pymupdf
import pytest
from app.api.routes.prd import get_llm_provider
from app.core.errors import ApplicationError, DomainValidationError
from app.llm.provider import StructuredOutputError
from app.main import app
from app.models import AgentExecution
from app.schemas.prd import ExtractedTaskGraph, ParsedTaskGraph
from app.services.document_extraction import MAX_PDF_PAGES, extract_uploaded_document
from app.services.prd_parser import MAX_STRUCTURED_OUTPUT_RETRIES, PRDParser
from fastapi import UploadFile
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from tests.http_client import HTTPXTestClient


def complete_graph() -> dict[str, Any]:
    return {
        "project": {
            "name": "Workforce Portal",
            "description": "Deliver a workforce portal.",
            "deadline": "2027-03-01",
            "deadline_origin": "explicit",
            "deadline_evidence": "Complete by 2027-03-01.",
            "priority": 2,
            "priority_origin": "explicit",
            "priority_evidence": "This project is priority 2.",
        },
        "tasks": [
            {
                "task_id": "TASK-1",
                "title": "Design API",
                "description": "Define API endpoints.",
                "estimated_duration": 8,
                "duration_origin": "explicit",
                "duration_evidence": "Eight hours are allocated.",
                "release_time": None,
                "required_skills": [
                    {
                        "name": "Python",
                        "proficiency_level": 3,
                        "level_origin": "explicit",
                        "evidence": "Senior Python experience is required.",
                    }
                ],
                "skills_origin": "explicit",
                "skills_evidence": "Python is required.",
                "dependencies": [],
                "dependencies_origin": "explicit",
                "dependencies_evidence": "This task has no prerequisites.",
                "priority": 2,
                "priority_origin": "explicit",
                "priority_evidence": "Task priority is 2.",
                "assumptions": [],
                "missing_information": [],
            }
        ],
    }


class MockProvider:
    def __init__(self, responses: Sequence[Any]) -> None:
        self.responses = list(responses)
        self.prompts: list[str] = []

    async def generate_structured_output(
        self, prompt: str, output_schema: type[ExtractedTaskGraph]
    ) -> ExtractedTaskGraph:
        self.prompts.append(prompt)
        value = self.responses.pop(0)
        if isinstance(value, Exception):
            raise value
        try:
            if isinstance(value, str):
                return output_schema.model_validate_json(value)
            return output_schema.model_validate(value)
        except ValidationError as exc:
            raise StructuredOutputError("invalid test response") from exc

    async def generate_text(self, prompt: str) -> str:
        return prompt

    def get_provider_name(self) -> str:
        return "mock"

    def get_model_name(self) -> str:
        return "mock-model"

    async def health_check(self) -> bool:
        return True

    async def close(self) -> None:
        return None


def test_graph_schema_rejects_malformed_ids_unknown_refs_and_cycles() -> None:
    malformed_id = complete_graph()
    malformed_id["tasks"][0]["task_id"] = "not valid"
    with pytest.raises(ValidationError):
        ParsedTaskGraph.model_validate(malformed_id)

    unknown_dependency = complete_graph()
    unknown_dependency["tasks"][0]["dependencies"] = ["MISSING"]
    with pytest.raises(ValidationError, match="unknown dependency"):
        ParsedTaskGraph.model_validate(unknown_dependency)

    cyclic = complete_graph()
    cyclic["tasks"].append(
        {
            "task_id": "TASK-2",
            "title": "Build API",
            "estimated_duration": 4,
            "duration_origin": "explicit",
            "duration_evidence": "Four hours are allocated.",
            "required_skills": [],
            "skills_origin": "explicit",
            "skills_evidence": "No additional skills are required.",
            "dependencies": ["TASK-1"],
            "dependencies_origin": "explicit",
            "dependencies_evidence": "Build follows design.",
            "priority": 1,
            "priority_origin": "explicit",
            "priority_evidence": "Priority 1.",
        }
    )
    cyclic["tasks"][0]["dependencies"] = ["TASK-2"]
    with pytest.raises(ValidationError, match="cycle"):
        ParsedTaskGraph.model_validate(cyclic)


def test_missing_source_values_return_clarification_not_invented_defaults() -> None:
    graph_data = complete_graph()
    graph_data["project"]["deadline"] = None
    graph_data["project"]["deadline_origin"] = "unknown"
    graph_data["project"]["deadline_evidence"] = None
    graph_data["tasks"][0]["estimated_duration"] = None
    graph_data["tasks"][0]["duration_origin"] = "unknown"
    graph_data["tasks"][0]["duration_evidence"] = None
    graph_data["tasks"][0]["required_skills"] = None
    graph_data["tasks"][0]["skills_origin"] = "unknown"
    graph_data["tasks"][0]["skills_evidence"] = None
    graph_data["tasks"][0]["dependencies"] = None
    graph_data["tasks"][0]["dependencies_origin"] = "unknown"
    graph_data["tasks"][0]["dependencies_evidence"] = None

    graph = ParsedTaskGraph.model_validate(graph_data)

    assert graph.status == "needs_clarification"
    assert graph.is_schedulable is False
    with pytest.raises(DomainValidationError, match="cannot be scheduled"):
        graph.require_schedulable()
    assert any("project deadline" in question for question in graph.clarification_questions)
    assert any("estimated duration" in question for question in graph.clarification_questions)
    assert any("what skills are required" in question for question in graph.clarification_questions)
    assert any("predecessor tasks" in question for question in graph.clarification_questions)


def test_inferred_values_require_source_evidence() -> None:
    graph_data = complete_graph()
    graph_data["tasks"][0]["duration_origin"] = "inferred"
    graph_data["tasks"][0]["duration_evidence"] = None

    with pytest.raises(ValidationError, match="evidence is required"):
        ParsedTaskGraph.model_validate(graph_data)


def test_parser_retries_malformed_output_and_records_execution(engine) -> None:
    malformed = '{"project":'
    provider = MockProvider([malformed, complete_graph()])
    parser = PRDParser(provider)
    testing_session = sessionmaker(bind=engine, expire_on_commit=False)

    with testing_session() as db:
        graph = asyncio.run(parser.parse(db, "Workforce portal", prd_text="Build by March 2027."))
        execution = db.scalar(select(AgentExecution))

    assert graph.status == "complete"
    assert len(provider.prompts) == 2
    assert "previous response failed" in provider.prompts[1]
    assert execution is not None
    assert execution.model_provider == "mock"
    assert execution.model_name == "mock-model"
    assert execution.prompt_version == "prd-task-graph-v1"
    assert execution.input_reference.startswith("sha256:")
    assert execution.structured_output is not None
    assert execution.validation_result == {
        "valid": True,
        "attempts": 2,
        "graph_valid": True,
        "readiness": "complete",
        "clarification_count": 0,
        "prompt_version": "prd-task-graph-v1",
    }


def test_parser_stops_after_limited_invalid_output_attempts(engine) -> None:
    provider = MockProvider(["not-json"] * (MAX_STRUCTURED_OUTPUT_RETRIES + 1))
    parser = PRDParser(provider)
    testing_session = sessionmaker(bind=engine, expire_on_commit=False)

    with pytest.raises(ApplicationError) as error:
        with testing_session() as db:
            asyncio.run(parser.parse(db, "A project description"))

    with testing_session() as db:
        execution = db.scalar(select(AgentExecution))
        assert execution is not None
        assert execution.status == "failed"

    assert error.value.code == "PARSER_INVALID_OUTPUT"
    assert len(provider.prompts) == MAX_STRUCTURED_OUTPUT_RETRIES + 1


def test_parser_returns_missing_information_as_clarification(engine) -> None:
    graph_data = complete_graph()
    graph_data["project"]["deadline"] = None
    graph_data["project"]["deadline_origin"] = "unknown"
    graph_data["project"]["deadline_evidence"] = None
    provider = MockProvider([graph_data])
    testing_session = sessionmaker(bind=engine, expire_on_commit=False)

    with testing_session() as db:
        graph = asyncio.run(PRDParser(provider).parse(db, "A project description"))
        execution = db.scalar(select(AgentExecution))

    assert graph.status == "needs_clarification"
    assert execution is not None
    assert execution.status == "needs_clarification"
    assert execution.validation_result["valid"] is True


def test_parser_records_provider_timeout_without_exception_details(engine) -> None:
    from app.llm.provider import LLMProviderTimeout

    provider = MockProvider([LLMProviderTimeout("credential-like error details")])
    testing_session = sessionmaker(bind=engine, expire_on_commit=False)
    with testing_session() as db, pytest.raises(ApplicationError) as error:
        asyncio.run(PRDParser(provider).parse(db, "A project description"))

    assert error.value.status_code == 504
    with testing_session() as db:
        execution = db.scalar(select(AgentExecution))
    assert execution is not None
    assert execution.status == "failed"
    assert "credential-like" not in (execution.error_message or "")


def test_parser_redacts_credentials_from_persisted_output(engine) -> None:
    graph_data = complete_graph()
    graph_data["project"]["description"] = "API_KEY=synthetic-secret"
    provider = MockProvider([graph_data])
    testing_session = sessionmaker(bind=engine, expire_on_commit=False)
    with testing_session() as db:
        asyncio.run(PRDParser(provider).parse(db, "A project description"))
        execution = db.scalar(select(AgentExecution))

    assert execution is not None
    assert "synthetic-secret" not in json.dumps(execution.structured_output)
    assert execution.structured_output["project"]["description"] == "API_KEY=[REDACTED]"


def test_text_and_pdf_document_extraction_are_local() -> None:
    text = UploadFile(filename="requirements.txt", file=BytesIO(b"Build a reporting service."))
    assert asyncio.run(extract_uploaded_document(text)) == "Build a reporting service."

    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "Local PDF project requirements")
    content = pdf.tobytes()
    pdf.close()
    upload = UploadFile(filename="requirements.pdf", file=BytesIO(content))
    extracted = asyncio.run(extract_uploaded_document(upload))
    assert "Local PDF project requirements" in extracted


def test_pdf_page_limit_is_enforced(monkeypatch) -> None:
    class OversizedPDF:
        def __enter__(self) -> OversizedPDF:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def __len__(self) -> int:
            return MAX_PDF_PAGES + 1

    monkeypatch.setattr(pymupdf, "open", lambda **kwargs: OversizedPDF())
    upload = UploadFile(filename="requirements.pdf", file=BytesIO(b"pdf"))
    with pytest.raises(ApplicationError, match="pages"):
        asyncio.run(extract_uploaded_document(upload))


def test_prd_parse_endpoint_accepts_uploaded_text(client: HTTPXTestClient) -> None:
    provider = MockProvider([complete_graph()])
    app.dependency_overrides[get_llm_provider] = lambda: provider
    try:
        response = client.post(
            "/api/prd/parse",
            data={"project_description": "Workforce portal"},
            files={"document": ("requirements.txt", b"Build a workforce portal.", "text/plain")},
        )
    finally:
        app.dependency_overrides.pop(get_llm_provider, None)

    assert response.status_code == 200
    assert response.json()["status"] == "complete"


def test_parser_retries_on_direct_validation_error(engine) -> None:
    class UncheckedProvider:
        def __init__(self) -> None:
            self.calls = 0

        async def generate_structured_output(self, prompt: str, output_schema: type):
            _ = prompt, output_schema
            self.calls += 1
            if self.calls == 1:
                from pydantic import BaseModel

                class BadModel(BaseModel):
                    bad: int = 1

                return BadModel()
            return ExtractedTaskGraph.model_validate(complete_graph())

        async def generate_text(self, prompt: str) -> str:
            return ""

        def get_provider_name(self) -> str:
            return "mock"

        def get_model_name(self) -> str:
            return "mock-model"

        async def health_check(self) -> bool:
            return True

        async def close(self) -> None:
            return None

    from app.schemas.prd import ExtractedTaskGraph

    provider = UncheckedProvider()
    testing_session = sessionmaker(bind=engine, expire_on_commit=False)
    with testing_session() as db:
        parsed = asyncio.run(PRDParser(provider).parse(db, "A project description"))

    assert provider.calls == 2
    assert parsed.status == "complete"
