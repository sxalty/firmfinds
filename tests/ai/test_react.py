"""The bounded ReAct loop, driven by a scripted chat model instead of the real AI."""

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from pydantic import BaseModel

from firmfinds.ai.react import AgentGaveUp, AgentTool, react_loop
from firmfinds.core.budget import Budget, BudgetExceeded
from firmfinds.core.models import AnalystFindings
from firmfinds.core.run_log import StepRecord


class Lookup(BaseModel):
    """Look something up."""

    query: str
    reason: str


class Answer(BaseModel):
    text: str


class ScriptedChat:
    """Replies with prepared messages and records which tools were offered each turn."""

    def __init__(self, *replies: AIMessage):
        self.replies = list(replies)
        self.offered: list[list[str]] = []
        self.last_messages: list = []

    def bind_tools(self, tools, tool_choice=None):
        self.offered.append([tool.__name__ for tool in tools])
        return self

    def invoke(self, messages):
        self.last_messages = list(messages)
        return self.replies.pop(0)


def call(name: str, call_id: str = "c1", **args) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


def observations(chat: ScriptedChat) -> list[str]:
    """What the model was told each of its actions did, as of its last turn."""
    return [m.content for m in chat.last_messages if isinstance(m, ToolMessage)]


def run(
    chat: ScriptedChat,
    tool_run=None,
    max_tool_calls: int = 3,
    budget: Budget | None = None,
):
    tools = [AgentTool(Lookup, tool_run or (lambda args, step: f"result for {args.query}"))]
    return react_loop(
        chat,
        "system",
        "user",
        tools,
        Answer,
        StepRecord(name="agent"),
        budget or Budget(),
        max_tool_calls,
    )


def test_stops_as_soon_as_the_model_finishes():
    chat = ScriptedChat(call("Answer", text="done"))

    answer = run(chat)

    assert answer.text == "done"
    assert chat.offered == [["Lookup", "Answer"]]  # one turn, not a forced one


def test_an_actions_result_goes_back_to_the_model():
    chat = ScriptedChat(
        call("Lookup", query="CTO", reason="CTO is missing"),
        call("Answer", "c2", text="found"),
    )

    run(chat)

    tool_reply = chat.last_messages[-1]
    assert isinstance(tool_reply, ToolMessage) and tool_reply.content == "result for CTO"
    assert tool_reply.tool_call_id == "c1"


def test_after_the_tool_limit_only_finish_is_offered():
    chat = ScriptedChat(
        call("Lookup", query="a", reason="r"),
        call("Answer", "c2", text="forced"),
    )

    answer = run(chat, max_tool_calls=1)

    assert chat.offered == [["Lookup", "Answer"], ["Answer"]]
    assert answer.text == "forced"


def test_exact_repeat_is_refused_and_still_counts():
    runs = []
    chat = ScriptedChat(
        call("Lookup", query="CTO", reason="first"),
        call("Lookup", "c2", query=" cto ", reason="again"),
        call("Answer", "c3", text="ok"),
    )

    run(chat, tool_run=lambda args, step: runs.append(args.query) or "x", max_tool_calls=2)

    assert runs == ["CTO"]
    assert observations(chat)[1].startswith("Refused: you already did exactly this")
    assert chat.offered[-1] == ["Answer"]  # the refused repeat used up the limit


def test_budget_exhaustion_becomes_an_observation_not_a_crash():
    def out_of_credits(args, step):
        raise BudgetExceeded("extra search credits for the analysts are used up")

    chat = ScriptedChat(call("Lookup", query="a", reason="r"), call("Answer", "c2", text="ok"))

    answer = run(chat, tool_run=out_of_credits)

    assert answer.text == "ok"
    assert observations(chat)[0].startswith("Not done: extra search credits")


def test_too_little_time_left_forces_finish_immediately():
    budget = Budget(max_seconds=10)  # below the loop's minimum time to act
    chat = ScriptedChat(call("Answer", text="quick"))

    run(chat, budget=budget)

    assert chat.offered == [["Answer"]]


def test_invalid_answer_gets_one_more_chance_when_not_forced():
    chat = ScriptedChat(call("Answer", text=None), call("Answer", "c2", text="fixed"))

    answer = run(chat)

    assert answer.text == "fixed"


def test_gives_up_if_the_forced_turn_has_no_answer():
    chat = ScriptedChat(call("Lookup", query="a", reason="r"), AIMessage(content="I refuse"))

    with pytest.raises(AgentGaveUp):
        run(chat, max_tool_calls=1)


def test_the_ai_call_limit_stops_the_loop():
    budget = Budget(max_llm_calls=1)
    chat = ScriptedChat(call("Lookup", query="a", reason="r"), call("Answer", "c2", text="x"))

    with pytest.raises(BudgetExceeded):
        run(chat, budget=budget)


def test_plain_text_replies_count_toward_the_limit():
    # Regression: replies without a tool call were free, so a chatty model could use
    # every AI call in the run.
    chat = ScriptedChat(*[AIMessage(content="thinking...") for _ in range(3)])
    budget = Budget()

    with pytest.raises(AgentGaveUp):
        run(chat, max_tool_calls=2, budget=budget)

    assert budget.llm_calls == 3  # two counted turns, then the forced finish turn


def test_invalid_answers_count_toward_the_limit():
    # Regression: an invalid answer could be retried for free, so a model that kept
    # sending one used every AI call in the run and the brief failed.
    chat = ScriptedChat(*[call("Answer", f"c{i}", text=None) for i in range(3)])
    budget = Budget()

    with pytest.raises(AgentGaveUp, match="invalid final answer"):
        run(chat, max_tool_calls=2, budget=budget)

    assert budget.llm_calls == 3  # two counted turns, then the forced finish turn


def test_an_unknown_tool_and_a_failing_tool_become_observations():
    def broken(args, step):
        raise ConnectionError("reset by peer")

    chat = ScriptedChat(
        call("Teleport", reason="r"),
        call("Lookup", "c2", query="a", reason="r"),
        call("Answer", "c3", text="done"),
    )

    answer = run(chat, tool_run=broken)

    assert observations(chat)[0] == "Refused: unknown tool Teleport."
    assert observations(chat)[1].startswith("Tool failed (ConnectionError")
    assert answer.text == "done"


def test_an_invalid_answer_on_the_forced_turn_gives_up():
    chat = ScriptedChat(call("Lookup", query="a", reason="r"), call("Answer", "c2", text=None))

    with pytest.raises(AgentGaveUp, match="invalid final answer"):
        run(chat, max_tool_calls=1)


def test_a_tool_call_past_the_limit_is_refused():
    chat = ScriptedChat(
        AIMessage(
            content="",
            tool_calls=[
                {"name": "Lookup", "args": {"query": "a", "reason": "r"}, "id": "c1"},
                {"name": "Lookup", "args": {"query": "b", "reason": "r"}, "id": "c2"},
            ],
        ),
        call("Answer", "c3", text="ok"),
    )

    run(chat, max_tool_calls=1)

    assert observations(chat)[1] == "Refused: tool-call limit reached. Call finish now."


def test_a_forced_answer_keeps_its_valid_facts_when_one_is_malformed():
    # Regression (Datadog): one fact without its section made the whole
    # answer invalid, so 13 good facts were thrown away and the brief had no deals.
    good = {"section": "deals", "claim": "Acme acquired Initech.", "source_ids": [1]}
    bad = {"claim": "Acme spoke at a conference.", "source_ids": [2]}  # no section
    chat = ScriptedChat(
        call("Lookup", query="a", reason="r"),
        call("AnalystFindings", "c2", facts=[good, bad, good], unavailable=["valuation"]),
    )
    step = StepRecord(name="agent")
    tools = [AgentTool(Lookup, lambda args, step: "result")]

    findings = react_loop(
        chat, "system", "user", tools, AnalystFindings, step, Budget(), max_tool_calls=1
    )

    assert [fact.claim for fact in findings.facts] == ["Acme acquired Initech."] * 2
    assert findings.unavailable == ["valuation"]
