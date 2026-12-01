"""evals/mutants.py must not report success for a fake bug it couldn't plant: its bugs named
code that had moved, and 4 of them, 2 on key trust checks, were silently skipped. Whether
each one can still be planted is checked here, in seconds, rather than by its 1¾-hour run."""

from pathlib import Path

import evals.mutants as mutants

ROOT = Path(__file__).resolve().parent.parent


def plant(monkeypatch, tmp_path, original: str, tests_pass_with_the_bug: bool = False):
    target = tmp_path / "code.py"
    target.write_text("safe = True\n")
    results = iter([True, tests_pass_with_the_bug])
    monkeypatch.setattr(mutants, "run_tests", lambda selection: next(results))
    monkeypatch.setattr(mutants, "restore_on_stop", lambda path, text: None)
    monkeypatch.setattr(mutants, "FAKE_BUGS", [(str(target), original, "safe = False", "a bug")])
    return target


def test_a_fake_bug_that_cannot_be_planted_fails_the_check(monkeypatch, tmp_path, capsys):
    plant(monkeypatch, tmp_path, "this code moved")

    assert mutants.main() == 1
    assert "SKIPPED" in capsys.readouterr().out


def test_a_caught_fake_bug_passes_and_the_code_is_put_back(monkeypatch, tmp_path):
    target = plant(monkeypatch, tmp_path, "safe = True")

    assert mutants.main() == 0
    assert target.read_text() == "safe = True\n"


def test_a_fake_bug_the_tests_miss_fails_the_check(monkeypatch, tmp_path):
    plant(monkeypatch, tmp_path, "safe = True", tests_pass_with_the_bug=True)

    assert mutants.main() == 1


def test_every_fake_bug_names_todays_code_once_so_none_is_skipped():
    """Regression (2026-12-01): the database lock rewrote a line that a fake bug named, listed
    twice, and only the 1¾-hour run would have shown both skipped."""
    named = [(file, original) for file, original, _, _ in mutants.FAKE_BUGS]
    assert len(set(named)) == len(named), "a fake bug is listed twice"
    for file, original, _, effect in mutants.FAKE_BUGS:
        assert (ROOT / file).read_text().count(original) == 1, f"can't be planted: {effect}"


def test_a_fake_bug_in_the_pages_own_files_is_checked_in_a_real_browser():
    assert mutants.tests_for("firmfinds/web/static/app.js") == mutants.PAGE_TESTS
    assert "tests/e2e" in mutants.PAGE_TESTS
    assert mutants.tests_for("firmfinds/web/app.py") == mutants.FAST_TESTS
