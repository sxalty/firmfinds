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
from firmfinds.core.models import Candidate
from firmfinds.discovery.known_websites import KnownWebsites
from firmfinds.jobs.finder import Found
from firmfinds.jobs.sources import JobSearchUnavailable, NotFound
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
from tests.ask.test_answer import DATADOG, RAMP
from tests.fakes import FakeLLM, FakeSearch, run_slot_freed, site_result
from tests.jobs.test_finder import job


def make_client(
    tmp_path,
    llm=None,
    fail_with=None,
    site="confirmed",
    usage=None,
    sign_in=None,
    search=None,
    find_jobs=None,
    jobs_on_site=None,
    briefs=None,
    shared_links=None,
    run_stats=None,
    admin_user_ids=None,
    reports=None,
    preferences=None,
    saved_jobs=None,
    saved_companies=None,
    known_websites=None,
    prep_packs=None,
    job_boards=None,
    job_pages=None,
):
    def make_services(label, budget, log):
        if fail_with:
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
        find_jobs=find_jobs
        or (
            lambda criteria: Found([job("Graduate Data Analyst")], "Himalayas", "https://x.example")
        ),
        jobs_on_site=jobs_on_site,
        briefs=briefs,
        shared_links=shared_links,
        run_stats=run_stats,
        admin_user_ids=admin_user_ids if admin_user_ids is not None else set(),
        reports=reports,
        preferences=preferences,
        saved_jobs=saved_jobs,
        saved_companies=saved_companies,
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


def research(client):
    return client.get("/api/research", params={"company": "Acme", "website": "acme.example"})


def test_home_page_explains_both_tasks(tmp_path):
    _, client = make_client(tmp_path)

    page = client.get("/").text

    for text in ("Research a company", "Find companies", "Find jobs", "Company website"):
        assert text in page
    assert client.get("/static/app.js").status_code == 200


def test_research_streams_plain_progress_then_the_brief(tmp_path):
    _, client = make_client(tmp_path)

    received = events(research(client))

    kinds = [kind for kind, _ in received]
    assert kinds[-2:] == ["brief", "done"]
    stages = {data["stage"] for kind, data in received if kind == "step"}
    assert next(d for k, d in received if k == "plan")["steps"] == len(stages)
    assert {
        "Searching the web",
        "Writing the brief",
        "Checking every claim has a source",
        "Fact-checking claims against their sources",
    } <= stages
    assert not any("review" in stage.lower() for stage in stages)  # internal, never shown
    brief = dict(received)["brief"]
    assert brief["company"] == "Acme"
    # Citations open the source itself, and every cited source has hover data.
    assert 'class="citation" href="https://acme.example" target="_blank"' in brief["html"]
    assert brief["sources"]["1"]["site"] == "acme.example"
    assert '<li id="src-1">' in brief["html"]
    assert brief["markdown"].startswith("# Acme")


def test_discovery_streams_company_cards(tmp_path):
    llm = FakeLLM(
        discovery_candidates=[
            Candidate(name="Northwind", website="nw.example", employees="150", source_ids=[1]),
        ]
    )
    _, client = make_client(tmp_path, llm=llm)

    received = events(
        client.get(
            "/api/discover",
            params={
                "industry": "B2B SaaS",
                "location": "Minneapolis",
                "size": "51-200",
            },
        )
    )

    stages = {data["stage"] for kind, data in received if kind == "step"}
    assert dict(received)["plan"]["steps"] == len(stages)
    companies = dict(received)["companies"]
    assert companies["criteria"] == "B2B SaaS · Minneapolis · 51-200 employees"
    card = companies["companies"][0]
    assert card["name"] == "Northwind"
    assert card["research_website"] == "nw.example"
    assert card["size_label"] == "in your range"
    assert any(data.get("stage") == "Visiting websites" for _, data in received)


@pytest.mark.parametrize(
    "url, params, message",
    [
        ("/api/research", {"company": "", "website": "acme.example"}, "Enter a company name."),
        ("/api/research", {"company": "Acme", "website": "acme"}, "doesn't look like a website"),
        ("/api/discover", {"industry": "SaaS", "location": ""}, "Enter a location."),
    ],
)
def test_bad_input_is_explained_before_anything_runs(tmp_path, url, params, message):
    _, client = make_client(tmp_path)

    response = client.get(url, params=params)

    assert response.status_code == 400
    assert message in response.json()["error"]


# The test client's address, as the app sees it (no proxy in front of it).
TEST_VISITOR = guest("testclient", "test-salt")


def test_a_second_search_waits_for_the_first(tmp_path):
    app, client = make_client(tmp_path)
    app.state.runs.take(TEST_VISITOR.key)  # this visitor's brief is running

    response = research(client)

    assert response.status_code == 429
    assert "Your other search is still running" in response.json()["error"]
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
    assert "busy with other people's searches" in response.json()["error"]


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
        ("D9 check_sites", "Visiting websites"),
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
    """Research where the site opens but doesn't mention the name, as big sites do for bots."""
    _, client = make_client(tmp_path, site="name_not_on_page", known_websites=known)
    response = client.get("/api/research", params={"company": company, "website": website})
    return [kind for kind, _ in events(response)]


def test_a_listed_company_is_researched_even_if_its_site_hides_its_name_from_bots(tmp_path):
    # A test of the list, 2026-11-04: Accenture and Zara were found, then refused.
    kinds = research_with_site_hiding_its_name(
        tmp_path, "Acme", "acme.example", KnownWebsites(ListedAcme())
    )

    assert "brief" in kinds


def test_a_listed_company_gets_the_lists_capitals_when_its_pages_dont_show_the_name(tmp_path):
    class NamelessPages(FakeSearch):
        def extract(self, urls, step):
            return dict.fromkeys(urls, "Welcome. Revenue was $2,684 million in 2025.")

    _, client = make_client(
        tmp_path, search=NamelessPages(), known_websites=KnownWebsites(ListedAcme())
    )

    response = client.get("/api/research", params={"company": "ACME", "website": "acme.example"})

    brief = dict(events(response))["brief"]
    assert brief["company"] == "Acme"
    assert brief["markdown"].startswith("# Acme\n")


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

    assert "brief" not in kinds


def test_the_check_still_runs_when_the_list_cannot_be_read(tmp_path):
    class Down:
        def run(self, query, values):
            raise ConnectionError("database unreachable")

    kinds = research_with_site_hiding_its_name(
        tmp_path, "Acme", "acme.example", KnownWebsites(Down())
    )

    assert "brief" not in kinds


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
    assert "brief" not in kinds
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

    assert [kind for kind, _ in events(research(client))][-2:] == ["brief", "done"]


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
    calls_before = CountingLLM.calls

    response = research(client)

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
    app.state.runs.take("user:account-1")  # account 1's brief is running, on any device

    def research_as(account):
        return client.get(
            "/api/research",
            params={"company": "Acme", "website": "acme.example"},
            headers={"Authorization": f"Bearer {account}"},
        )

    second_in_same_account = research_as("account-1")
    other_account = events(research_as("account-2"))

    assert second_in_same_account.status_code == 429
    assert "Your other search is still running" in second_in_same_account.json()["error"]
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


def test_a_signed_in_research_uses_one_of_six_and_saves_its_cost(tmp_path):
    store = MemoryStore()
    _, client = make_client(tmp_path, usage=Usage(store, lambda: None), sign_in=OneAccount())
    signed_in = {"Authorization": "Bearer good-token"}

    received = events(
        client.get(
            "/api/research",
            params={"company": "Acme", "website": "acme.example"},
            headers=signed_in,
        )
    )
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

    response = research(client)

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

    response = client.get("/api/research", params={"company": "Acme", "website": "http://[oops"})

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


def test_job_search_answers_with_job_cards_and_does_not_use_up_briefs(tmp_path):
    usage = Usage(MemoryStore(), lambda: None)
    _, client = make_client(tmp_path, usage=usage)

    response = client.get("/api/jobs", params={"field": "Data analyst", "level": "entry"})

    assert response.status_code == 200
    assert [card["title"] for card in response.json()["jobs"]] == ["Graduate Data Analyst"]
    assert usage.allowance(TEST_VISITOR).used == 0


def test_job_searches_have_their_own_limit(tmp_path):
    _, client = make_client(tmp_path)

    answers = [client.get("/api/jobs", params={"field": "Nurse"}) for _ in range(11)]

    assert [answer.status_code for answer in answers].count(200) == 10  # guests get 10
    assert "job searches" in answers[-1].json()["error"]


def test_bad_job_input_is_explained_and_not_counted(tmp_path):
    usage = Usage(MemoryStore(), lambda: None)
    _, client = make_client(tmp_path, usage=usage)

    response = client.get("/api/jobs", params={"field": "", "company": ""})

    assert response.status_code == 400
    assert response.json()["error"] == "Enter a field or job title, or a company."
    assert usage.store.rows == []


def no_careers_board(criteria):
    return Found([], "", "", found_company=False)


def test_jobs_at_a_company_that_does_not_exist_spend_no_search_credit(tmp_path):
    search = FakeSearch()
    _, client = make_client(tmp_path, site="unreachable", search=search, find_jobs=no_careers_board)

    answer = client.get("/api/jobs", params={"company": "Xqzzyco"}).json()

    assert answer["exists"] is False and answer["jobs"] == []
    assert search.queries == []  # only the 1 AI call that names the company's website


def test_jobs_at_a_company_without_a_careers_board_look_on_its_own_website(tmp_path):
    llm = FakeLLM(website_options={"Apple": [("Apple", "https://www.apple.example")]})
    asked = []

    def own_site(criteria, look_up):
        asked.append(look_up(criteria.company).matches[0].website)
        return Found([], "", "", found_company=False, careers_url="https://apple.example/jobs")

    _, client = make_client(tmp_path, llm=llm, find_jobs=no_careers_board, jobs_on_site=own_site)

    answer = client.get("/api/jobs", params={"company": "Apple"}).json()

    assert asked == ["apple.example"]
    assert answer["exists"] is True and answer["found_company"] is False
    assert answer["careers_url"] == "https://apple.example/jobs"


class CountingLLM(FakeLLM):
    def __init__(self):
        super().__init__()
        self.asked = 0

    def structured(self, *args, **kwargs):
        self.asked += 1
        return super().structured(*args, **kwargs)


def test_checking_companies_for_jobs_counts_as_website_lookups(tmp_path):
    llm = CountingLLM()
    _, client = make_client(tmp_path, llm=llm, site="unreachable", find_jobs=no_careers_board)
    for _ in range(10):  # a guest's hourly website lookups
        client.get("/api/website", params={"company": "Acme"})
    asked_before = llm.asked

    response = client.get("/api/jobs", params={"company": "Xqzzyco"})

    assert response.status_code == 503
    assert "website lookups" in response.json()["error"]
    assert llm.asked == asked_before  # no AI call once the lookups are used up


def test_a_job_search_that_cannot_reach_the_job_sources_says_so(tmp_path):
    def unavailable(criteria):
        raise JobSearchUnavailable("Couldn't reach the job listings right now.")

    _, client = make_client(tmp_path, find_jobs=unavailable)

    response = client.get("/api/jobs", params={"field": "Nurse"})

    assert response.status_code == 503
    assert "Couldn't reach the job listings" in response.json()["error"]


# ----- Ask your briefs -----


def ask(client, question, signed_in=True):
    headers = {"Authorization": "Bearer good-token"} if signed_in else {}
    return client.post("/api/ask", json={"question": question}, headers=headers)


def test_a_question_travels_in_the_requests_body_never_its_address(tmp_path):
    """An address is written to the server's logs; a body isn't (security cycle,
    2026-11-09: Privacy says the logs hold company names, not questions)."""
    _, client = make_client(tmp_path, sign_in=OneAccount())
    headers = {"Authorization": "Bearer good-token"}

    in_address = client.get("/api/ask", params={"question": "Who runs Ramp?"}, headers=headers)

    assert in_address.status_code == 405


def test_asking_needs_sign_in_a_saved_brief_and_a_real_question(tmp_path):
    from firmfinds.accounts.briefs import MemoryBriefs

    briefs = MemoryBriefs()
    _, client = make_client(tmp_path, sign_in=OneAccount(), briefs=briefs)

    assert ask(client, "Who runs Ramp?", signed_in=False).status_code == 401
    assert "Sign in" in ask(client, "Who runs Ramp?", signed_in=False).json()["error"]
    no_briefs = ask(client, "Who runs Ramp?")
    assert no_briefs.status_code == 404 and "no saved briefs" in no_briefs.json()["error"]
    briefs.save("user-1", "Ramp", RAMP.brief)
    assert ask(client, "hi").status_code == 400


def test_a_signed_in_question_gets_a_cited_answer_from_its_briefs(tmp_path):
    from firmfinds.accounts.briefs import MemoryBriefs
    from firmfinds.ask.answer import Answer, AnswerSentence, SearchWords
    from firmfinds.core.models import ClaimCheck, ClaimChecks
    from tests.ask.test_answer import ScriptedLLM, passage_id

    llm = ScriptedLLM(
        SearchWords(companies=["Ramp"], words=["CEO"]),
        lambda sent: Answer(
            sentences=[
                AnswerSentence(
                    text="Ramp's CEO is Eric Glyman.", passage_ids=[passage_id(sent, "Eric")]
                )
            ]
        ),
        ClaimChecks(checks=[ClaimCheck(claim_id=0, reason="States it.", verdict="supported")]),
    )
    briefs = MemoryBriefs()
    briefs.save("user-1", "Ramp", RAMP.brief)
    briefs.save("someone-else", "Datadog", DATADOG.brief)  # never read for user-1
    app, client = make_client(tmp_path, llm=llm, sign_in=OneAccount(), briefs=briefs)

    response = ask(client, "Who runs Ramp?")

    assert response.status_code == 200
    body = response.json()
    assert body["question"] == "Who runs Ramp?"
    assert body["sentences"] == [
        {"text": "Ramp's CEO is Eric Glyman.", "sources": [1, 2], "unconfirmed": False}
    ]
    assert body["sources"][0]["url"] == "https://ramp.example/2"
    assert body["sources"][0]["company"] == "Ramp"
    assert "Olivier" not in json.dumps(llm.calls)
    assert not app.state.asking.busy()


# ----- Everyone's useful links -----


def test_a_second_persons_brief_reuses_the_first_ones_links_until_a_month_passes(tmp_path):
    from datetime import UTC, datetime, timedelta

    from firmfinds.research.shared_links import MemoryLinks, SavedLinks, key_of

    shared = MemoryLinks()
    search = FakeSearch()
    _, client = make_client(tmp_path, sign_in=OneAccount(), search=search, shared_links=shared)

    def brief_by(visitor):
        search.queries.clear()
        headers = {"Authorization": "Bearer good-token"} if visitor == "account" else {}
        received = events(
            client.get(
                "/api/research",
                params={"company": "Acme", "website": "acme.example", "full": "true"},
                headers=headers,
            )
        )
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
    events(research(client))  # a guest's brief: its summary is saved, without who ran it
    admin = {"Authorization": "Bearer good-token"}

    assert client.get("/api/dashboard").status_code == 404  # a guest
    _, other = make_client(tmp_path, sign_in=OneAccount(), run_stats=stats)
    assert other.get("/api/dashboard", headers=admin).status_code == 404  # not an admin
    data = client.get("/api/dashboard", headers=admin).json()

    assert data["this_week"]["briefs"] == 1
    run = data["recent"][0]
    assert run["company"] == "Acme" and run["mode"] == "full"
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
    credits = [50]
    _, client = make_client(
        tmp_path,
        usage=Usage(MemoryStore(), lambda: credits[0]),
        sign_in=OneAccount(),
        admin_user_ids={"user-1"},
    )

    def crossed() -> list[str]:
        limits = client.get("/api/dashboard", headers=admin).json()["limits"]
        assert len(limits) == 5
        return [row["detail"] for row in limits if not row["ok"]]

    paused = crossed()
    credits[0] = 900
    fine = crossed()

    assert paused[0].startswith("Paused: 50 credits left, under the reserve")
    assert fine == []


# ----- Problem reports -----


def test_anyone_can_report_a_line_and_admins_see_it_on_the_dashboard(tmp_path):
    from firmfinds.research.reports import MemoryReports

    reports = MemoryReports()
    _, client = make_client(
        tmp_path, sign_in=OneAccount(), reports=reports, admin_user_ids={"user-1"}
    )
    sent = {"company": "Acme", "line": "Jane Doe, CEO [1]", "reason": "outdated", "note": "left"}

    response = client.post("/api/report", json=sent)  # a guest
    refused = client.post("/api/report", json=sent | {"reason": "hacked"})

    assert response.status_code == 200 and response.json() == {"ok": True}
    assert refused.status_code == 400 and "choose what's wrong" in refused.json()["error"]
    assert len(reports.rows) == 1 and "testclient" not in str(reports.rows)  # not who sent it
    data = client.get("/api/dashboard", headers={"Authorization": "Bearer good-token"}).json()
    assert data["reports_week"] == 1
    assert data["reports"][0]["line"] == "Jane Doe, CEO [1]"


def test_reporting_has_its_own_limit_apart_from_page_loads(tmp_path):
    # Regression (2026-10-30): reports shared the 30-a-minute limit with "uses left",
    # which every page load asks for, so a reader was refused after a few loads.
    _, client = make_client(tmp_path)
    for _ in range(30):
        client.get("/api/limits")
    sent = {"company": "Acme", "line": "Jane Doe, CEO", "reason": "wrong", "note": ""}

    assert client.post("/api/report", json=sent).status_code == 200


# ----- Settings and deleting an account -----


def test_settings_belong_to_the_signed_in_account(tmp_path):
    _, client = make_client(tmp_path, sign_in=OneAccount())
    signed_in = {"Authorization": "Bearer good-token"}

    assert client.get("/api/account/settings").status_code == 401  # guests: browser only
    saved = client.put(
        "/api/account/settings", json={"theme": "dark", "font": "lato"}, headers=signed_in
    )
    bad = client.put("/api/account/settings", json={"theme": "neon"}, headers=signed_in)

    assert saved.status_code == 200 and bad.status_code == 400
    settings = client.get("/api/account/settings", headers=signed_in).json()
    assert (settings["theme"], settings["font"]) == ("dark", "lato")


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
    assert briefs.recent("user-1") == [] and preferences.deleted == ["user-1"]
    assert "user-1" not in preferences.rows


def test_the_page_is_told_when_searching_is_paused_for_the_month(tmp_path):
    # 2026-10-30: visitors should see it before they try, not after.
    usage = Usage(MemoryStore(), lambda: 50)  # 50 credits left, under the 100 reserve
    _, client = make_client(tmp_path, usage=usage)

    assert client.get("/api/limits").json()["searching_paused"] is True
    refused = research(client)
    assert refused.status_code == 429 and "New research is paused" in refused.json()["error"]


def test_a_saved_job_is_listed_newest_first_kept_once_and_can_be_removed(tmp_path):
    _, client = make_client(tmp_path, sign_in=OneAccount())
    signed_in = {"Authorization": "Bearer good-token"}
    analyst = {
        "title": "Data Analyst",
        "company": "Acme",
        "location": "Remote",
        "url": "https://jobs.example/1",
    }
    engineer = analyst | {"title": "Engineer", "url": "https://jobs.example/2"}

    assert client.get("/api/saved-jobs").status_code == 401  # guests keep theirs in the browser
    client.post("/api/saved-jobs", json=analyst, headers=signed_in)
    client.post("/api/saved-jobs", json=engineer, headers=signed_in)
    client.post("/api/saved-jobs", json=analyst, headers=signed_in)  # saved again: still one
    jobs = client.get("/api/saved-jobs", headers=signed_in).json()["items"]

    assert [job["title"] for job in jobs] == ["Data Analyst", "Engineer"]
    assert jobs[0]["url"] == "https://jobs.example/1" and "user_id" not in jobs[0]
    removed = client.delete(f"/api/saved-jobs/{jobs[1]['id']}", headers=signed_in)
    assert removed.json() == {"deleted": 1}
    assert [
        j["title"] for j in client.get("/api/saved-jobs", headers=signed_in).json()["items"]
    ] == ["Data Analyst"]


def test_a_job_without_a_title_or_a_web_address_is_refused(tmp_path):
    _, client = make_client(tmp_path, sign_in=OneAccount())
    signed_in = {"Authorization": "Bearer good-token"}
    good = {
        "title": "Data Analyst",
        "company": "Acme",
        "location": "",
        "url": "https://jobs.example/1",
    }

    for bad in ({"title": "  "}, {"url": "javascript:alert(1)"}, {"url": "jobs.example/1"}):
        refused = client.post("/api/saved-jobs", json=good | bad, headers=signed_in)
        assert refused.status_code == 400
    assert client.get("/api/saved-jobs", headers=signed_in).json() == {"items": []}


ACME = {
    "name": "Acme Analytics",
    "website": "https://acme.example",
    "research_website": "https://acme.example",
    "does": "Dashboards for retailers",
    "location": "Minneapolis, MN",
    "employees": "≈ 120",
    "search": "B2B SaaS in Minneapolis, 51–200 employees",
}


def test_a_saved_company_is_listed_newest_first_kept_once_and_can_be_removed(tmp_path):
    _, client = make_client(tmp_path, sign_in=OneAccount())
    signed_in = {"Authorization": "Bearer good-token"}
    other = ACME | {"name": "Beta Labs", "website": "", "research_website": ""}

    assert client.get("/api/saved-companies").status_code == 401  # guests: in the browser
    client.post("/api/saved-companies", json=ACME, headers=signed_in)
    client.post("/api/saved-companies", json=other, headers=signed_in)
    again = ACME | {"employees": "≈ 130"}
    client.post("/api/saved-companies", json=again, headers=signed_in)  # still one, updated
    companies = client.get("/api/saved-companies", headers=signed_in).json()["items"]

    assert [c["name"] for c in companies] == ["Acme Analytics", "Beta Labs"]
    assert companies[0]["employees"] == "≈ 130" and "user_id" not in companies[0]
    assert companies[0]["search"] == ACME["search"] and companies[1]["website"] == ""
    removed = client.delete(f"/api/saved-companies/{companies[0]['id']}", headers=signed_in)
    assert removed.json() == {"deleted": 1}
    left = client.get("/api/saved-companies", headers=signed_in).json()["items"]
    assert [c["name"] for c in left] == ["Beta Labs"]


def test_a_company_found_with_a_bare_checked_website_can_be_saved(tmp_path):
    _, client = make_client(tmp_path, sign_in=OneAccount())
    signed_in = {"Authorization": "Bearer good-token"}

    saved = client.post(
        "/api/saved-companies",
        json=ACME | {"research_website": "capmation.com"},
        headers=signed_in,
    )

    assert saved.status_code == 200
    assert saved.json()["research_website"] == "https://capmation.com"


def test_a_company_without_a_name_or_with_a_non_https_website_is_refused(tmp_path):
    _, client = make_client(tmp_path, sign_in=OneAccount())
    signed_in = {"Authorization": "Bearer good-token"}

    for bad in (
        {"name": "  "},
        {"website": "javascript:alert(1)"},
        {"research_website": "http://acme.example"},
        {"name": ["not", "text"]},
    ):
        refused = client.post("/api/saved-companies", json=ACME | bad, headers=signed_in)
        assert refused.status_code == 400 and refused.json()["error"]
    assert client.get("/api/saved-companies", headers=signed_in).json() == {"items": []}


def test_saved_lists_belong_to_their_account(tmp_path):
    class TwoAccounts:
        def person(self, header):
            if header in ("Bearer pat", "Bearer classmate"):
                return Person(user_id=header[7:], email=f"{header[7:]}@example.com")
            return None

    _, client = make_client(tmp_path, sign_in=TwoAccounts())
    saved = client.post(
        "/api/saved-companies", json=ACME, headers={"Authorization": "Bearer pat"}
    ).json()
    classmate = {"Authorization": "Bearer classmate"}

    assert client.get("/api/saved-companies", headers=classmate).json() == {"items": []}
    removed = client.delete(f"/api/saved-companies/{saved['id']}", headers=classmate)
    assert removed.json() == {"deleted": 0}


def test_a_saved_card_comes_back_exactly_as_sent(tmp_path):
    _, client = make_client(tmp_path, sign_in=OneAccount())
    signed_in = {"Authorization": "Bearer good-token"}
    card = {
        "name": "Acme Analytics",
        "site_status": "confirmed",
        "named_in": [{"url": "https://news.example/a", "title": "Twin Cities SaaS list"}],
        "employees": "120",
        "employees_is_ai": False,
    }

    client.post("/api/saved-companies", json=ACME | {"card": card}, headers=signed_in)
    saved = client.get("/api/saved-companies", headers=signed_in).json()["items"]

    assert saved[0]["card"] == card


def test_a_card_too_large_to_be_real_is_refused(tmp_path):
    _, client = make_client(tmp_path, sign_in=OneAccount())
    signed_in = {"Authorization": "Bearer good-token"}
    huge = {"does": "x" * 30_000}

    refused = client.post("/api/saved-companies", json=ACME | {"card": huge}, headers=signed_in)

    assert refused.status_code == 400 and "too large" in refused.json()["error"]


def test_the_saved_page_is_the_app_page(tmp_path):
    _, client = make_client(tmp_path)

    page = client.get("/saved")

    assert page.status_code == 200 and 'id="saved-tabs"' in page.text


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


def test_questions_over_the_limit_never_read_the_saved_briefs(tmp_path, monkeypatch):
    """Regression (sweep, 2026-11-06): 200 questions at a limit of 1 an hour read every
    saved brief 200 times."""
    from firmfinds.accounts.briefs import MemoryBriefs

    class CountingBriefs(MemoryBriefs):
        reads = 0

        def everything(self, user_id):
            CountingBriefs.reads += 1
            return super().everything(user_id)

    monkeypatch.setenv("QUESTIONS_PER_HOUR_SIGNED_IN", "1")
    briefs = CountingBriefs()
    briefs.save("user-1", "Ramp", RAMP.brief)
    app, client = make_client(tmp_path, sign_in=OneAccount(), briefs=briefs)

    ask(client, "Who runs Ramp?")
    answers = [ask(client, "Who runs Ramp?").status_code for _ in range(5)]

    assert answers == [429] * 5
    assert CountingBriefs.reads == 1
    assert not app.state.asking.busy()
