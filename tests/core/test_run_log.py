"""The run log records a step that crashes, with its error."""

import pytest

from firmfinds.core.run_log import RunLog


def test_a_step_that_crashes_is_recorded_with_its_error():
    log = RunLog()

    with pytest.raises(RuntimeError), log.step("3 search"):
        raise RuntimeError("socket closed")

    assert log.steps[0].error == "RuntimeError: socket closed"
