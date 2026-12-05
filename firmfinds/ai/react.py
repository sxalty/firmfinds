"""A bounded ReAct loop (Yao et al., 2022): reason, act with a tool, observe, repeat.

Each turn the model must call exactly one kind of thing: an action tool (whose
`reason` argument is its reasoning step) or the finish tool, whose
arguments are the final structured answer. The loop always ends:

1. the model calls finish                       -> its answer is returned
2. the tool-call limit is reached               -> one last turn where only finish is allowed
3. too little time is left                      -> the same forced finish turn
4. the forced finish fails too                  -> the caller's fallback runs

A forced final answer with a few malformed items (one fact missing its section) keeps
its valid items: rejecting the whole answer threw away 13 good facts from a Datadog
brief and left it with no deals. Before the forced turn, the model is asked to
fix the mistake instead.

Repeated actions, invalid answers and replies with no tool call are refused and still
count toward the limit, and a tool that runs out of budget reports that as its
observation instead of crashing the loop.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any, get_args, get_origin

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.messages.tool import ToolCall
from pydantic import BaseModel, ValidationError

from firmfinds.ai.language_model import call_patiently
from firmfinds.core.budget import Budget, BudgetExceeded
from firmfinds.core.run_log import StepRecord

MIN_SECONDS_TO_ACT = 25


@dataclass
class AgentTool:
    """An action the model may take. args_schema's docstring is the tool description."""

    args_schema: type[BaseModel]
    run: Callable[[Any, StepRecord], str]

    @property
    def name(self) -> str:
        return self.args_schema.__name__


class AgentGaveUp(Exception):
    """Raised when even the forced finish turn produced no valid answer."""


def action_key(name: str, args: dict) -> str:
    """Identifies an action so exact repeats can be refused (reason is ignored)."""
    meaningful = {k: str(v).strip().lower() for k, v in args.items() if k != "reason"}
    return f"{name}:{json.dumps(meaningful, sort_keys=True)}"


def react_loop[T: BaseModel](
    chat: Any,
    system: str,
    user: str,
    tools: list[AgentTool],
    finish: type[T],
    step: StepRecord,
    budget: Budget,
    max_tool_calls: int,
) -> T:
    tools_by_name = {tool.name: tool for tool in tools}
    messages: list = [SystemMessage(system), HumanMessage(user)]
    tool_calls_used = 0
    seen_actions: set[str] = set()

    while True:
        forced = tool_calls_used >= max_tool_calls or budget.time_left() < MIN_SECONDS_TO_ACT
        actions = [t.args_schema for t in tools]
        available = [finish] if forced else [*actions, finish]
        budget.start_llm_call()
        bound = chat.bind_tools(available, tool_choice="any")
        reply: AIMessage = call_patiently(partial(bound.invoke, messages), budget)
        step.tokens += (reply.usage_metadata or {}).get("total_tokens", 0)
        budget.add_tokens((reply.usage_metadata or {}).get("total_tokens", 0))
        messages.append(reply)

        for call in reply.tool_calls:
            if call["name"] == finish.__name__:
                try:
                    answer = finish.model_validate(call["args"])
                except ValidationError as error:
                    if not forced:
                        messages.append(
                            _observation(call, f"Invalid answer, fix and retry: {error}")
                        )
                        tool_calls_used += 1
                        continue
                    answer = valid_items(finish, call["args"])
                    if answer is None:
                        raise AgentGaveUp(f"invalid final answer: {error}") from error
                return answer

            observation = _run_action(
                call, tools_by_name, seen_actions, step, tool_calls_used, max_tool_calls
            )
            tool_calls_used += 1
            messages.append(_observation(call, observation))

        if forced:
            raise AgentGaveUp("the model did not call finish when required")
        if not reply.tool_calls:
            # Counts as a turn, or a model that keeps replying in plain text would use
            # up the whole run's AI calls.
            tool_calls_used += 1
            messages.append(HumanMessage("Call a tool or finish."))


def valid_items[T: BaseModel](schema: type[T], args: dict) -> T | None:
    """The answer without its malformed list items; None if it is still invalid (a missing
    or wrong field outside the lists)."""
    kept = dict(args)
    for name, field in schema.model_fields.items():
        item_type = next(iter(get_args(field.annotation)), None)
        items = args.get(name)
        if get_origin(field.annotation) is not list or not isinstance(items, list):
            continue
        if not (isinstance(item_type, type) and issubclass(item_type, BaseModel)):
            continue
        good = [item for item in items if is_valid(item_type, item)]
        kept[name] = good
    try:
        return schema.model_validate(kept)
    except ValidationError:
        return None


def is_valid(schema: type[BaseModel], item: Any) -> bool:
    try:
        schema.model_validate(item)
    except ValidationError:
        return False
    return True


def _run_action(
    call: ToolCall,
    tools_by_name: dict[str, AgentTool],
    seen_actions: set[str],
    step: StepRecord,
    tool_calls_used: int,
    max_tool_calls: int,
) -> str:
    args = call["args"]
    key = action_key(call["name"], args)
    if tool_calls_used >= max_tool_calls:
        observation = "Refused: tool-call limit reached. Call finish now."
    elif key in seen_actions:
        observation = "Refused: you already did exactly this. Use the earlier result."
    elif call["name"] not in tools_by_name:
        observation = f"Refused: unknown tool {call['name']}."
    else:
        seen_actions.add(key)
        tool = tools_by_name[call["name"]]
        try:
            observation = tool.run(tool.args_schema.model_validate(args), step)
        except BudgetExceeded as error:
            observation = f"Not done: {error}. Work with what you have."
        except Exception as error:
            observation = f"Tool failed ({type(error).__name__}: {error}). Try something else."
    return observation


def _observation(call: ToolCall, text: str) -> ToolMessage:
    return ToolMessage(content=text, tool_call_id=call["id"], name=call["name"])
