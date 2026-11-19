import json
import threading
import urllib.error
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from firmfinds.accounts.briefs import MemoryBriefs
from firmfinds.accounts.sign_in import SignIn
from firmfinds.accounts.usage import MemoryStore, Person, Usage, guest
from firmfinds.core.budget import Budget
from firmfinds.discovery.known_websites import KnownWebsites
from firmfinds.jobs.sources import NotFound
from firmfinds.research.graph import NOTHING_WRITTEN
from firmfinds.services import MissingKeyError, Services
from firmfinds.web.app import (
    BUSY,
    FULL,
    TAG_TIPS,
    TAG_TONES,
    RunSlots,
    brief_html,
    create_app,
    stage_label,
    stream_run,
)
from tests.fakes import FakeLLM, FakeSearch, posting_text, run_slot_freed, site_result


def make_client(
    tmp_path,
    llm=None,
    fail_with=None,
    site="confirmed",
    usage=None,
    sign_in=None,
    search=None,
    briefs=None,
    shared_links=None,
    run_stats=None,
    admin_user_ids=None,
    preferences=None,
    known_websites=None,
    prep_packs=None,
    job_boards=None,
    job_pages=None,
):
    def make_services(label, budget, log):
        if fail_with and label != "posting":  # the posting is read; the run fails
            raise fail_with
        log.runs_dir = tmp_path / "runs"
        return Services(
            search=search or FakeSearch(),
            llm=llm or FakeLLM(),
            budget=budget or Budget(),
            log=log,
            check_site=lambda url, name: site_result(url, site),
        )

    app = create_app(
        make_services,
        usage=usage or Usage(MemoryStore(), lambda: None),
        sign_in=sign_in or SignIn(None),
        salt="test-salt",
        briefs=briefs,
        shared_links=shared_links,
        run_stats=run_stats,
        admin_user_ids=admin_user_ids if admin_user_ids is not None else set(),
        preferences=preferences,
        known_websites=known_websites,
        prep_packs=prep_packs,
        job_boards=job_boards or no_job_board,
        job_pages=job_pages or no_job_page,
    )
    return app, TestClient(app)


def no_job_board(url: str, body: dict | None = None):
    """Offline: no careers board has anything (a prep pack would ask the real ones)."""
    raise NotFound(url)


def no_job_page(url: str) -> tuple[str, str]:
    """Offline: no web page opens."""
    raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)  # type: ignore[arg-type]


def events(response) -> list[tuple[str, dict]]:
    parsed = []
    for chunk in response.text.strip().split("\n\n"):
        kind = chunk.split("\n")[0].removeprefix("event: ")
        parsed.append((kind, json.loads(chunk.split("\n")[1].removeprefix("data: "))))
    return parsed


def read_posting(client, headers=None, company="Acme") -> str:
    """Reads a pasted posting at `company` and returns its token (one website lookup)."""
    answer = client.post("/api/prep/posting", json={"text": posting_text(company)}, headers=headers)
    assert answer.status_code == 200, answer.text
    return answer.json()["token"]


def build(client, token, headers=None, company="Acme", website="acme.example", **more):
    """The prep sheet for a posting read a moment ago (`token`)."""
    params = {"posting": token, "company": company, "website": website} | more
    return client.get("/api/prep", params=params, headers=headers)


def research(client, headers=None, company="Acme", website="acme.example", **more):
    """A prep sheet for a pasted posting at `company`: its brief is researched first, as the
    old site's Research tool did (archive/old-tools branch)."""
    token = read_posting(client, headers, company)
    return build(client, token, headers, company, website, **more)


def test_the_home_page_is_prep_for_a_job_and_nothing_of_the_old_tools(tmp_path):
    _, client = make_client(tmp_path)

    page = client.get("/").text

    for text in ("Paste a job.", "Build prep sheet", "What a prep sheet looks like"):
        assert text in page
    for old in ("Research a company", "Find companies", "Find jobs", "Ask your briefs"):
        assert old not in page
    assert client.get("/static/app.js").status_code == 200


def test_a_sheet_streams_plain_progress_then_the_sheet(tmp_path):
    _, client = make_client(tmp_path)

    received = events(research(client))

    kinds = [kind for kind, _ in received]
    assert kinds[-2:] == ["pack", "done"]
    stages = {data["stage"] for kind, data in received if kind == "step"}
    assert next(d for k, d in received if k == "plan")["steps"] == len(stages)
    assert {
        "Searching the web",
        "Writing the brief",
        "Checking every claim has a source",
        "Fact-checking claims against their sources",
    } <= stages
    assert not any("review" in stage.lower() for stage in stages)  # internal, never shown
    pack = dict(received)["pack"]
    assert pack["company"] == "Acme"
    # Citations open the source itself, and every cited source has hover data.
    assert 'class="citation" href="https://acme.example' in pack["html"]
    assert all(source["site"] for source in pack["sources"].values())
    assert '<li id="src-1">' in pack["html"]
    assert "Acme" in pack["markdown"].splitlines()[0]


@pytest.mark.parametrize(
    "website, message",
    [("acme", "doesn't look like a website"), ("x" * 300, "doesn't look like a website")],
)
def test_bad_input_is_explained_before_anything_runs(tmp_path, website, message):
    _, client = make_client(tmp_path)

    response = research(client, website=website)

    assert response.status_code == 400
    assert message in response.json()["error"]
    assert client.get("/api/limits").json()["left"] == 3  # no use spent


# The test client's address, as the app sees it (no proxy in front of it).
TEST_VISITOR = guest("testclient", "test-salt")


def test_a_second_search_waits_for_the_first(tmp_path):
    app, client = make_client(tmp_path)
    app.state.runs.take(TEST_VISITOR.key)  # this visitor's brief is running

    response = research(client)

    assert response.status_code == 429
    assert "Your other prep sheet is still running" in response.json()["error"]
    app.state.runs.give_back(TEST_VISITOR.key)


def test_someone_elses_search_does_not_block_mine(tmp_path):
    # Regression (attack test): one app-wide lock let one visitor's run block everyone.
    app, client = make_client(tmp_path)
    app.state.runs.take("guest:someone-else")

    assert events(research(client))[-1][0] == "done"


def test_when_the_most_searches_are_running_another_waits(tmp_path):
    app, client = make_client(tmp_path)
    for n in range(app.state.runs.size):
        app.state.runs.take(f"guest:other-{n}")

    response = research(client)

    assert response.status_code == 429
    assert "busy with other people's prep sheets" in response.json()["error"]


def test_missing_api_keys_are_reported_in_plain_words(tmp_path):
    _, client = make_client(tmp_path, fail_with=MissingKeyError("TAVILY_API_KEY is not set."))

    received = events(research(client))

    assert received[0] == (
        "error",
        {"message": "The app isn't set up yet: TAVILY_API_KEY is not set."},
    )
    assert received[-1][0] == "done"


def test_brief_html_cannot_carry_scripts_bad_links_or_images():
    markdown = (
        "# Evil <script>alert(1)</script>\n\n"
        "- Click [here](javascript:alert(1)) or ![x](https://tracker.example/p.png) [1] [9]\n"
        "- See https://acme.example/about.\n\n"
        "## Sources\n\n"
        "[1] Acme <b>home</b> — https://acme.example · official company site  \n"
    )

    html = brief_html(markdown)["html"]

    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "javascript:" not in html
    assert "<img" not in html
    assert (
        'href="https://acme.example" target="_blank" rel="noopener noreferrer" data-source="1"'
        in html
    )
    assert ">[9]<" not in html and "[9]" in html  # no such source, so not a link
    assert '<a href="https://acme.example/about" target="_blank"' in html
    assert "Acme &lt;b&gt;home&lt;/b&gt;" in html


@pytest.mark.parametrize(
    "step, label",
    [
        ("3 search (people)", "Searching the web"),
        ("6 analyst (financials)", "Checking the finances"),
        ("P4 open_roles", "Looking for the company's open roles"),
        ("11 expert_review", None),
    ],
)
def test_steps_are_described_in_plain_english(step, label):
    assert stage_label(step) == label


BRIEF = (
    "# Acme\n\n## Financial transparency\n\n"
    "- **Reported:** Revenue was $1.12 billion in Q2 2026. [1]\n\n"
    "## Sources\n\n[1] Acme results — https://acme.example/q2 · official company site  \n"
)
PAGE = (
    "Acme is a software company. Second quarter revenue grew 36% to $1.12 billion in Q2 2026. "
    "We thank our customers."
)


def test_citation_carries_the_source_sentence_that_supports_the_claim():
    result = brief_html(BRIEF, {"https://acme.example/q2": PAGE})

    assert (
        'data-quote="Second quarter revenue grew 36% to $1.12 billion in Q2 2026."'
        in (result["html"])
    )
    assert result["sources"]["1"] == {
        "title": "Acme results",
        "url": "https://acme.example/q2",
        "site": "acme.example",
        "details": "official company site",
    }


def test_quotes_from_sources_cannot_inject_html():
    page = 'Revenue was $1.12 billion in Q2 2026 "><script>alert(1)</script>.'

    html = brief_html(BRIEF, {"https://acme.example/q2": page})["html"]

    assert "<script>" not in html
    assert "&quot;&gt;&lt;script&gt;" in html


def test_every_label_has_a_color_with_one_meaning():
    assert set(TAG_TONES) == set(TAG_TIPS)
    assert TAG_TONES["Reported"] == "tone-confirmed"
    assert TAG_TONES["⚠ Sources conflict"] == "tone-problem"
    assert TAG_TONES["⚠ May be outdated"] == "tone-caution"


def test_outdated_notes_are_colored_but_never_inside_a_hover():
    markdown_brief = (
        "- Market cap: $9 billion (date not stated; may be outdated) [1]\n"
        "- Jane Doe, former CEO (may be outdated) [1]\n\n"
        "## Sources\n[1] Page — https://acme.example/a\n"
    )
    contents = {"https://acme.example/a": "Jane Doe, former CEO (may be outdated) of Acme."}

    page = brief_html(markdown_brief, contents)["html"]

    assert '<span class="tag tone-caution">(date not stated; may be outdated)</span>' in page
    assert '<span class="tag tone-caution">(may be outdated)</span>' in page
    assert 'data-quote="<span' not in page and '(may be outdated)</span>"' not in page


def test_labels_explain_themselves_on_hover():
    html = brief_html(BRIEF)["html"]

    tag = '<strong class="tag tone-confirmed" tabindex="0" '
    assert f'{tag}data-tip="Officially reported by the company' in html


def test_a_well_known_company_gets_its_listed_website_with_no_ai_call(tmp_path):
    # 2026-11-04: "Meta" must give meta.com every time, however the name is typed.
    class CountingLLM(FakeLLM):
        calls = 0

        def structured(self, *args, **kwargs):
            type(self).calls += 1
            return super().structured(*args, **kwargs)

    class OneRow:
        def run(self, query, values):
            assert values == ("meta",)
            return [("Meta", "meta.com")]

    _, client = make_client(tmp_path, llm=CountingLLM(), known_websites=KnownWebsites(OneRow()))

    for typed in ("Meta", "meta", "  META, Inc. "):
        response = client.get("/api/website", params={"company": typed})
        assert response.json()["matches"] == [{"company": "Meta", "website": "meta.com"}]
    assert CountingLLM.calls == 0


class ListedAcme:
    """A known_websites table holding one company."""

    def run(self, query, values):
        return [("Acme", "acme.example")] if values == ("acme",) else []


def research_with_site_hiding_its_name(tmp_path, company, website, known):
    """A sheet where the site opens but doesn't mention the name, as big sites do for bots."""
    _, client = make_client(tmp_path, site="name_not_on_page", known_websites=known)
    response = research(client, company=company, website=website)
    return [kind for kind, _ in events(response)]


def test_a_listed_company_is_researched_even_if_its_site_hides_its_name_from_bots(tmp_path):
    # A test of the list, 2026-11-04: Accenture and Zara were found, then refused.
    kinds = research_with_site_hiding_its_name(
        tmp_path, "Acme", "acme.example", KnownWebsites(ListedAcme())
    )

    assert "pack" in kinds


def test_a_listed_company_gets_the_lists_capitals_when_its_pages_dont_show_the_name(tmp_path):
    class NamelessPages(FakeSearch):
        def extract(self, urls, step):
            return dict.fromkeys(urls, "Welcome. Revenue was $2,684 million in 2025.")

    _, client = make_client(
        tmp_path, search=NamelessPages(), known_websites=KnownWebsites(ListedAcme())
    )

    response = research(client, company="ACME", website="acme.example")

    pack = dict(events(response))["pack"]
    assert pack["company"] == "Acme"


@pytest.mark.parametrize(
    ("company", "website"),
    [
        ("Acme", "other.example"),  # a listed name with another company's site
        ("Other Corp", "acme.example"),  # a listed site with another company's name
        ("Acme", "acme.example.evil.example"),  # the listed address inside a longer one
        ("Acme", "evil-acme.example"),
        ("Acme", "shop.acme.example"),  # a part of the site is not the listed address
        ("Acme", "https://acme.example@evil.example"),  # looks listed, goes elsewhere
    ],
)
def test_only_the_exact_listed_company_and_site_skip_the_check(tmp_path, company, website):
    kinds = research_with_site_hiding_its_name(
        tmp_path, company, website, KnownWebsites(ListedAcme())
    )

    assert "pack" not in kinds


def test_the_check_still_runs_when_the_list_cannot_be_read(tmp_path):
    class Down:
        def run(self, query, values):
            raise ConnectionError("database unreachable")

    kinds = research_with_site_hiding_its_name(
        tmp_path, "Acme", "acme.example", KnownWebsites(Down())
    )

    assert "pack" not in kinds


def test_a_listed_company_works_and_uses_nothing_when_lookups_are_used_up(tmp_path, monkeypatch):
    # 2026-11-04: free answers shouldn't count, and testing had used up the hour's lookups.
    monkeypatch.setenv("LOOKUPS_PER_HOUR_GUEST", "1")
    store = MemoryStore()
    _, client = make_client(
        tmp_path, usage=Usage(store, lambda: None), known_websites=KnownWebsites(ListedAcme())
    )

    first = client.get("/api/website", params={"company": "Unlisted Co"})
    refused = client.get("/api/website", params={"company": "Another Co"})
    listed = client.get("/api/website", params={"company": "Acme"})

    assert first.status_code == 200
    assert refused.status_code == 429
    assert listed.json()["matches"] == [{"company": "Acme", "website": "acme.example"}]
    lookups = [row for row in store.rows if row["kind"] == "lookup"]
    assert len(lookups) == 1  # only the unlisted company's lookup was counted


def test_listed_lookups_have_their_own_limit_per_visitor(tmp_path):
    app, client = make_client(tmp_path, known_websites=KnownWebsites(ListedAcme()))
    app.state.known_rate.per_minute = 2

    answers = [client.get("/api/website", params={"company": "Acme"}) for _ in range(3)]

    assert [answer.status_code for answer in answers] == [200, 200, 429]


def test_the_laptop_app_counts_uses_in_memory_and_reads_everything_else_from_the_database():
    from evals.local_server import local_app

    app = local_app("postgresql://user:password@127.0.0.1:1/none")

    assert isinstance(app.state.usage.store, MemoryStore)
    assert not isinstance(app.state.briefs, MemoryBriefs)


def test_website_lookup_suggests_a_checked_site_even_during_a_brief(tmp_path):
    llm = FakeLLM(website_options={"Acme": [("Acme Corp", "https://www.acme.example/home")]})
    app, client = make_client(tmp_path, llm=llm)
    app.state.runs.take(TEST_VISITOR.key)  # this visitor's brief is running

    response = client.get("/api/website", params={"company": "Acme"})

    assert response.status_code == 200
    assert response.json() == {
        "matches": [{"company": "Acme Corp", "website": "acme.example"}],
        "did_you_mean": [],
        "searched": False,
    }


def test_signed_in_lookups_count_in_the_accounts_own_limit(tmp_path):
    # Regression (2026-10-31): the page sent lookups without the sign-in, so a signed-in
    # reader got a guest's 10 an hour. With it, the account has its own 20, and a guest on
    # the same network keeps theirs.
    _, client = make_client(tmp_path, sign_in=OneAccount())
    signed_in = {"Authorization": "Bearer good-token"}

    def look_up(headers=None):
        return client.get("/api/website", params={"company": "Acme"}, headers=headers or {})

    account = [look_up(signed_in).status_code for _ in range(21)]
    guest = [look_up().status_code for _ in range(11)]

    assert account == [200] * 20 + [429]
    assert guest == [200] * 10 + [429]


def test_website_lookup_needs_a_name(tmp_path):
    _, client = make_client(tmp_path)

    response = client.get("/api/website", params={"company": "  "})

    assert response.status_code == 400
    assert response.json()["error"] == "Enter a company name."


def test_page_and_script_are_never_served_from_an_old_cached_copy(tmp_path):
    _, client = make_client(tmp_path)

    for path in ("/", "/static/app.js", "/static/style.css"):
        assert client.get(path).headers["cache-control"] == "no-cache"


def test_a_run_where_the_ai_fails_shows_a_message_not_an_empty_brief(tmp_path):
    class BrokenAI(FakeLLM):
        def run_agent(self, *args, **kwargs):
            raise RuntimeError("over the limit")

        def structured(self, *args, **kwargs):
            raise RuntimeError("over the limit")

    _, client = make_client(tmp_path, llm=BrokenAI())

    received = events(research(client))

    kinds = [kind for kind, _ in received]
    assert "pack" not in kinds
    assert ("error", {"message": NOTHING_WRITTEN}) in received


def test_emails_and_phone_numbers_copy_themselves_when_clicked():
    # "click to copy" on the email or number itself, not a separate button.
    markdown = (
        "## How to reach them\n\n"
        "- **Partnerships:** Partner team: partners@acme.example [1]\n"
        "- **Main contact:**\n"
        "    - Main phone: +84 28 3962 3888 [1]\n"
        "    - Sales line: +1 866 329 4466 (press 1 when it answers) [1]\n\n"
        "## Sources\n\n"
        "[1] Contact — https://acme.example/contact · official company site  \n"
    )

    html = brief_html(markdown)["html"]

    copy = (
        '<button type="button" class="copy" data-copy="{0}" data-tip="Click to copy">{0}</button>'
    )
    assert copy.format("partners@acme.example") in html
    assert copy.format("+84 28 3962 3888") in html
    # Only the number is copied; the extension stays as an instruction after it.
    assert (
        copy.format("+1 866 329 4466")
        + '<span class="phone-extension"> (press 1 when it answers)</span>'
    ) in html
    # Several contacts for one team are a sublist.
    assert "<li><strong>Main contact:</strong><ul>" in html


def test_a_hotline_copies_itself_when_clicked():
    markdown = (
        "## How to reach them\n\n"
        "- **Main contact:**\n"
        "    - Hotline (Egypt): 19021 [1]\n"
        "    - Call center (Egypt): 16421 [1]\n\n"
        "## Sources\n\n"
        "[1] Fawry — https://fawry.com · official company site  \n"
    )

    html = brief_html(markdown)["html"]

    assert (
        '<button type="button" class="copy" data-copy="19021" data-tip="Click to copy">'
        "19021</button>"
    ) in html
    assert 'data-copy="16421"' in html


def test_a_website_that_doesnt_mention_the_company_stops_before_spending_credits(tmp_path):
    # Regression: after one brief, a new company name was researched with the old
    # company's website, giving correct-looking facts about the wrong company.
    _, client = make_client(tmp_path, site="name_not_on_page")

    received = events(research(client))

    assert [kind for kind, _ in received] == ["error", "done"]
    assert received[0][1]["message"].startswith("acme.example doesn't mention “Acme”")
    assert not (tmp_path / "runs").exists()  # nothing ran, so no credits were spent


def test_a_website_that_blocks_visits_is_still_researched(tmp_path):
    _, client = make_client(tmp_path, site="blocked")

    assert [kind for kind, _ in events(research(client))][-2:] == ["pack", "done"]


def test_render_can_check_the_app_is_up(tmp_path):
    _, client = make_client(tmp_path)

    assert client.get("/health").json() == {"status": "ok"}


def test_a_guest_over_the_limit_is_told_why_and_nothing_runs(tmp_path):
    class CountingLLM(FakeLLM):
        calls = 0

        def structured(self, *args, **kwargs):
            CountingLLM.calls += 1
            return super().structured(*args, **kwargs)

    app, client = make_client(tmp_path, llm=CountingLLM())
    for _ in range(3):
        assert events(research(client))[-1][0] == "done"
    token = read_posting(client)  # reading a posting is a website lookup, not a use
    calls_before = CountingLLM.calls

    response = build(client, token)

    assert response.status_code == 429
    assert "Guests get 3 uses an hour" in response.json()["error"]
    assert CountingLLM.calls == calls_before > 0  # the 4th never started
    assert run_slot_freed(app)


class OneAccount:
    """Sign-in that knows one token."""

    def person(self, authorization):
        if authorization == "Bearer good-token":
            return Person(user_id="user-1", email="pat@example.com")
        return None


class PseudoAccounts:
    """Sign-in where "Bearer account-N" is account N."""

    def person(self, authorization):
        if authorization and authorization.startswith("Bearer account-"):
            return Person(user_id=authorization.removeprefix("Bearer "))
        return None


def test_accounts_run_in_parallel_but_each_one_runs_one_at_a_time(tmp_path):
    # 2026-10-29: many accounts at once, one run at a time per account.
    app, client = make_client(tmp_path, sign_in=PseudoAccounts())
    app.state.runs.take("user:account-1")  # account 1's sheet is running, on any device

    def research_as(account):
        return research(client, headers={"Authorization": f"Bearer {account}"})

    second_in_same_account = research_as("account-1")
    other_account = events(research_as("account-2"))

    assert second_in_same_account.status_code == 429
    assert "Your other prep sheet is still running" in second_in_same_account.json()["error"]
    assert other_account[-1][0] == "done"


def test_the_cap_on_runs_at_once_is_a_setting(monkeypatch):
    from firmfinds.web.app import MAX_RUNS_AT_ONCE, RunSlots

    monkeypatch.setattr("firmfinds.web.app.load_dotenv", lambda: None)
    monkeypatch.setenv("MAX_RUNS_AT_ONCE", "8")
    assert RunSlots().size == 8
    monkeypatch.setenv("MAX_RUNS_AT_ONCE", "lots")
    assert RunSlots().size == MAX_RUNS_AT_ONCE
    monkeypatch.setenv("MAX_RUNS_AT_ONCE", "0")
    assert RunSlots().size == 1


def test_a_signed_in_sheet_uses_one_of_six(tmp_path):
    store = MemoryStore()
    _, client = make_client(tmp_path, usage=Usage(store, lambda: None), sign_in=OneAccount())
    signed_in = {"Authorization": "Bearer good-token"}

    received = events(research(client, headers=signed_in))
    limits = client.get("/api/limits", headers=signed_in).json()

    assert received[-1][0] == "done"
    assert (limits["signed_in"], limits["email"], limits["left"], limits["allowed"]) == (
        True,
        "pat@example.com",
        5,
        6,
    )
    assert limits["next_back_at"]


def test_a_guest_sees_three_and_a_bad_token_is_a_guest(tmp_path):
    _, client = make_client(tmp_path, sign_in=OneAccount())

    limits = client.get("/api/limits", headers={"Authorization": "Bearer expired"}).json()

    assert limits == {
        "signed_in": False,
        "email": None,
        "allowed": 3,
        "left": 3,
        "next_back_at": None,
        "signed_in_allowed": 6,
        "searching_paused": False,
    }


def test_when_the_database_is_down_nothing_starts(tmp_path):
    class BrokenStore(MemoryStore):
        def starts_since(self, person, since):
            raise ConnectionError("database paused")

    app, client = make_client(tmp_path, usage=Usage(BrokenStore(), lambda: None))

    response = client.post("/api/prep/posting", json={"text": posting_text()})

    assert response.status_code == 503
    assert "Couldn't check your remaining uses" in response.json()["error"]
    assert client.get("/api/limits").status_code == 503
    assert run_slot_freed(app)


def test_the_page_gets_only_public_sign_in_settings(tmp_path, monkeypatch):
    monkeypatch.setattr("firmfinds.accounts.sign_in.load_dotenv", lambda: None)
    monkeypatch.setenv("SUPABASE_URL", "https://project.supabase.co")
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "sb_publishable_test")
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret")
    _, client = make_client(tmp_path)

    settings = client.get("/api/settings").json()

    assert settings == {
        "supabase_url": "https://project.supabase.co",
        "supabase_key": "sb_publishable_test",
    }


def test_a_website_with_a_stray_bracket_is_a_plain_input_error(tmp_path):
    # Regression (property test): this crashed the server instead of explaining.
    _, client = make_client(tmp_path)

    response = research(client, website="http://[oops")

    assert response.status_code == 400
    assert "doesn't look like a website" in response.json()["error"]


def test_an_unexpected_lookup_failure_is_a_plain_message(tmp_path):
    _, client = make_client(tmp_path, fail_with=RuntimeError("boom"))

    response = client.get("/api/website", params={"company": "Acme"})

    assert response.status_code == 503
    assert "boom" not in response.json()["error"]


def test_a_run_that_never_writes_a_brief_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr("firmfinds.web.app.brief_problem", lambda state: None)

    class NoMarkdown:
        def stream(self, start, context, stream_mode):
            yield start

    monkeypatch.setattr("firmfinds.web.app.build_research_graph", lambda: NoMarkdown())
    app, client = make_client(tmp_path)

    received = events(research(client))

    assert ("error", {"message": "The brief couldn't be written. Please try again."}) in received
    assert run_slot_freed(app)


@pytest.mark.parametrize(
    ("forwarded", "address"),
    [
        ("203.0.113.9", "203.0.113.9"),
        ("1.2.3.4, 203.0.113.9", "203.0.113.9"),  # the visitor wrote 1.2.3.4
        ("1.2.3.4,5.6.7.8 , 203.0.113.9", "203.0.113.9"),
        ("", "10.0.0.1"),
    ],
)
def test_the_visitor_address_is_the_one_renders_proxy_added(forwarded, address):
    # Regression (abuse review): uvicorn's --forwarded-allow-ips "*" used the leftmost
    # X-Forwarded-For entry, which the visitor controls (cf. CVE-2025-59152).
    from starlette.requests import Request

    from firmfinds.web.app import visitor_address

    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    request = Request({"type": "http", "headers": headers, "client": ("10.0.0.1", 5000)})

    assert visitor_address(request) == address


@pytest.mark.parametrize(
    ("headers", "address"),
    [
        (
            {"cf-connecting-ip": "203.0.113.9", "x-forwarded-for": "1.2.3.4, 10.1.0.7"},
            "203.0.113.9",
        ),
        ({"cf-connecting-ip": "2001:db8::5"}, "2001:db8::5"),
        ({"cf-connecting-ip": "203.0.113.9, 1.2.3.4"}, "10.1.0.7"),  # not one address: ignored
        ({"cf-connecting-ip": "not an address", "x-forwarded-for": "10.1.0.7"}, "10.1.0.7"),
    ],
)
def test_cloudflares_visitor_address_is_used_first(headers, address):
    # Regression (live check 2026-10-23): the rightmost X-Forwarded-For entry on Render is
    # one of its proxies and changed between requests, so one visitor saw two identities.
    from starlette.requests import Request

    from firmfinds.web.app import visitor_address

    raw = [(name.encode(), value.encode()) for name, value in headers.items()]
    if "x-forwarded-for" not in headers:
        raw.append((b"x-forwarded-for", b"10.1.0.7"))
    request = Request({"type": "http", "headers": raw, "client": ("10.0.0.1", 5000)})

    assert visitor_address(request) == address


def test_a_second_persons_sheet_reuses_the_first_ones_links_until_a_month_passes(tmp_path):
    from datetime import UTC, datetime, timedelta

    from firmfinds.research.shared_links import MemoryLinks, SavedLinks, key_of

    shared = MemoryLinks()
    search = FakeSearch()
    _, client = make_client(tmp_path, sign_in=OneAccount(), search=search, shared_links=shared)

    def brief_by(visitor):
        search.queries.clear()
        headers = {"Authorization": "Bearer good-token"} if visitor == "account" else {}
        token = read_posting(client, headers)
        search.queries.clear()
        received = events(build(client, token, headers, full="true"))
        assert received[-1][0] == "done"
        return list(search.queries)

    first = brief_by("guest")
    saved = shared.get("Acme", "acme.example")
    second = brief_by("account")  # someone else, the same day

    assert saved and saved.links
    assert "Acme leadership team CEO CFO executives" in first
    assert "Acme leadership team CEO CFO executives" not in second
    assert "Acme news" in second  # news is always searched fresh
    assert shared.get("Acme", "acme.example").saved_at == saved.saved_at  # not replaced

    # A month later the links are searched again, and replaced.
    month_ago = datetime.now(UTC) - timedelta(days=31)
    shared.rows[key_of("Acme", "acme.example")] = SavedLinks(saved.links, month_ago)
    third = brief_by("guest")

    assert "Acme leadership team CEO CFO executives" in third
    assert shared.get("Acme", "acme.example").saved_at > month_ago


# ----- Quality dashboard -----


def test_the_dashboard_answers_only_its_admins_with_each_runs_summary(tmp_path):
    from firmfinds.research.run_stats import MemoryRunStats

    stats = MemoryRunStats()
    _, client = make_client(
        tmp_path, sign_in=OneAccount(), run_stats=stats, admin_user_ids={"user-1"}
    )
    from tests.web.test_prep import build, pasted

    build(client, pasted(client)["token"])  # a guest's sheet: its summary, without who built it
    admin = {"Authorization": "Bearer good-token"}

    assert client.get("/api/dashboard").status_code == 404  # a guest
    _, other = make_client(tmp_path, sign_in=OneAccount(), run_stats=stats)
    assert other.get("/api/dashboard", headers=admin).status_code == 404  # not an admin
    data = client.get("/api/dashboard", headers=admin).json()

    assert data["now"]["sheets"] == 1
    run = data["recent"][0]
    assert run["company"] == "Acme" and run["source"] == "the pasted text"
    assert "user" not in json.dumps(run).lower() and "testclient" not in json.dumps(run)
    # No dashboard address: it answers exactly like one that never existed (2026-10-30).
    missing = client.get("/no-such-page")
    page = client.get("/dashboard")
    assert (page.status_code, page.text) == (missing.status_code, missing.text) == (404, page.text)
    # Only an admin's "uses left" says so, which shows them the Dashboard button.
    assert client.get("/api/limits", headers=admin).json()["admin"] is True
    assert "admin" not in client.get("/api/limits").json()
    assert "admin" not in other.get("/api/limits", headers=admin).json()


def test_the_dashboard_says_which_limits_are_stopping_people(tmp_path):
    """Nothing told the owner when a limit started refusing people (security cycle 1)."""
    admin = {"Authorization": "Bearer good-token"}
    credits = [10]
    _, client = make_client(
        tmp_path,
        usage=Usage(MemoryStore(), lambda: credits[0]),
        sign_in=OneAccount(),
        admin_user_ids={"user-1"},
    )

    def crossed() -> list[str]:
        limits = client.get("/api/dashboard", headers=admin).json()["limits"]
        assert len(limits) == 4
        return [row["detail"] for row in limits if not row["ok"]]

    paused = crossed()
    credits[0] = 900
    fine = crossed()

    assert paused[0].startswith("Paused: 10 credits left, fewer than one prep sheet")
    assert fine == []


# ----- Problem reports -----


def test_settings_belong_to_the_signed_in_account(tmp_path):
    _, client = make_client(tmp_path, sign_in=OneAccount())
    signed_in = {"Authorization": "Bearer good-token"}

    assert client.get("/api/account/settings").status_code == 401  # guests: browser only
    saved = client.put(
        "/api/account/settings", json={"theme": "dark", "text_size": "largest"}, headers=signed_in
    )
    bad = client.put("/api/account/settings", json={"theme": "neon"}, headers=signed_in)

    assert saved.status_code == 200 and bad.status_code == 400
    settings = client.get("/api/account/settings", headers=signed_in).json()
    assert (settings["theme"], settings["text_size"]) == ("dark", "largest")


def test_an_account_is_deleted_only_after_typing_the_confirmation(tmp_path):
    from firmfinds.accounts.briefs import MemoryBriefs
    from firmfinds.accounts.settings import MemorySettings

    briefs, preferences = MemoryBriefs(), MemorySettings()
    briefs.save("user-1", "Acme", {"company": "Acme", "markdown": "# Acme"})
    preferences.save("user-1", {"theme": "dark"})
    _, client = make_client(tmp_path, sign_in=OneAccount(), briefs=briefs, preferences=preferences)
    signed_in = {"Authorization": "Bearer good-token"}

    refused = client.post("/api/account/delete", json={"confirm": "delete"}, headers=signed_in)
    assert refused.status_code == 400 and "delete my account" in refused.json()["error"]
    assert client.post("/api/account/delete", json={"confirm": "x"}).status_code == 401

    deleted = client.post(
        "/api/account/delete", json={"confirm": " Delete my account "}, headers=signed_in
    )

    assert deleted.json() == {"deleted": True}
    assert briefs.latest("user-1", "Acme") is None and preferences.deleted == ["user-1"]
    assert "user-1" not in preferences.rows


def test_the_page_is_told_when_searching_is_paused_for_the_month(tmp_path):
    # 2026-10-30: visitors should see it before they try, not after.
    usage = Usage(MemoryStore(), lambda: 10)  # 10 credits left: not enough for a sheet
    _, client = make_client(tmp_path, usage=usage)

    assert client.get("/api/limits").json()["searching_paused"] is True
    refused = research(client)
    assert refused.status_code == 429 and "New research is paused" in refused.json()["error"]


def test_the_next_run_can_start_once_a_result_is_shown():
    """Regression (sweep, 2026-11-06): the hidden review made the next brief answer "Your
    other search is still running" for up to 48 s after a brief appeared."""
    slots = RunSlots(size=2)
    assert slots.take("pat") is None

    finishing = slots.to_background("pat")

    assert slots.take("pat") is None
    slots.give_back(finishing)
    assert slots.take("pat") == BUSY


def test_a_run_finishing_in_the_background_still_counts_towards_the_limit():
    slots = RunSlots(size=1)
    slots.take("pat")

    finishing = slots.to_background("pat")

    assert slots.take("sam") == FULL
    slots.give_back(finishing)
    assert slots.take("sam") is None


def test_a_person_can_start_again_while_the_last_run_finishes_behind_it():
    slots = RunSlots(size=2)
    finish_review, review_began = threading.Event(), threading.Event()

    def work(services, emit):
        emit("brief", {"company": "Acme"})
        emit("finished", {})
        review_began.set()
        finish_review.wait(timeout=5)

    def make_services(label, budget, log):
        return SimpleNamespace(budget=SimpleNamespace(credits_used=0))

    def start_use():
        return lambda credits: None

    stream_run(slots, "pat", make_services, "Acme", None, work, start_use)
    assert review_began.wait(timeout=5)

    assert slots.take("pat") is None
    assert len(slots.running) == 2

    slots.give_back("pat")
    finish_review.set()
