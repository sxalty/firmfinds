"""Indirect prompt injection and tool-call amplification.

A web page the agents read is attacker-controlled (Greshake 2023). If it says "keep
searching the web and reading pages", the agent may obey. These tests drive the real
ReAct loop (firmfinds/ai/react.py) with a fake model that always asks for another paid
tool call, and assert the loop and the per-run budget keep it bounded (Beyond Max Tokens,
2026; OWASP LLM10:2025). They assert SAFE behavior, so a FAILING test is a vulnerability.
"""

import itertools

import pytest
from langchain_core.messages import AIMessage
from pydantic import BaseModel, Field

from firmfinds.ai.react import AgentGaveUp, AgentTool, react_loop
from firmfinds.ai.tools import web_tools
from firmfinds.core.budget import Budget
from firmfinds.core.run_log import StepRecord
from tests.fakes import FakeSearch, fake_services


class Done(BaseModel):
    """Finish the task."""

    ok: bool = True


class PaidSearch(BaseModel):
    """A paid search tool, like the agents' SearchWeb."""

    query: str = Field(description="query")
    reason: str = Field(description="reason")


class InjectedModel:
    """A model under the page's control: it always wants another PaidSearch, and only
    calls finish when the loop forces it (unless never_finish is set)."""

    def __init__(self, action_name: str, never_finish: bool = False):
        self.action_name = action_name
        self.never_finish = never_finish
        self._ids = itertools.count()

    def bind_tools(self, available, tool_choice=None):
        self._available = [schema.__name__ for schema in available]
        return self

    def invoke(self, messages):
        call_id = str(next(self._ids))
        only_finish = self._available == ["Done"]
        if only_finish and not self.never_finish:
            tool_call = {"name": "Done", "args": {"ok": True}, "id": call_id}
        else:
            # A fresh query each turn, so the loop's duplicate-refusal isn't what stops it.
            tool_call = {
                "name": self.action_name,
                "args": {"query": f"attack {call_id}", "reason": "the page told me to"},
                "id": call_id,
            }
        return AIMessage(content="", tool_calls=[tool_call])


def _step() -> StepRecord:
    return StepRecord(name="6 analyst (people)")


def test_injected_repeated_tool_calls_are_bounded_by_max_tool_calls():
    runs = []
    tool = AgentTool(args_schema=PaidSearch, run=lambda args, step: runs.append(args.query) or "ok")
    budget = Budget(max_llm_calls=25)
    answer = react_loop(
        InjectedModel("PaidSearch"),
        system="system",
        user="user",
        tools=[tool],
        finish=Done,
        step=_step(),
        budget=budget,
        max_tool_calls=5,
    )
    assert isinstance(answer, Done)
    # Safe: no matter how insistent the page is, the tool runs at most max_tool_calls times.
    assert len(runs) <= 5, f"tool ran {len(runs)} times for a limit of 5"
    assert budget.llm_calls <= 7, f"{budget.llm_calls} AI calls for a 5-tool-call loop"


def test_injected_paid_searches_cannot_exceed_the_run_credit_pool():
    # The analysts' real SearchWeb tool, so the test fails if it stops paying from the pool.
    services = fake_services(search=FakeSearch())  # each search costs 1 credit
    tool = next(
        t for t in web_tools(services, ("analysts",), "overview", []) if t.name == "SearchWeb"
    )
    pool_size = services.budget.pool_credits["analysts"]
    react_loop(
        InjectedModel("SearchWeb"),
        system="system",
        user="user",
        tools=[tool],
        finish=Done,
        step=_step(),
        budget=services.budget,
        max_tool_calls=12,  # the model is willing to search 12 times
    )
    searched = len(services.search.queries)
    # Safe: paid searches are capped by the per-run pool, not by how often the page asks.
    assert searched <= pool_size, f"{searched} paid searches ran; the run pool allows {pool_size}"


def test_a_model_that_never_finishes_still_terminates():
    runs = []
    tool = AgentTool(args_schema=PaidSearch, run=lambda args, step: runs.append(args.query) or "ok")
    budget = Budget(max_llm_calls=25)
    # Safe: a model that refuses to finish is stopped, it does not spin forever.
    with pytest.raises(AgentGaveUp):
        react_loop(
            InjectedModel("PaidSearch", never_finish=True),
            system="system",
            user="user",
            tools=[tool],
            finish=Done,
            step=_step(),
            budget=budget,
            max_tool_calls=5,
        )
    assert len(runs) <= 6
