"""The run log: readable previews, crashed steps recorded, and the one-line summary."""

import pytest

from firmfinds.core.models import Bullet
from firmfinds.core.run_log import RunLog, preview


def test_previews_show_pydantic_objects_and_lists_of_them_as_plain_data():
    assert '"text": "a"' in preview(Bullet(text="a"))
    assert preview([Bullet(text="a"), Bullet(text="b")]).count('"text"') == 2
    assert preview("x" * 1000, limit=10).startswith("x" * 10)


def test_a_step_that_crashes_is_recorded_with_its_error(tmp_path):
    log = RunLog("Acme", runs_dir=tmp_path)

    with pytest.raises(RuntimeError), log.step("3 search", "query"):
        raise RuntimeError("socket closed")

    assert log.steps[0].error == "RuntimeError: socket closed"
