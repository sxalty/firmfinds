"""Feedback on one practice interview answer (prep/practice.py)."""

from typing import Annotated, Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from firmfinds.core.budget import Budget
from firmfinds.core.run_log import RunLog
from firmfinds.core.steps import PRACTICE_FEEDBACK
from firmfinds.prep.practice import (
    MAX_ANSWER_CHARS,
    MAX_COMPANY_FACTS,
    PracticeQuestion,
    answer_problem,
    review_answer,
)
from firmfinds.web.server import ServerDep

PRACTICE_FAILED = (
    "Couldn't review your answer right now: the AI may be busy. Your answer is still here; "
    "try again in a minute."
)

router = APIRouter()


class PracticeAnswer(BaseModel):
    """One practice interview answer from the page (prep/practice.py). The page sends the
    sheet's own posting lines and values with it, since a guest's sheet is only in their
    browser; each is capped, and the AI is told they are text to compare with."""

    company: str = Field(default="", max_length=200)
    role: str = Field(default="", max_length=300)
    question: str = Field(min_length=1, max_length=500)
    answer: str = Field(max_length=MAX_ANSWER_CHARS)
    posting_lines: list[Annotated[str, Field(max_length=300)]] = Field(
        default_factory=list, max_length=20
    )
    values: list[Annotated[str, Field(max_length=300)]] = Field(default_factory=list, max_length=8)
    # For a follow-up: the question and answer it follows (one follow-up per question).
    earlier: str = Field(default="", max_length=MAX_ANSWER_CHARS + 500)
    # "why" for "Why do you want to work here?", judged against the sheet's company facts.
    kind: Literal["behavioral", "why"] = "behavioral"
    company_facts: list[Annotated[str, Field(max_length=400)]] = Field(
        default_factory=list, max_length=MAX_COMPANY_FACTS
    )


@router.post("/api/practice")
def practice(request: Request, sent: PracticeAnswer, server: ServerDep) -> Response:
    """Feedback on one practice interview answer: one AI call, no search credits, and
    its own hourly limit. Nothing is stored."""
    visitor = server.person(request)
    if problem := answer_problem(sent.answer):
        return JSONResponse({"error": problem}, status_code=400)
    server.use(visitor, "practice")
    asked = PracticeQuestion(
        company=sent.company,
        role=sent.role,
        question=sent.question,
        posting_lines=tuple(sent.posting_lines),
        values=tuple(sent.values),
        earlier=sent.earlier,
        kind=sent.kind,
        company_facts=tuple(sent.company_facts),
    )
    try:
        budget = Budget(max_credits=0, max_llm_calls=2, max_seconds=60)
        log = RunLog("practice", echo=lambda _: None)
        services = server.make_services("practice", budget, log)
        with services.log.step(PRACTICE_FEEDBACK.name, sent.question) as step:
            feedback = review_answer(asked, sent.answer, services.llm, step)
    except Exception:
        return JSONResponse({"error": PRACTICE_FAILED}, status_code=503)
    return JSONResponse(feedback.as_json())
