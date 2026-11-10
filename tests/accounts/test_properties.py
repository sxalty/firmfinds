"""Property-based tests (Hypothesis) for uses left: any pattern of clicks over time."""

from datetime import UTC, datetime, timedelta

from hypothesis import given, settings
from hypothesis import strategies as st

from firmfinds.accounts.limits import in_words
from firmfinds.accounts.usage import WINDOW, MemoryStore, Person, Usage, guest

START = datetime(2026, 10, 22, 15, 0, tzinfo=UTC)
ACCOUNT = Person(user_id="user-1", email="pat@example.com")


class Clock:
    def __init__(self):
        self.now = START

    def __call__(self) -> datetime:
        return self.now


people = st.sampled_from([ACCOUNT, guest("10.0.0.1", "salt"), guest("10.0.0.2", "salt")])
clicks = st.lists(
    st.tuples(st.integers(0, 90), people, st.sampled_from(["research", "discover"])),
    max_size=40,
)


@settings(max_examples=200)
@given(clicks)
def test_no_one_ever_gets_more_uses_in_an_hour_than_allowed(pattern):
    clock = Clock()
    store = MemoryStore()
    usage = Usage(store, lambda: None, clock=clock)
    for minutes_later, person, kind in pattern:
        clock.now += timedelta(minutes=minutes_later)
        usage.try_start(person, kind)

        allowance = usage.allowance(person)
        assert 0 <= allowance.left <= allowance.allowed
        if allowance.next_back_at:
            assert clock.now < allowance.next_back_at <= clock.now + WINDOW

    # Within any hour, each person started at most their allowance.
    for person in {person for _, person, _ in pattern}:
        starts = sorted(row["started_at"] for row in store.rows if row["person"] == person)
        allowed = 6 if person.signed_in else 3
        for i, first in enumerate(starts):
            assert sum(first <= later < first + WINDOW for later in starts[i:]) <= allowed


@given(st.text(max_size=40), st.text(max_size=40))
def test_guests_are_hashed_the_same_way_every_time(address, salt):
    first, second = guest(address, salt), guest(address, salt)

    assert first == second
    assert len(first.guest_hash) == 64 and first.guest_hash != address  # a scramble


@given(st.floats(min_value=0, max_value=10**7, allow_nan=False))
def test_waits_are_always_said_in_minutes_hours_or_days(seconds):
    words = in_words(seconds)

    assert words.endswith(("minute", "minutes", "hour", "hours", "days"))
