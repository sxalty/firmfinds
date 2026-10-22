from firmfinds.core.budget import RateLimiter
from firmfinds.core.run_log import RunLog
from firmfinds.core.services import wait_for_gemini


class FakeClock:
    """A clock that only moves when the limiter sleeps, so tests run instantly."""

    def __init__(self):
        self.now = 0.0
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


def test_calls_over_the_limit_wait_for_the_oldest_to_leave_the_window():
    clock = FakeClock()
    limiter = RateLimiter(3, 60, clock=clock, sleep=clock.sleep)

    for _ in range(3):
        limiter.acquire()
    clock.now = 10
    limiter.acquire()  # the 4th call waits until the 1st is 60 seconds old

    assert clock.slept == [50]
    assert clock.now == 60


def test_no_wait_while_under_the_limit():
    clock = FakeClock()
    limiter = RateLimiter(14, 60, clock=clock, sleep=clock.sleep)

    for _ in range(14):
        limiter.acquire()

    assert clock.slept == []


def test_a_noticeable_wait_is_shown_as_a_step(tmp_path):
    clock = FakeClock()
    limiter = RateLimiter(1, 60, clock=clock, sleep=clock.sleep)
    seen = []
    log = RunLog(
        "x",
        runs_dir=tmp_path,
        echo=lambda _: None,
        watch=lambda phase, step: seen.append((phase, step.name)),
    )

    wait_for_gemini(log, limiter)  # free slot: no step
    wait_for_gemini(log, limiter)  # must wait 60 s: shown as a step

    assert seen == [
        ("start", "0 waiting for the AI limit"),
        ("finish", "0 waiting for the AI limit"),
    ]


def test_run_log_names_files_even_without_latin_letters(tmp_path):
    from firmfinds.core.budget import Budget

    path = RunLog("株式会社", runs_dir=tmp_path, echo=lambda _: None).save(Budget(), {})

    assert path.name.endswith("_run.json")
