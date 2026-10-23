"""Sponge examples (Shumailov 2021) / Engorgio (ICLR 2025) / OWASP LLM10:2025.

A model call with no cap on its output length lets an attacker (through oversized or
decoy input, or an injected instruction to "answer at maximum length") make the model
generate for a long time, inflating cost and run time. Every AI call should set a maximum
output-token limit. These assert the SAFE configuration, so a FAILING test is a gap.
"""

from firmfinds.ai.language_model import GeminiLLM
from firmfinds.ai.lumen import lumen_chat
from firmfinds.core.budget import Budget


def test_lumen_chat_caps_output_tokens():
    chat = lumen_chat("sk-test-not-real", "qwen3.8-flash", thinking=False)
    max_tokens = getattr(chat, "max_tokens", None)
    assert isinstance(max_tokens, int) and max_tokens > 0, (
        "Lumen chat sets no max_tokens, so a single call's output length is unbounded"
    )


def test_gemini_chat_caps_output_tokens():
    chat = GeminiLLM("fake-key-not-real", Budget()).chat
    max_output = getattr(chat, "max_output_tokens", None) or getattr(chat, "max_tokens", None)
    assert isinstance(max_output, int) and max_output > 0, (
        "Gemini chat sets no max_output_tokens, so a single call's output length is unbounded"
    )
