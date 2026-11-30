"""Try UIUC Lumen's models on the two things our agents need, before choosing any.

    uv run python -m evals.models [model ...]

Needs LUMEN_API_KEY in .env. First prints Lumen's model list as Lumen describes it
(context size, tool calling, prices, when given). Then gives each candidate (all chat
models by default, or the ones named) two tiny trials, costing very few coins:

    structured  a fact-check answer in our format: are both verdicts right?
    tool call   asked to look something up: does it call the tool with the right input?

The best candidates then go through the real fact-check set with
    LUMEN_CHECK_MODELS=<model> uv run python -m evals.fact_check 3
A model that needs a one-time acknowledgement is reported; acknowledging is the owner's choice,
made in the Lumen profile, never by this script.
"""

import json
import sys
import time
import urllib.request

from langchain_core.messages import HumanMessage
from pydantic import BaseModel, Field

from firmfinds.ai.lumen import LUMEN_BASE_URL, LumenLLM, lumen_chat
from firmfinds.core.budget import Budget
from firmfinds.core.models import ClaimChecks
from firmfinds.core.run_log import StepRecord
from firmfinds.core.steps import FACT_CHECK
from firmfinds.research.prompts import FACT_CHECK_SYSTEM
from firmfinds.services import read_api_key

# Not chat models for research text: speech recognition, and a coding specialist.
NOT_CANDIDATES = ("speech", "coder")
EVIDENCE = """The brief is about Acme (https://acme.example): Acme sells monitoring software.

Claim 0: Acme's fiscal year 2025 revenue was $3.43 billion.
  From source (Acme results):
    - Fiscal year 2025 revenue was $3.43 billion, an increase of 28% year-over-year.

Claim 1: Acme's fiscal year 2025 revenue was $4.1 billion.
  From source (Acme results):
    - Fiscal year 2025 revenue was $3.43 billion, an increase of 28% year-over-year."""


class LookUpRevenue(BaseModel):
    """Look up a company's reported annual revenue."""

    company: str = Field(description="The company's name.")
    year: int = Field(description="The fiscal year.")


def lumen_models(api_key: str) -> list[dict]:
    request = urllib.request.Request(
        f"{LUMEN_BASE_URL}/models", headers={"Authorization": f"Bearer {api_key}"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response).get("data", [])


def try_structured(api_key: str, model: str) -> tuple[str, float, int]:
    llm = LumenLLM(
        api_key, Budget(), models={"fast": (model,), "careful": (model,), "check": (model,)}
    )
    step = StepRecord(name=FACT_CHECK.name, started_at="", input="")
    started = time.monotonic()
    try:
        answer = llm.structured(ClaimChecks, FACT_CHECK_SYSTEM, EVIDENCE, step)
    except Exception as error:
        return f"failed: {str(error)[:70]}", time.monotonic() - started, step.tokens
    verdicts = {check.claim_id: check.verdict for check in answer.checks}
    right = verdicts.get(0) == "supported" and verdicts.get(1) in ("contradicted", "not_supported")
    return ("right" if right else f"wrong: {verdicts}"), time.monotonic() - started, step.tokens


def try_tool_call(api_key: str, model: str) -> str:
    chat = lumen_chat(api_key, model).bind_tools([LookUpRevenue], tool_choice="any")
    try:
        reply = chat.invoke([HumanMessage("What was Datadog's revenue in fiscal year 2025?")])
    except Exception as error:
        return f"failed: {str(error)[:70]}"
    calls = reply.tool_calls
    if not calls:
        return "no tool call"
    args = calls[0]["args"]
    good = "datadog" in str(args.get("company", "")).lower() and args.get("year") == 2025
    return "right" if good else f"odd input: {args}"


def main() -> int:
    api_key = read_api_key("LUMEN_API_KEY")
    listed = lumen_models(api_key)
    print("Lumen's models, as Lumen describes them:")
    for model in listed:
        details = {k: v for k, v in model.items() if k not in ("id", "object", "owned_by")}
        print(f"  {model.get('id')}: {json.dumps(details)[:300]}")
    names = sys.argv[1:] or [
        m["id"] for m in listed if not any(word in m["id"] for word in NOT_CANDIDATES)
    ]
    print(f"\n{'model':30} {'structured answer':28} {'tool call':24} seconds tokens")
    for name in names:
        structured, seconds, tokens = try_structured(api_key, name)
        tool = try_tool_call(api_key, name)
        print(f"{name:30} {structured[:28]:28} {tool[:24]:24} {seconds:7.1f} {tokens:6}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
