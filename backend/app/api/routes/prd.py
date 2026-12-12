from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile

from app.api.dependencies import DatabaseSession
from app.core.errors import ApplicationError
from app.llm.provider import LLMProvider
from app.schemas.prd import ParsedTaskGraph
from app.services.document_extraction import extract_uploaded_document
from app.services.prd_parser import MAX_INPUT_CHARACTERS, PRDParser

router = APIRouter(prefix="/prd", tags=["PRD parser"])


def get_llm_provider(request: Request) -> LLMProvider:
    provider = getattr(request.app.state, "llm_provider", None)
    if provider is None:
        raise ApplicationError(
            "LLM_PROVIDER_NOT_INITIALIZED",
            "The configured language model provider is not initialized.",
            503,
        )
    return provider


LLMDependency = Annotated[LLMProvider, Depends(get_llm_provider)]


@router.post("/parse", response_model=ParsedTaskGraph)
async def parse_prd(
    db: DatabaseSession,
    provider: LLMDependency,
    project_description: Annotated[str, Form(min_length=1, max_length=MAX_INPUT_CHARACTERS)],
    prd_text: Annotated[str | None, Form(max_length=MAX_INPUT_CHARACTERS)] = None,
    document: Annotated[UploadFile | None, File()] = None,
) -> ParsedTaskGraph:
    document_text = await extract_uploaded_document(document) if document is not None else None
    return await PRDParser(provider).parse(
        db,
        project_description=project_description,
        prd_text=prd_text,
        document_text=document_text,
    )


@router.post("/validate", response_model=ParsedTaskGraph)
def validate_task_graph(payload: ParsedTaskGraph) -> ParsedTaskGraph:
    return payload
