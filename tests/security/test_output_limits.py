"""Sponge examples (Shumailov 2021) / Engorgio (ICLR 2025) / OWASP LLM10:2025.

A model call with no cap on its output length lets an attacker (through oversized or
decoy input, or an injected instruction to "answer at maximum length") make the model
generate for a long time, inflating cost and run time. Every AI call should set a maximum
output-token limit. These assert the SAFE configuration, so a FAILING test is a gap.
"""

from firmfinds.ai.lumen import lumen_chat


def test_lumen_chat_caps_output_tokens():
    chat = lumen_chat("sk-test-not-real", "qwen3.8-flash")
    max_tokens = getattr(chat, "max_tokens", None)
    assert isinstance(max_tokens, int) and max_tokens > 0, (
        "Lumen chat sets no max_tokens, so a single call's output length is unbounded"
    )
