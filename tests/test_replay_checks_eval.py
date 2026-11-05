"""The replay must read real saved runs and report what a change to the checks did."""

import json

from evals.replay_checks import checks_at, differences, lines_of, saved_briefs
from firmfinds.core.models import Brief, Bullet
from firmfinds.research import checks


def brief(**sections) -> Brief:
    empty = dict.fromkeys(("tldr", "financials", "developments", "deals", "growth", "people"), [])
    return Brief(**{**empty, **sections}, questions=[])


def test_differences_say_which_lines_a_change_gained_and_lost():
    assert differences({"a", "b"}, {"b", "c"}) == (["a"], ["c"])


def test_lines_keep_their_section():
    line = Bullet(text="Revenue: $5 million.", source_ids=[1])
    assert lines_of(brief(financials=[line])) == {"financials: Revenue: $5 million."}


def test_saved_runs_are_read_and_other_shapes_skipped(tmp_path):
    source = {"id": 1, "url": "https://acme.example", "title": "Acme", "groups": ["overview"]}
    findings = {"facts": [{"section": "tldr", "claim": "x", "source_ids": [1]}]}
    log = {
        "steps": [
            {"name": "6 analyst (overview)", "output": json.dumps(findings)},
            {"name": "7 write_brief", "output": brief().model_dump_json()},
        ]
    }
    (tmp_path / "2026-01-01_acme.json").write_text(json.dumps(log))
    (tmp_path / "2026-01-01_acme_sources.json").write_text(json.dumps([source]))
    (tmp_path / "2026-01-02_old.json").write_text(json.dumps({"steps": []}))
    (tmp_path / "2026-01-02_old_sources.json").write_text("[]")
    (tmp_path / "2026-01-03_nosources.json").write_text(json.dumps(log))
    read = list(saved_briefs(tmp_path))
    assert [run[0] for run in read] == ["2026-01-01_acme"]
    assert read[0][2][0].claim == "x"


def test_the_baseline_checks_load_from_git():
    baseline = checks_at("HEAD")
    assert baseline.check_brief.__name__ == checks.check_brief.__name__
