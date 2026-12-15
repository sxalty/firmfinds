import json
import urllib.error
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from firmfinds.accounts.briefs import MemoryBriefs
from firmfinds.accounts.sign_in import SignIn
from firmfinds.accounts.usage import MemoryStore, Person, Usage, guest
from firmfinds.core.budget import Budget
from firmfinds.discovery.known_websites import KnownWebsites
from firmfinds.jobs.sources import BoardUnavailable
from firmfinds.messages import (
    AI_PAUSED,
    BUSY,
    BUSY_ON_NETWORK,
    RUN_FAILED,
    SEARCHING_PAUSED,
    USES_UNREACHABLE,
)
from firmfinds.prep.posting import PostingFields
from firmfinds.services import MissingKeyError, Services
from firmfinds.web.app import create_app
from firmfinds.web.sheet_html import TAG_TIPS, TAG_TONES, brief_html
from tests.fakes import FakeLLM, FakeSearch, posting_text, run_slot_freed, site_result


def make_client(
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


def no_job_board(url: str):
    """Offline: no careers board has anything (a prep pack would ask the real ones)."""
    raise BoardUnavailable(url)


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
    """A prep sheet for a pasted posting at `company`: its brief is researched first."""
    token = read_posting(client, headers, company)
    return build(client, token, headers, company, website, **more)


def test_the_home_page_is_prep_for_a_job():
    _, client = make_client()

    page = client.get("/").text

    for text in ("Paste a job.", "Build prep sheet", "What a prep sheet looks like"):
        assert text in page
    assert client.get("/static/app.js").status_code == 200


def test_a_sheet_streams_plain_progress_then_the_sheet():
    _, client = make_client()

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
        "Writing talking points and questions",
        "Reading the company's own pages",
    } <= stages
    pack = dict(received)["pack"]
    assert pack["company"] == "Acme"
    # Citations open the source itself, and every cited source has hover data.
    assert 'class="citation" href="https://acme.example' in pack["html"]
    assert all(source["site"] for source in pack["sources"].values())
    assert '<li id="src-1">' in pack["html"]
    assert "Acme" in pack["markdown"].splitlines()[0]


@pytest.mark.parametrize(
    "website, message",
    [
        ("acme", "doesn't look like a website"),
        ("not a site", "doesn't look like a website"),
        ("x" * 300, "doesn't look like a website"),
        # Regression (property test): this crashed the server instead of explaining.
        ("http://[oops", "doesn't look like a website"),
    ],
)
def test_bad_input_is_explained_before_anything_runs(website, message):
    _, client = make_client()

    response = research(client, website=website)

    assert response.status_code == 400
    assert message in response.json()["error"]
    assert client.get("/api/limits").json()["left"] == 3  # no use spent


# The test client's address, as the app sees it (no proxy in front of it).
TEST_VISITOR = guest("testclient", "test-salt")


def test_someone_elses_search_does_not_block_mine():
    # Regression: one app-wide lock let one visitor's run block everyone.
    app, client = make_client()
    app.state.server.runs.take("guest:someone-else")

    assert events(research(client))[-1][0] == "done"


def test_when_the_most_searches_are_running_another_waits():
    app, client = make_client()
    for n in range(app.state.server.runs.size):
        app.state.server.runs.take(f"guest:other-{n}")

    response = research(client)

    assert response.status_code == 429
    assert "busy with other people's prep sheets" in response.json()["error"]


def test_missing_api_keys_are_reported_in_plain_words():
    _, client = make_client(fail_with=MissingKeyError("TAVILY_API_KEY is not set."))

    received = events(research(client))

    assert received[1] == (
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


def test_outdated_notes_are_colored_but_never_inside_a_hover():
    markdown_brief = (
        "- Market cap: $9 billion (may be outdated) [1]\n"
        "- Jane Doe, former CEO (may be outdated) [1]\n\n"
        "## Sources\n[1] Page — https://acme.example/a\n"
    )
    contents = {"https://acme.example/a": "Jane Doe, former CEO (may be outdated) of Acme."}

    page = brief_html(markdown_brief, contents)["html"]

    assert page.count('<span class="tag tone-caution">(may be outdated)</span>') == 2
    assert 'data-quote="<span' not in page and '(may be outdated)</span>"' not in page


def test_labels_explain_themselves_on_hover():
    html = brief_html(BRIEF)["html"]

    tag = '<strong class="tag tone-confirmed" tabindex="0" '
    assert f'{tag}data-tip="Officially reported by the company' in html


def test_a_well_known_company_gets_its_listed_website_with_no_ai_call():
    # "Meta" must give meta.com every time, however the name is typed.
    class CountingLLM(FakeLLM):
        calls = 0

        def structured(self, *args, **kwargs):
            type(self).calls += 1
            return super().structured(*args, **kwargs)

    class OneRow:
        def run(self, query, values):
            assert values == ("meta",)
            return [("Meta", "meta.com")]

    _, client = make_client(llm=CountingLLM(), known_websites=KnownWebsites(OneRow()))

    for typed in ("Meta", "meta", "  META, Inc. "):
        response = client.get("/api/website", params={"company": typed})
        assert response.json()["matches"] == [{"company": "Meta", "website": "meta.com"}]
    assert CountingLLM.calls == 0


class ListedAcme:
    """A known_websites table holding one company, at an address that doesn't name it: one
    that does needs no list to pass the website check."""

    def run(self, query, values):
        return [("Acme", "listed.example")] if values == ("acme",) else []


class UnreadableList:
    """A known_websites table that can't be read."""

    def run(self, query, values):
        raise ConnectionError("database unreachable")


@pytest.mark.parametrize(
    ("company", "website", "table"),
    [("Other Co", "other.example", ListedAcme()), ("Acme", "acme.example", UnreadableList())],
)
def test_an_unlisted_company_or_an_unreadable_list_goes_to_the_ai_lookup(company, website, table):
    llm = FakeLLM(website_options={company: [(company, f"https://{website}")]})
    _, client = make_client(llm=llm, known_websites=KnownWebsites(table))

    response = client.get("/api/website", params={"company": company})

    assert response.json()["matches"] == [{"company": company, "website": website}]


def research_with_site_hiding_its_name(company, website, known):
    """A sheet where the site opens but doesn't mention the name, as big sites do for bots."""
    _, client = make_client(site="name_not_on_page", known_websites=known)
    response = research(client, company=company, website=website)
    return [kind for kind, _ in events(response)]


@pytest.mark.parametrize(
    ("company", "website"),
    [
        ("Acme", "acme.example"),  # its page showed our visit a bot check
        ("Acme Interactive, Inc", "oneacme.example"),  # its page says only "Acme"
    ],
)
def test_a_website_whose_address_names_the_company_is_researched(company, website):
    # Regression: the right website was refused however it was typed, so no sheet was made.
    assert "pack" in research_with_site_hiding_its_name(company, website, None)


def test_a_listed_company_is_researched_even_if_its_site_hides_its_name_from_bots():
    # Regression: companies on the list were found, then refused.
    known = KnownWebsites(ListedAcme())
    kinds = research_with_site_hiding_its_name("Acme", "listed.example", known)

    assert "pack" in kinds


def test_a_listed_company_gets_the_lists_capitals_when_its_pages_dont_show_the_name():
    class NamelessPages(FakeSearch):
        def extract(self, urls, step):
            return dict.fromkeys(urls, "Welcome. Revenue was $2,684 million in 2025.")

    _, client = make_client(search=NamelessPages(), known_websites=KnownWebsites(ListedAcme()))

    response = research(client, company="ACME", website="listed.example")

    pack = dict(events(response))["pack"]
    assert pack["company"] == "Acme"


@pytest.mark.parametrize(
    ("company", "website"),
    [
        ("Acme", "other.example"),  # a listed name with another company's site
        ("Other Corp", "listed.example"),  # a listed site with another company's name
        ("Acme", "listed.example.evil.example"),  # the listed address inside a longer one
        ("Acme", "evil-listed.example"),
        ("Acme", "shop.listed.example"),  # a part of the site is not the listed address
        ("Acme", "https://listed.example@evil.example"),  # looks listed, goes elsewhere
    ],
)
def test_only_the_exact_listed_company_and_site_skip_the_check(company, website):
    kinds = research_with_site_hiding_its_name(company, website, KnownWebsites(ListedAcme()))

    assert "pack" not in kinds


def test_the_check_still_runs_when_the_list_cannot_be_read():
    kinds = research_with_site_hiding_its_name(
        "Acme", "listed.example", KnownWebsites(UnreadableList())
    )

    assert "pack" not in kinds


def test_a_listed_company_works_and_uses_nothing_when_lookups_are_used_up():
    # Free answers shouldn't count, and work even when the hour's lookups are used up.
    store = MemoryStore()
    usage = Usage(store, lambda: None)
    usage.pools["lookups"] = replace(usage.pools["lookups"], per_guest=1)
    _, client = make_client(usage=usage, known_websites=KnownWebsites(ListedAcme()))

    first = client.get("/api/website", params={"company": "Unlisted Co"})
    refused = client.get("/api/website", params={"company": "Another Co"})
    listed = client.get("/api/website", params={"company": "Acme"})

    assert first.status_code == 200
    assert refused.status_code == 429
    assert listed.json()["matches"] == [{"company": "Acme", "website": "listed.example"}]
    lookups = [row for row in store.rows if row["kind"] == "lookup"]
    assert len(lookups) == 1  # only the unlisted company's lookup was counted


def test_listed_lookups_have_their_own_limit_per_visitor():
    app, client = make_client(known_websites=KnownWebsites(ListedAcme()))
    app.state.server.known_rate.per_minute = 2

    answers = [client.get("/api/website", params={"company": "Acme"}) for _ in range(3)]

    assert [answer.status_code for answer in answers] == [200, 200, 429]


def test_the_laptop_app_counts_uses_in_memory_and_reads_everything_else_from_the_database():
    from evals.local_server import local_app

    app = local_app("postgresql://user:password@127.0.0.1:1/none")

    assert isinstance(app.state.server.usage.store, MemoryStore)
    assert not isinstance(app.state.server.briefs, MemoryBriefs)


def test_website_lookup_suggests_a_checked_site_even_during_a_brief():
    llm = FakeLLM(website_options={"Acme": [("Acme Corp", "https://www.acme.example/home")]})
    app, client = make_client(llm=llm)
    app.state.server.runs.take(TEST_VISITOR.key)  # this visitor's brief is running

    response = client.get("/api/website", params={"company": "Acme"})

    assert response.status_code == 200
    assert response.json() == {
        "matches": [{"company": "Acme Corp", "website": "acme.example"}],
        "did_you_mean": [],
        "searched": False,
    }


def test_signed_in_lookups_count_in_the_accounts_own_limit():
    # Regression: the page sent lookups without the sign-in, so a signed-in
    # reader got a guest's 10 an hour. With it, the account has its own 20, and a guest on
    # the same network keeps theirs.
    _, client = make_client(sign_in=OneAccount())
    signed_in = {"Authorization": "Bearer good-token"}

    def look_up(headers=None):
        return client.get("/api/website", params={"company": "Acme"}, headers=headers or {})

    account = [look_up(signed_in).status_code for _ in range(21)]
    guest = [look_up().status_code for _ in range(11)]

    assert account == [200] * 20 + [429]
    assert guest == [200] * 10 + [429]


def test_website_lookup_needs_a_name():
    _, client = make_client()

    response = client.get("/api/website", params={"company": "  "})

    assert response.status_code == 400
    assert response.json()["error"] == "Enter a company name."


def test_page_and_script_are_never_served_from_an_old_cached_copy():
    _, client = make_client()

    for path in ("/", "/static/app.js", "/static/style.css"):
        assert client.get(path).headers["cache-control"] == "no-cache"


def test_a_run_where_the_ai_fails_shows_a_message_not_an_empty_brief():
    class BrokenAI(FakeLLM):
        def run_agent(self, *args, **kwargs):
            raise RuntimeError("over the limit")

        def structured(self, schema, system, user, step):
            if schema is PostingFields:  # the posting is read; the run fails
                return super().structured(schema, system, user, step)
            raise RuntimeError("over the limit")

    _, client = make_client(llm=BrokenAI())

    received = events(research(client))

    kinds = [kind for kind, _ in received]
    assert "pack" not in kinds
    assert ("error", {"message": RUN_FAILED}) in received
    # A retry can still spend credits: the analysts may search again.
    assert "no more search credits" not in RUN_FAILED


def test_a_website_that_doesnt_mention_the_company_stops_before_spending_credits():
    # Regression: after one brief, a new company name was researched with the old
    # company's website, giving correct-looking facts about the wrong company.
    search = FakeSearch()
    _, client = make_client(site="name_not_on_page", search=search)

    received = events(research(client, website="other.example"))

    assert [kind for kind, _ in received] == ["run", "error", "done"]
    assert received[1][1]["message"].startswith("other.example doesn't mention “Acme”")
    assert search.queries == []  # nothing was searched, so no credits were spent


def test_a_website_that_blocks_visits_is_still_researched():
    _, client = make_client(site="blocked")

    assert [kind for kind, _ in events(research(client))][-2:] == ["pack", "done"]


def test_render_can_check_the_app_is_up():
    _, client = make_client()

    assert client.get("/health").json() == {"status": "ok"}


def test_a_guest_over_the_limit_is_told_why_and_nothing_runs():
    class CountingLLM(FakeLLM):
        calls = 0

        def structured(self, *args, **kwargs):
            CountingLLM.calls += 1
            return super().structured(*args, **kwargs)

    app, client = make_client(llm=CountingLLM())
    for _ in range(3):
        assert events(research(client))[-1][0] == "done"
    token = read_posting(client)  # reading a posting is a website lookup, not a use
    calls_before = CountingLLM.calls

    response = build(client, token)

    assert response.status_code == 429
    assert "Sign in for your own 6 an hour" in response.json()["error"]
    assert CountingLLM.calls == calls_before > 0  # the 4th never started
    assert run_slot_freed(app)


class OneAccount:
    """Sign-in that knows one token."""

    def person(self, authorization):
        if authorization == "Bearer good-token":
            return Person(user_id="user-1")
        return None


class PseudoAccounts:
    """Sign-in where "Bearer account-N" is account N."""

    def person(self, authorization):
        if authorization and authorization.startswith("Bearer account-"):
            return Person(user_id=authorization.removeprefix("Bearer "))
        return None


def test_accounts_run_in_parallel_but_each_one_runs_one_at_a_time():
    # Many accounts at once, one run at a time per account; a run refused uses nothing.
    store = MemoryStore()
    app, client = make_client(sign_in=PseudoAccounts(), usage=Usage(store, lambda: None))
    app.state.server.runs.take("user:account-1")  # account 1's sheet is running, on any device

    def research_as(account):
        return research(client, headers={"Authorization": f"Bearer {account}"})

    second_in_same_account = research_as("account-1")
    other_account = events(research_as("account-2"))

    assert second_in_same_account.status_code == 429
    assert second_in_same_account.json()["error"] == BUSY
    assert other_account[-1][0] == "done"
    assert [row["kind"] for row in store.rows].count("research") == 1  # account 2's


def test_a_guest_whose_network_has_a_sheet_running_is_told_it_may_be_someone_elses():
    """Regression: guests count by network, so on campus Wi-Fi a student who had built
    nothing was told "Your prep sheet is still running"."""
    from firmfinds.web.runs import RunSlots

    slots = RunSlots()
    slots.take("guest:campus")

    assert slots.take("guest:campus") == BUSY_ON_NETWORK
    assert slots.take("user:account-1") is None
    assert slots.take("user:account-1") == BUSY


def test_a_signed_in_sheet_uses_one_of_six():
    store = MemoryStore()
    _, client = make_client(usage=Usage(store, lambda: None), sign_in=OneAccount())
    signed_in = {"Authorization": "Bearer good-token"}

    received = events(research(client, headers=signed_in))
    limits = client.get("/api/limits", headers=signed_in).json()

    assert received[-1][0] == "done"
    assert (limits["signed_in"], limits["left"], limits["allowed"]) == (True, 5, 6)
    assert limits["next_back_at"]


def test_a_guest_sees_three_and_a_bad_token_is_a_guest():
    _, client = make_client(sign_in=OneAccount())

    limits = client.get("/api/limits", headers={"Authorization": "Bearer expired"}).json()

    assert limits == {
        "signed_in": False,
        "allowed": 3,
        "left": 3,
        "next_back_at": None,
        "signed_in_allowed": 6,
        "searching_paused": False,
        "ai_paused": False,
    }


def test_when_the_database_is_down_nothing_starts():
    class BrokenStore(MemoryStore):
        def starts_since(self, person, since, kinds):
            raise ConnectionError("database paused")

    app, client = make_client(usage=Usage(BrokenStore(), lambda: None))

    response = client.post("/api/prep/posting", json={"text": posting_text()})

    assert response.status_code == 503
    assert "Couldn't check your remaining uses" in response.json()["error"]
    limits = client.get("/api/limits")
    assert limits.status_code == 503 and limits.json() == {"error": USES_UNREACHABLE}
    assert run_slot_freed(app)


def test_the_page_gets_only_public_sign_in_settings(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://project.supabase.co")
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "sb_publishable_test")
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret")
    _, client = make_client()

    settings = client.get("/api/settings").json()

    assert settings == {
        "supabase_url": "https://project.supabase.co",
        "supabase_key": "sb_publishable_test",
    }


def test_an_unexpected_lookup_failure_is_a_plain_message():
    _, client = make_client(fail_with=RuntimeError("boom"))

    response = client.get("/api/website", params={"company": "Acme"})

    assert response.status_code == 503
    assert "boom" not in response.json()["error"]


def test_a_run_that_never_writes_a_brief_ends_with_a_plain_error(monkeypatch):
    monkeypatch.setattr("firmfinds.web.runs.brief_problem", lambda state: None)

    class NoMarkdown:
        def invoke(self, start, context):
            return start

    monkeypatch.setattr("firmfinds.web.runs.build_research_graph", lambda: NoMarkdown())
    app, client = make_client()

    received = events(research(client))

    assert received[-2:] == [
        (
            "error",
            {"message": RUN_FAILED},
        ),
        ("done", {}),
    ]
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
    # Regression: uvicorn's --forwarded-allow-ips "*" used the leftmost
    # X-Forwarded-For entry, which the visitor controls (cf. CVE-2025-59152).
    from starlette.requests import Request

    from firmfinds.web.pages import visitor_address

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
    # Regression (seen on the live site): the rightmost X-Forwarded-For entry on Render is
    # one of its proxies and changed between requests, so one visitor saw two identities.
    from starlette.requests import Request

    from firmfinds.web.pages import visitor_address

    raw = [(name.encode(), value.encode()) for name, value in headers.items()]
    if "x-forwarded-for" not in headers:
        raw.append((b"x-forwarded-for", b"10.1.0.7"))
    request = Request({"type": "http", "headers": raw, "client": ("10.0.0.1", 5000)})

    assert visitor_address(request) == address


def test_a_second_persons_sheet_reuses_the_first_ones_links_until_a_month_passes():
    from datetime import UTC, datetime, timedelta

    from firmfinds.research.shared_links import MemoryLinks, SavedLinks, key_of

    shared = MemoryLinks()
    search = FakeSearch()
    _, client = make_client(sign_in=OneAccount(), search=search, shared_links=shared)

    def brief_by(visitor):
        search.queries.clear()
        headers = {"Authorization": "Bearer good-token"} if visitor == "account" else {}
        token = read_posting(client, headers)
        search.queries.clear()
        received = events(build(client, token, headers))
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


def test_the_dashboard_answers_only_its_admins_with_each_runs_summary():
    from firmfinds.research.run_stats import MemoryRunStats

    stats = MemoryRunStats()
    _, client = make_client(sign_in=OneAccount(), run_stats=stats, admin_user_ids={"user-1"})
    from tests.web.test_prep import build, pasted

    build(client, pasted(client)["token"])  # a guest's sheet: its summary, without who built it
    admin = {"Authorization": "Bearer good-token"}

    assert client.get("/api/dashboard").status_code == 404  # a guest
    _, other = make_client(sign_in=OneAccount(), run_stats=stats)
    assert other.get("/api/dashboard", headers=admin).status_code == 404  # not an admin
    data = client.get("/api/dashboard", headers=admin).json()

    assert data["now"]["sheets"] == 1
    run = data["recent"][0]
    assert run["company"] == "Acme" and run["source"] == "the pasted text"
    assert "user" not in json.dumps(run).lower() and "testclient" not in json.dumps(run)
    # No dashboard address: it answers exactly like one that never existed.
    missing = client.get("/no-such-page")
    page = client.get("/dashboard")
    assert (page.status_code, page.text) == (missing.status_code, missing.text) == (404, page.text)
    # Only an admin's "uses left" says so, which shows them the Dashboard button.
    assert client.get("/api/limits", headers=admin).json()["admin"] is True
    assert "admin" not in client.get("/api/limits").json()
    assert "admin" not in other.get("/api/limits", headers=admin).json()


def test_the_dashboard_says_which_limits_are_stopping_people():
    """Regression: nothing told an admin when a limit started refusing people."""
    admin = {"Authorization": "Bearer good-token"}
    credits = [10]
    _, client = make_client(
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


# ----- Settings, account deletion and the monthly pause -----


def test_settings_belong_to_the_signed_in_account():
    _, client = make_client(sign_in=OneAccount())
    signed_in = {"Authorization": "Bearer good-token"}

    assert client.get("/api/account/settings").status_code == 401  # guests: browser only
    saved = client.put(
        "/api/account/settings",
        json={"theme": "dark", "text_size": "largest", "font": "lato"},  # font: not a setting
        headers=signed_in,
    )
    bad = client.put("/api/account/settings", json={"theme": "neon"}, headers=signed_in)

    assert saved.status_code == 200 and bad.status_code == 400
    settings = client.get("/api/account/settings", headers=signed_in).json()
    assert (settings["theme"], settings["text_size"]) == ("dark", "largest")
    assert "font" not in settings


def test_an_account_is_deleted_only_after_typing_the_confirmation():
    # What a deletion removes: tests/web/test_journeys.py.
    _, client = make_client(sign_in=OneAccount())
    signed_in = {"Authorization": "Bearer good-token"}

    refused = client.post("/api/account/delete", json={"confirm": "delete"}, headers=signed_in)
    assert refused.status_code == 400 and "delete my account" in refused.json()["error"]
    assert client.post("/api/account/delete", json={"confirm": "x"}).status_code == 401

    deleted = client.post(
        "/api/account/delete", json={"confirm": " Delete my account "}, headers=signed_in
    )

    assert deleted.json() == {"deleted": True}


def test_the_page_is_told_when_searching_is_paused_for_the_month():
    # Visitors should see it before they try, not after.
    usage = Usage(MemoryStore(), lambda: 10)  # 10 credits left: not enough for a sheet
    _, client = make_client(usage=usage)

    assert client.get("/api/limits").json()["searching_paused"] is True
    refused = research(client)
    assert refused.status_code == 429 and refused.json()["error"] == SEARCHING_PAUSED


def test_new_sheets_wait_while_the_ai_is_not_answering_and_spend_nothing():
    """Regression: with the AI down, each sheet spent a use and its web searches before
    its first AI call failed."""
    from firmfinds.ai.health import AIHealth

    store = MemoryStore()
    app, client = make_client(usage=Usage(store, lambda: None))
    app.state.server.ai_health = health = AIHealth()
    token = read_posting(client, None, "Acme")
    health.failed()
    health.failed()

    assert client.get("/api/limits").json()["ai_paused"] is True
    refused = build(client, token, None, "Acme", "acme.example")
    assert refused.status_code == 503 and refused.json()["error"] == AI_PAUSED
    assert [row["kind"] for row in store.rows].count("research") == 0
    looked_up = client.get("/api/website", params={"company": "Nowhere Co"}).json()
    assert looked_up["searched"] is False  # the paid search waits too
    assert "lookup_search" not in [row["kind"] for row in store.rows]

    health.answered()
    assert client.get("/api/limits").json()["ai_paused"] is False
