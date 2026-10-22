"""Uses left per person (the owner's rules, 2026-10-22), with a fake clock and memory store."""

from datetime import UTC, datetime, timedelta

import pytest

from firmfinds.accounts.usage import MemoryStore, Person, TavilyCreditsLeft, Usage, guest

PAT = Person(user_id="0b6f…", email="pat@example.com")
GUEST = guest("203.0.113.7", salt="test-salt")


class Clock:
    def __init__(self):
        self.now = datetime(2026, 10, 22, 15, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def wait(self, minutes: float) -> None:
        self.now += timedelta(minutes=minutes)


@pytest.fixture(autouse=True)
def default_settings(monkeypatch):
    monkeypatch.setattr("firmfinds.accounts.usage.load_dotenv", lambda: None)
    for name in ("USES_PER_HOUR_SIGNED_IN", "USES_PER_HOUR_GUEST", "USES_PER_HOUR_ALL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("CREDIT_RESERVE", raising=False)


@pytest.fixture
def clock():
    return Clock()


def make_usage(clock, credits_left=None, store=None) -> Usage:
    return Usage(store or MemoryStore(), lambda: credits_left, clock=clock)


def use_up(usage, person, count, clock, minutes_apart=0):
    for _ in range(count):
        assert callable(usage.try_start(person, "research"))
        clock.wait(minutes_apart)


def test_an_account_gets_6_uses_an_hour_and_sees_when_the_next_comes_back(clock):
    usage = make_usage(clock)
    use_up(usage, PAT, 2, clock, minutes_apart=10)

    allowance = usage.allowance(PAT)

    assert (allowance.allowed, allowance.left) == (6, 4)
    assert allowance.next_back_at == datetime(2026, 10, 22, 16, 0, tzinfo=UTC)
    assert allowance.as_json()["email"] == "pat@example.com"


def test_research_and_company_searches_share_one_pool(clock):
    usage = make_usage(clock)
    use_up(usage, PAT, 5, clock)

    assert callable(usage.try_start(PAT, "discover"))
    refusal = usage.try_start(PAT, "discover")

    assert (
        refusal == "You've used your 6 uses for this hour. The next one comes back in about 1 hour."
    )


def test_each_use_comes_back_an_hour_after_it_started(clock):
    usage = make_usage(clock)
    use_up(usage, PAT, 6, clock, minutes_apart=5)  # 15:00, 15:05, … 15:25

    clock.now = datetime(2026, 10, 22, 16, 1, tzinfo=UTC)
    allowance = usage.allowance(PAT)

    assert allowance.left == 1  # only the 15:00 use is back
    assert allowance.next_back_at == datetime(2026, 10, 22, 16, 5, tzinfo=UTC)


def test_guests_get_3_and_are_told_signing_in_gives_6(clock):
    usage = make_usage(clock)
    use_up(usage, GUEST, 3, clock, minutes_apart=10)

    refusal = usage.try_start(GUEST, "research")

    assert refusal == (
        "Guests get 3 uses an hour, and they're used up. Sign in for 6 an hour, "
        "or try again in 30 minutes."
    )
    assert callable(usage.try_start(PAT, "research"))  # others aren't affected
    assert usage.allowance(GUEST).as_json()["signed_in_allowed"] == 6


def test_guests_are_stored_as_a_hash_never_the_address():
    assert "203.0.113.7" not in GUEST.guest_hash
    assert guest("203.0.113.7", "test-salt") == GUEST
    assert guest("203.0.113.8", "test-salt") != GUEST


def test_everyone_together_gets_15_an_hour(clock):
    usage = make_usage(clock)
    for n in range(15):
        assert callable(usage.try_start(guest(f"10.0.0.{n}", "s"), "research"))

    refusal = usage.try_start(PAT, "research")

    assert refusal.startswith("The app allows 15 uses an hour for everyone together")


def test_nothing_starts_when_the_credit_reserve_is_reached(clock):
    assert usage_refusal(clock, credits_left=99).startswith(
        "The app has used this month's free search credits."
    )
    assert usage_refusal(clock, credits_left=100) is None
    assert usage_refusal(clock, credits_left=None) is None  # Tavily's counter unreadable


def usage_refusal(clock, credits_left):
    started = make_usage(clock, credits_left).try_start(PAT, "research")
    return None if callable(started) else started


def test_a_refused_try_records_nothing_and_a_finished_one_saves_its_credits(clock):
    store = MemoryStore()
    usage = make_usage(clock, store=store)
    finish = usage.try_start(PAT, "research")
    finish(11.0)
    use_up(usage, PAT, 5, clock)

    usage.try_start(PAT, "research")  # refused

    assert len(store.rows) == 6
    assert store.rows[0]["credits"] == 11.0


def test_tavily_credits_are_asked_at_most_every_5_minutes():
    now = [0.0]
    answers = iter([514, 500])
    credits = TavilyCreditsLeft("tvly-test", clock=lambda: now[0])
    credits.ask_tavily = lambda: next(answers)

    assert credits() == 514
    now[0] = 299
    assert credits() == 514
    now[0] = 301
    assert credits() == 500
    assert TavilyCreditsLeft(None)() is None


# ----- Aimed at mutants that survived mutation testing -----


def test_a_use_exactly_an_hour_old_no_longer_counts_for_everyone(clock, monkeypatch):
    monkeypatch.setenv("USES_PER_HOUR_ALL", "1")
    usage = make_usage(clock)
    usage.try_start(GUEST, "research")

    clock.wait(60)

    assert callable(usage.try_start(PAT, "research"))


def test_tavily_is_asked_again_only_after_5_minutes_from_any_start_time():
    now = [10_000.0]
    answers = iter([514, 500])
    credits = TavilyCreditsLeft("tvly-test", clock=lambda: now[0])
    credits.ask_tavily = lambda: next(answers)

    assert credits() == 514
    now[0] += 300
    assert credits() == 514  # exactly 5 minutes: still the saved answer
    now[0] += 1
    assert credits() == 500
