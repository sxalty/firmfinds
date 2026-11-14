"""Uses left per person (the owner's rules, 2026-10-22), with a fake clock and memory store."""

from datetime import UTC, datetime, timedelta

import pytest
from psycopg.conninfo import conninfo_to_dict

from firmfinds.accounts.limits import in_words
from firmfinds.accounts.usage import (
    SEARCHING_PAUSED,
    MemoryStore,
    Person,
    PostgresStore,
    TavilyCreditsLeft,
    Usage,
    encrypted,
    guest,
)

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
    monkeypatch.delenv("CREDITS_KEPT_PER_DAY", raising=False)


@pytest.fixture
def clock():
    return Clock()


def make_usage(clock, credits_left=None, store=None) -> Usage:
    return Usage(store or MemoryStore(), lambda: credits_left, clock=clock)


def use_up(usage, person, count, clock, minutes_apart=0):
    for _ in range(count):
        assert usage.try_start(person, "research") is None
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

    assert usage.try_start(PAT, "discover") is None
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
    assert usage.try_start(PAT, "research") is None  # others aren't affected
    assert usage.allowance(GUEST).as_json()["signed_in_allowed"] == 6


def test_guests_are_stored_as_a_hash_never_the_address():
    assert "203.0.113.7" not in GUEST.guest_hash
    assert guest("203.0.113.7", "test-salt") == GUEST
    assert guest("203.0.113.8", "test-salt") != GUEST


def test_everyone_together_gets_20_an_hour(clock):
    usage = make_usage(clock)
    for n in range(6):
        assert usage.try_start(guest(f"10.0.0.{n}", "s"), "research") is None
    for n in range(14):  # the 20th use overall is the last of these
        assert usage.try_start(Person(user_id=f"user-{n}"), "research") is None

    refusal = usage.try_start(PAT, "research")

    assert refusal.startswith("The app allows 20 uses an hour for everyone together")


def test_nothing_starts_when_the_credit_reserve_is_reached(clock):
    assert usage_refusal(clock, credits_left=99) == SEARCHING_PAUSED
    assert usage_refusal(clock, credits_left=100) is None
    assert usage_refusal(clock, credits_left=None) is None  # Tavily's counter unreadable


def usage_refusal(clock, credits_left):
    return make_usage(clock, credits_left).try_start(PAT, "research")


def test_a_refused_try_records_nothing(clock):
    store = MemoryStore()
    usage = make_usage(clock, store=store)
    use_up(usage, PAT, 6, clock)

    usage.try_start(PAT, "research")  # refused

    assert len(store.rows) == 6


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


def test_a_failed_read_keeps_the_last_count_and_is_tried_again_soon():
    """One failed read used to make the count unknown for 5 minutes, which switched the
    credit limits off for that long (seen 2026-11-12, on the laptop)."""
    now = [0.0]
    answers = iter([514, None, None, 500])
    credits = TavilyCreditsLeft("tvly-test", clock=lambda: now[0])
    credits.ask_tavily = lambda: next(answers)

    assert credits() == 514
    now[0] = 301
    assert credits() == 514  # the read failed: the last count stands
    now[0] = 350
    assert credits() == 514  # not asked again yet
    now[0] = 362
    assert credits() == 514  # asked again a minute after failing, and it failed again
    now[0] = 423
    assert credits() == 500


def test_a_first_read_that_fails_is_unknown_until_the_next_try():
    now = [0.0]
    answers = iter([None, 480])
    credits = TavilyCreditsLeft("tvly-test", clock=lambda: now[0])
    credits.ask_tavily = lambda: next(answers)

    assert credits() is None
    now[0] = 61
    assert credits() == 480


# ----- Aimed at mutants that survived mutation testing -----


def test_a_use_exactly_an_hour_old_no_longer_counts_for_everyone(clock, monkeypatch):
    monkeypatch.setenv("USES_PER_HOUR_ALL", "1")
    usage = make_usage(clock)
    usage.try_start(GUEST, "research")

    clock.wait(60)

    assert usage.try_start(PAT, "research") is None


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


# ----- Abuse review (2026-10-23) -----


def test_all_guests_share_one_pool_so_faking_an_address_gains_nothing(clock):
    # X-Forwarded-For spoofing CVEs 2025-2026: each fake address used to be a new guest.
    usage = make_usage(clock)
    started = [usage.try_start(guest(f"198.51.100.{n}", "s"), "research") for n in range(10)]

    assert sum(s is None for s in started) == 6
    assert started[6].startswith("Guests together get 6 uses an hour")


def test_guests_using_up_their_pool_never_lock_out_signed_in_people(clock):
    usage = make_usage(clock)
    for n in range(20):
        usage.try_start(guest(f"198.51.100.{n}", "s"), "research")

    assert usage.try_start(PAT, "research") is None


def test_everyone_together_gets_40_a_day(clock):
    # Denial of Wallet (Kelly et al. 2021): a slow, steady attack under the hourly cap.
    usage = make_usage(clock)
    started = 0
    for hour in range(6):
        for n in range(10):
            started += usage.try_start(Person(user_id=f"u{hour}-{n}"), "research") is None
        clock.wait(60)

    assert started == 40


# ----- A guest script against everyone else (security cycle, 2026-11-09) -----
# One anonymous visitor could take all 40 of a day's uses in 13 hours, locking accounts
# out until the next day, and the month's search credits in about 35 hours, pausing
# research for everyone until the month ended.


def test_guests_together_get_half_of_a_days_uses_so_accounts_keep_the_rest(clock):
    usage = make_usage(clock)
    started = 0
    for _hour in range(8):
        for n in range(6):
            started += usage.try_start(guest(f"198.51.100.{n}", "s"), "research") is None
        clock.wait(60)

    refusal = usage.try_start(GUEST, "discover")

    assert started == 20
    assert refusal == (
        "Guests together get 20 uses a day, and they're used up. Sign in for your own 6 an hour."
    )
    assert usage.try_start(PAT, "research") is None


def test_a_guests_use_comes_back_to_the_days_pool_a_day_after_it_started(clock):
    usage = make_usage(clock)
    for _hour in range(4):
        for n in range(6):
            usage.try_start(guest(f"198.51.100.{n}", "s"), "research")
        clock.wait(60)
    assert usage.try_start(GUEST, "research") is not None  # 20 used, 4 hours in

    clock.wait(20 * 60 + 1)  # just over a day after the first six

    assert usage.try_start(GUEST, "research") is None


def test_other_pools_keep_half_of_each_day_for_accounts_too(clock):
    usage = make_usage(clock)

    pools = usage.pools

    assert pools["lookups"].all_guests_per_day == 150
    assert pools["lookup searches"].all_guests_per_day == 20
    assert pools["jobs"].all_guests_per_day == 100


# The clock starts on October 22: 10 days of the month are left, today included. With 10
# credits kept for each, the reserve of 100, and room for the brief being started (15),
# guests stop below 215.


def test_guests_cannot_use_the_credits_kept_for_the_rest_of_the_month(clock):
    assert make_usage(clock, credits_left=215).try_start(GUEST, "research") is None

    refusal = make_usage(clock, credits_left=214).try_start(GUEST, "research")

    assert refusal == (
        "New research is paused for guests: the free web searches left right now are kept "
        "for signed-in accounts. Sign in to carry on, or try again in about 9 hours."
    )


def test_accounts_can_use_the_credits_kept_from_guests_down_to_the_reserve(clock):
    usage = make_usage(clock, credits_left=100)

    assert usage.try_start(GUEST, "research") is not None
    assert usage.try_start(PAT, "research") is None
    assert usage.try_start(PAT, "discover") is None


def test_each_new_day_releases_more_credits_to_guests(clock):
    usage = make_usage(clock, credits_left=210)  # 5 short today
    assert usage.try_start(GUEST, "research") is not None

    clock.wait(9 * 60)  # midnight UTC: 9 days left, so guests stop below 205

    assert usage.try_start(GUEST, "research") is None


def test_the_wait_is_until_enough_credits_have_been_released(clock):
    # 25 short at 10 a day: the third midnight from 15:00, 57 hours away.
    refusal = make_usage(clock, credits_left=190).try_start(GUEST, "research")

    assert refusal.endswith("or try again in about 2 days.")


def test_on_the_months_last_day_accounts_still_keep_that_days_credits(clock):
    clock.now = datetime(2026, 10, 31, 23, 0, tzinfo=UTC)

    assert make_usage(clock, credits_left=125).try_start(GUEST, "research") is None
    refusal = make_usage(clock, credits_left=124).try_start(GUEST, "research")
    assert refusal.endswith("or try again in about 1 hour.")  # the new month
    assert make_usage(clock, credits_left=124).try_start(PAT, "research") is None
    assert make_usage(clock, credits_left=99).try_start(GUEST, "research") == SEARCHING_PAUSED


def test_the_month_is_counted_in_utc_like_tavilys(clock):
    clock.now = datetime(2026, 2, 27, 23, 59, tzinfo=UTC)  # 2 days left, today included
    assert make_usage(clock, credits_left=135).try_start(GUEST, "research") is None
    assert make_usage(clock, credits_left=134).try_start(GUEST, "research") is not None

    clock.now = datetime(2028, 2, 27, 23, 59, tzinfo=UTC)  # a leap year: 3 days left

    assert make_usage(clock, credits_left=144).try_start(GUEST, "research") is not None


def test_guests_are_not_paused_when_tavilys_counter_cannot_be_read(clock):
    assert make_usage(clock, credits_left=None).try_start(GUEST, "research") is None


def test_only_what_spends_credits_is_paused_for_guests(clock):
    usage = make_usage(clock, credits_left=150)

    assert usage.try_start(GUEST, "jobs") is None
    assert usage.try_start(GUEST, "lookup") is None
    assert usage.try_start(GUEST, "lookup_search") is not None


def test_the_credits_kept_for_each_day_can_be_changed(clock, monkeypatch):
    monkeypatch.setenv("CREDITS_KEPT_PER_DAY", "5")

    assert make_usage(clock, credits_left=165).try_start(GUEST, "research") is None
    assert make_usage(clock, credits_left=164).try_start(GUEST, "research") is not None


@pytest.mark.parametrize(
    "seconds, words",
    [
        (20, "1 minute"),
        (59 * 60, "59 minutes"),
        (60 * 60, "about 1 hour"),
        (47 * 3600, "about 47 hours"),
        (48 * 3600, "about 2 days"),
        (57 * 3600, "about 2 days"),
        (61 * 3600, "about 3 days"),
    ],
)
def test_a_wait_is_said_in_minutes_hours_or_days(seconds, words):
    assert in_words(seconds) == words


# ----- What the admin dashboard is told about the limits (2026-11-11) -----
# Nothing alerted anyone when a limit started refusing people. The owner chose a note on the
# dashboard over an outside alert service, as a green tick or red cross for each limit
# (2026-11-14). Hourly limits aren't listed: they clear by themselves within the hour.


def by_name(usage: Usage) -> dict[str, tuple[bool, str]]:
    return {row["name"]: (row["ok"], row["detail"]) for row in usage.limits()}


def crossed(usage: Usage) -> list[str]:
    return [row["name"] for row in usage.limits() if not row["ok"]]


def test_every_limit_is_ticked_with_its_numbers_while_none_stops_anyone(clock):
    usage = make_usage(clock, credits_left=900)
    usage.try_start(guest("198.51.100.1", "s"), "research")

    assert by_name(usage) == {
        "Tavily's credit counter": (True, "900 search credits left."),
        "Research for everyone": (True, "Open: above the reserve of 100."),
        "Guests' share of credits": (True, "Open: today guests stop below 215."),
        "Everyone's uses today": (True, "1 of 40 used."),
        "Guests' uses today": (True, "1 of 20 used."),
    }


def test_research_paused_for_everyone_is_crossed_with_guests_too(clock):
    usage = make_usage(clock, credits_left=99)

    assert crossed(usage) == ["Research for everyone", "Guests' share of credits"]
    assert by_name(usage)["Research for everyone"] == (
        False,
        "Paused: 99 credits left, under the reserve of 100. It resumes when the credits "
        "start over on the 1st.",
    )


def test_guests_paused_is_crossed_and_says_for_how_long(clock):
    # October 22, 15:00: guests stop below 215 (see above), and midnight releases 10 more.
    usage = make_usage(clock, credits_left=210)

    assert crossed(usage) == ["Guests' share of credits"]
    assert by_name(usage)["Guests' share of credits"] == (
        False,
        "Paused: today guests stop below 215. Accounts can still research. Guests can "
        "start again in about 9 hours.",
    )


def test_an_unreadable_credit_counter_crosses_the_credit_limits(clock):
    usage = make_usage(clock, credits_left=None)

    assert crossed(usage) == [
        "Tavily's credit counter",
        "Research for everyone",
        "Guests' share of credits",
    ]
    assert by_name(usage)["Tavily's credit counter"] == (
        False,
        "Tavily's credit counter can't be read right now, so the credit limits aren't "
        "applied. The hourly and daily limits still are.",
    )


def test_the_days_uses_used_up_are_crossed(clock):
    usage = make_usage(clock, credits_left=900)
    for _hour in range(4):
        for n in range(6):
            usage.try_start(guest(f"198.51.100.{n}", "s"), "research")
        clock.wait(60)

    guests_full = by_name(usage)
    for n in range(20):
        assert usage.try_start(Person(user_id=f"account-{n}"), "research") is None
    everyone_full = by_name(usage)

    assert guests_full["Guests' uses today"] == (
        False,
        "All 20 used, so guests are refused. Each use comes back a day after it started. "
        "Accounts can still research.",
    )
    assert guests_full["Everyone's uses today"] == (True, "20 of 40 used.")
    assert everyone_full["Everyone's uses today"] == (
        False,
        "All 40 used, so new briefs and company searches are refused. Each use comes back "
        "a day after it started.",
    )


def test_one_ipv6_network_is_one_guest():
    # A home or phone gets a whole /64 of IPv6 addresses to rotate through.
    first = guest("2001:db8:1:2::1", "s")

    assert guest("2001:db8:1:2:ffff:ffff:ffff:ffff", "s") == first
    assert guest("2001:db8:1:3::1", "s") != first


def test_website_lookups_have_their_own_pools_and_do_not_use_up_briefs(clock):
    usage = make_usage(clock)
    lookups = [usage.try_start(GUEST, "lookup") for _ in range(11)]

    assert sum(started is None for started in lookups) == 10
    assert usage.allowance(GUEST).left == 3


def test_paid_lookup_searches_are_few_and_stop_at_the_credit_reserve(clock):
    usage = make_usage(clock)
    searches = [usage.try_start(GUEST, "lookup_search") for _ in range(3)]

    assert sum(started is None for started in searches) == 2
    broke = make_usage(clock, credits_left=50)
    assert broke.try_start(PAT, "lookup_search") == SEARCHING_PAUSED
    assert broke.try_start(PAT, "lookup") is None  # the free AI guess still works


def test_database_connections_are_tested_before_each_use(monkeypatch):
    """Without this, requests failed on connections the database had dropped."""
    import psycopg_pool

    settings = {}

    class RecordingPool:
        check_connection = "test it before use"

        def __init__(self, url, **kwargs):
            settings.update(kwargs)

    monkeypatch.setattr(psycopg_pool, "ConnectionPool", RecordingPool)

    PostgresStore("postgresql://example").pool()

    assert settings["check"] == "test it before use"


@pytest.mark.parametrize(
    "address, mode",
    [
        ("postgresql://u:p@db.example:5432/postgres", "require"),
        ("host=db.example dbname=postgres user=u", "require"),
        ("postgresql://u:p@db.example/postgres?sslmode=verify-full", "verify-full"),
        ("postgresql://u:p@db.example/postgres?sslmode=disable", "disable"),
        ("postgresql://u@localhost/test", None),
        ("postgresql://u@127.0.0.1:5433/test", None),
        ("postgresql://u@[::1]/test", None),
        ("postgresql:///test?host=/tmp/sockets", None),
        ("dbname=test", None),
    ],
)
def test_a_database_elsewhere_is_reached_only_over_an_encrypted_connection(address, mode):
    """Postgres's default only prefers encryption, so someone between the server and the
    database could make the connection fall back to plain text (security cycle,
    2026-11-09). An address that states its own mode, or is on this computer, is kept."""
    assert conninfo_to_dict(encrypted(address)).get("sslmode") == mode


def test_the_connections_are_opened_with_the_encrypted_address(monkeypatch):
    import psycopg_pool

    opened = []

    class RecordingPool:
        check_connection = "test it before use"

        def __init__(self, address, **kwargs):
            opened.append(address)

    monkeypatch.setattr(psycopg_pool, "ConnectionPool", RecordingPool)

    PostgresStore("postgresql://u:p@db.example/postgres").pool()

    assert conninfo_to_dict(opened[0])["sslmode"] == "require"


def test_the_wait_never_runs_past_the_first_of_next_month(clock):
    """Tavily's credits start over on the 1st, so that is the longest guests ever wait."""
    clock.now = datetime(2026, 10, 31, 23, 0, tzinfo=UTC)
    last_day = make_usage(clock, credits_left=100).try_start(GUEST, "research")

    clock.now = datetime(2026, 10, 22, 0, 0, tzinfo=UTC)
    mid_month = make_usage(clock, credits_left=100).try_start(GUEST, "research")

    assert last_day.endswith("or try again in about 1 hour.")
    assert mid_month.endswith("or try again in about 10 days.")
