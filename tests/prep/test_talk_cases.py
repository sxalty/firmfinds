"""The planted-error set (evals/prep_talk_cases.json) against the code rule, without AI:
what the rule drops and keeps must not get worse. The AI check on top of it is measured
with the real model by `uv run python -m evals.prep_talk check`."""

from evals.prep_talk import code_rule_result

# Planted claims with nothing for code to match on: no figure, date or name. The AI
# check is what catches them (43 of 43 with it, 2026-11-16).
ONLY_THE_AI_CHECK_SEES = {"contradiction", "exaggeration", "invented event, no specifics"}


def test_the_code_rule_keeps_every_true_item():
    result = code_rule_result()
    assert result["lost"] == []
    assert result["kept"] == result["true"] == 29


def test_the_code_rule_drops_every_planted_figure_date_and_name():
    result = code_rule_result()
    for kind, (dropped, total) in result["by_kind"].items():
        if kind not in ONLY_THE_AI_CHECK_SEES:
            assert dropped == total, kind
    assert (result["dropped"], result["planted"]) == (34, 43)  # the AI check sees the rest
