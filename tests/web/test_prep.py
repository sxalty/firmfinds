"""Prep for a job through the real routes: read a posting, build the prep sheet ("pack"
in the code), save it, reopen it. Offline: the AI, search, careers boards and web pages are
fakes."""

import json
import urllib.error
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from firmfinds.accounts.briefs import MemoryBriefs
from firmfinds.accounts.prep_packs import MemoryPacks
from firmfinds.accounts.usage import MemoryStore, Usage
from firmfinds.core.models import Brief, Bullet
from firmfinds.messages import (
    CLAIM_GONE,
    CLOSED,
    NO_JOB_TITLE,
    NOTHING_GIVEN,
    POSTING_FAILED,
    READ_AGAIN,
    RUN_GONE,
    UNREADABLE,
    UNREADABLE_REQUEST,
)
from firmfinds.prep.company_pages import TOPICS
from firmfinds.prep.posting import PostingFields
from firmfinds.web.runs import BRIEF_STEPS, PACK_STEPS, GuestSheets
from tests.fakes import INVENTED_TALKING_POINT, FakeLLM, FakeSearch, posting_text
from tests.web.test_app import OneAccount, events, make_client
from tests.web.test_journeys import ME, OTHER, TwoAccounts, uses

SIGNED_IN = {"Authorization": "Bearer good-token"}
POSTINGS = Path(__file__).parent.parent / "prep" / "postings"
DISCORD_LINK = "https://job-boards.greenhouse.io/discord/jobs/8927168002"
DISCORD_API = (
    "https://boards-api.greenhouse.io/v1/boards/discord/jobs/8927168002?pay_transparency=true"
)


def boards(answers: dict[str, object]):
    from firmfinds.jobs.sources import BoardUnavailable

    def fetch(url: str):
        if url not in answers:
            raise BoardUnavailable(url)
        return answers[url]

    return fetch


def robots_refused(url: str) -> tuple[str, str]:
    """A site that asks robots to stay away, as LinkedIn does."""
    if url.endswith("/robots.txt"):
        return url, "User-agent: *\nDisallow: /"
    raise AssertionError(f"a page robots.txt refuses was opened: {url}")


def discord_board():
    return boards({DISCORD_API: json.loads((POSTINGS / "greenhouse_discord.json").read_text())})


def pasted(client, headers=None, company="Acme", role="Data Analyst Intern") -> dict:
    answer = client.post(
        "/api/prep/posting", json={"text": posting_text(company, role)}, headers=headers
    )
    assert answer.status_code == 200, answer.text
    return answer.json()


def build(client, token: str, headers=None, company="Acme", website="acme.example", **more):
    params = {"posting": token, "company": company, "website": website} | more
    return events(client.get("/api/prep", params=params, headers=headers))


def pack_of(received: list[tuple[str, dict]]) -> dict:
    return dict(received)["pack"]


# ----- Reading the posting -----


def test_a_pasted_posting_comes_back_with_what_it_states():
    usage = Usage(MemoryStore(), lambda: None)
    _, client = make_client(usage=usage)

    read = pasted(client)

    assert read["posting"] == {
        "company": "Acme",
        "role": "Data Analyst Intern",
        "team": None,
        "skills": [],
        "pay": None,
        "location": None,
        "deadline": None,
        "link": None,
        "read_from": "the pasted text",
    }
    assert read["token"] and read["website"] is None
    assert uses(usage, "lookup") == 1 and uses(usage, "research") == 0


def test_a_company_and_role_typed_alone_are_not_a_way_in():
    """A pack from "Nvidia" and "Software Engineering Intern" alone had no job in it.
    The page has one box for the posting."""
    usage = Usage(MemoryStore(), lambda: None)
    _, client = make_client(usage=usage)

    typed = client.post("/api/prep/posting", json={"company": "Nvidia", "role": "Intern"})
    short = client.post("/api/prep/posting", json={"text": "Nvidia Software Engineering Intern"})

    assert typed.status_code == 400 and short.status_code == 400
    assert "too short" in short.json()["error"]
    assert uses(usage, "lookup") == 0


def test_a_job_link_is_read_into_its_fields():
    llm = FakeLLM(posting_fields=PostingFields(skills=["negotiation", "COBOL"]))
    _, client = make_client(llm=llm, job_boards=discord_board())

    posting = client.post("/api/prep/posting", json={"link": DISCORD_LINK}).json()["posting"]

    assert posting["company"] == "Discord"
    assert posting["role"] == "Account Executive, Mobile Gaming"
    assert posting["team"] == "Advertising Solutions"
    assert posting["pay"] == "$272,000–$306,000 a year"
    assert posting["deadline"] is None
    assert posting["link"] == DISCORD_LINK and posting["read_from"] == "Greenhouse"
    assert posting["skills"] == ["negotiation"]  # the AI's skill that the posting doesn't state


def test_a_link_that_cannot_be_read_says_what_to_do_instead():
    _, client = make_client(job_pages=robots_refused)

    answer = client.post("/api/prep/posting", json={"link": "https://www.linkedin.com/jobs/view/1"})

    assert answer.status_code == 422
    assert "paste it instead" in answer.json()["error"]
    assert "token" not in answer.json()


def test_a_closed_posting_says_so_instead_of_reading_the_careers_page():
    """Regression: Greenhouse answers 404 for a closed job, and its page redirects to the
    company's careers page (Figma's to figma.com/careers), which was read as the posting
    and built into a sheet with a use spent."""
    from firmfinds.jobs.sources import PostingGone
    from firmfinds.research.run_stats import MemoryRunStats

    def closed_board(url: str):
        raise PostingGone(url)

    opened: list[str] = []

    def careers_page(url: str) -> tuple[str, str]:
        opened.append(url)
        return "https://acme.example/careers", "<p>" + "Life at Acme, our teams. " * 40 + "</p>"

    usage, stats = Usage(MemoryStore(), lambda: None), MemoryRunStats()
    _, client = make_client(
        usage=usage, run_stats=stats, job_boards=closed_board, job_pages=careers_page
    )

    answer = client.post("/api/prep/posting", json={"link": DISCORD_LINK})

    assert answer.status_code == 422
    assert answer.json() == {"error": CLOSED}
    assert opened == [] and uses(usage, "research") == 0
    assert not stats.rows  # a closed posting isn't a site refusing FirmFinds


CAREERS_TEXT = "<p>" + "Life at Acme: our teams, our offices and our benefits. " * 30 + "</p>"
JOB_LINK = "https://careers.acme.example/jobs/4711-data-analyst-intern"


def missing(url: str) -> tuple[str, str]:
    raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "page",
    [
        pytest.param(missing, id="the page is missing"),
        pytest.param(
            lambda url: ("https://careers.acme.example/", CAREERS_TEXT),
            id="it redirects to the careers page",
        ),
        pytest.param(
            lambda url: ("https://acme.example/careers?error=true", CAREERS_TEXT),
            id="it redirects to another site's job list",
        ),
        pytest.param(
            lambda url: (url, "<title>Job not found | Acme</title>" + CAREERS_TEXT),
            id="the page says the job is gone",
        ),
    ],
)
def test_a_link_that_no_longer_opens_its_posting_says_so(page):
    """Regression: any page with enough text passed for the posting, so a closed job's
    link (Greenhouse sent one to figma.com/careers) became a sheet with no job in it, at the
    cost of a use."""
    from firmfinds.research.run_stats import MemoryRunStats

    def pages(url: str) -> tuple[str, str]:
        return missing(url) if url.endswith("/robots.txt") else page(url)

    usage, stats = Usage(MemoryStore(), lambda: None), MemoryRunStats()
    _, client = make_client(usage=usage, run_stats=stats, job_pages=pages)

    answer = client.post("/api/prep/posting", json={"link": JOB_LINK})

    assert answer.status_code == 422 and answer.json() == {"error": CLOSED}
    assert uses(usage, "research") == 0
    assert not stats.rows  # not a site refusing FirmFinds


def test_a_page_that_refuses_firmfinds_is_counted_as_a_refusal():
    """Regression: a page answering 403 was taken for a closed posting, so the dashboard
    didn't count the site among those refusing FirmFinds."""
    from firmfinds.research.run_stats import MemoryRunStats

    def pages(url: str) -> tuple[str, str]:
        if url.endswith("/robots.txt"):
            return missing(url)
        raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)  # type: ignore[arg-type]

    stats = MemoryRunStats()
    _, client = make_client(run_stats=stats, job_pages=pages)

    answer = client.post("/api/prep/posting", json={"link": JOB_LINK})

    assert answer.status_code == 422 and answer.json() == {"error": UNREADABLE}
    assert [(row["kind"], row["reason"]) for row in stats.rows] == [("refused", "unreadable")]


def test_a_redirect_that_keeps_the_jobs_number_is_still_read():
    """A site adding a language or a slash to the address is the same posting."""
    landed = "https://careers.acme.example/en-us/jobs/4711/"

    def pages(url: str) -> tuple[str, str]:
        job = "<p>Role: Data Analyst Intern</p>" + CAREERS_TEXT
        return missing(url) if url.endswith("/robots.txt") else (landed, job)

    _, client = make_client(job_pages=pages)

    answer = client.post("/api/prep/posting", json={"link": JOB_LINK})

    assert answer.status_code == 200 and answer.json()["posting"]["read_from"] == "the page"


def test_a_page_with_no_job_title_is_refused_before_any_use_or_search():
    """Regression: a careers page's menus (copied before clicking into a posting shown in a
    frame, or read from its link) passed as a posting, and the same press built a sheet
    with no job, spending a use and a run's searches."""
    usage = Usage(MemoryStore(), lambda: None)
    _, client = make_client(usage=usage)
    menus = "Company: Acme\n" + "Join our talent community and stay up to date. " * 10

    answer = client.post("/api/prep/posting", json={"text": menus})

    assert answer.status_code == 422 and answer.json() == {"error": NO_JOB_TITLE}
    assert uses(usage, "research") == 0


@pytest.mark.parametrize(
    "sent",
    [{}, {"text": "Acme, intern"}, {"link": "http://jobs.example/1"}, {"link": "not a link"}],
)
def test_input_that_cannot_be_used_is_refused_in_plain_words(sent):
    usage = Usage(MemoryStore(), lambda: None)
    _, client = make_client(usage=usage)

    answer = client.post("/api/prep/posting", json=sent)

    assert answer.status_code == 400 and answer.json()["error"]
    assert uses(usage, "lookup") == 0


@pytest.mark.parametrize("sent", [{}, {"link": " ", "text": "\n"}])
def test_nothing_to_read_asks_for_the_posting(sent):
    usage = Usage(MemoryStore(), lambda: None)
    _, client = make_client(usage=usage)

    answer = client.post("/api/prep/posting", json=sent)

    assert answer.status_code == 400 and answer.json()["error"] == NOTHING_GIVEN
    assert uses(usage, "lookup") == 0


def test_when_the_ai_cant_answer_a_pasted_posting_asks_to_try_again():
    # Regression: the empty answer made the page say the posting doesn't name the
    # company, so the reader re-pasted a posting that was fine.
    class LumenOverloaded(FakeLLM):
        def structured(self, schema, system, user, step):
            raise RuntimeError("Error code: 503 - high demand")

    _, client = make_client(llm=LumenOverloaded())

    answer = client.post("/api/prep/posting", json={"text": posting_text()})

    assert answer.status_code == 503 and answer.json() == {"error": POSTING_FAILED}


def test_pasted_text_is_read_and_kept_small():
    llm = FakeLLM(
        posting_fields=PostingFields(
            company="Acme Robotics", role="Intern", pay="$38 - $45 per hour"
        )
    )
    _, client = make_client(llm=llm)
    text = posting_text("Acme Robotics", "Intern") + "Pay: $38 - $45 per hour. Apply soon.\n"

    posting = client.post("/api/prep/posting", json={"text": text}).json()["posting"]
    too_long = client.post("/api/prep/posting", json={"text": "x" * 30_000})

    assert posting["company"] == "Acme Robotics" and posting["pay"] == "$38–$45 an hour"
    assert too_long.status_code in (400, 422)


def test_reading_postings_has_the_lookup_limit():
    _, client = make_client()

    answers = [client.post("/api/prep/posting", json={"text": posting_text()}) for _ in range(12)]

    assert answers[0].status_code == 200 and answers[-1].status_code == 429


# ----- Building the pack -----


def test_a_guest_gets_the_full_pack_for_one_use_and_nothing_is_saved_on_the_server():
    usage, packs = Usage(MemoryStore(), lambda: None), MemoryPacks()
    _, client = make_client(usage=usage, prep_packs=packs)

    received = build(client, pasted(client)["token"])
    kinds = [kind for kind, _ in received]
    pack = pack_of(received)

    assert kinds[:2] == ["run", "plan"]
    assert dict(received)["plan"] == {"steps": BRIEF_STEPS + PACK_STEPS}
    assert kinds[-1] == "done" and "error" not in kinds and "brief" not in kinds
    assert pack["company"] == "Acme" and pack["role"] == "Data Analyst Intern"
    for heading in (
        "The job",
        "Company snapshot",
        "People to know",
        "Why this company",
        "Questions for a recruiter",
        "Questions for a hiring manager",
        "Sources",
    ):
        assert f"<h2>{heading}</h2>" in pack["html"], heading
    assert pack["markdown"].startswith("# Data Analyst Intern at Acme\n")
    assert "id" not in pack and packs.rows == []
    assert pack["claim"]  # held a few minutes, in case the guest signs in meanwhile
    assert uses(usage, "research") == 1


@pytest.mark.parametrize("minutes_ahead", [14 * 60, -12 * 60])
def test_a_sheet_is_dated_by_the_visitors_clock_not_the_servers(minutes_ahead):
    """Regression: the server runs in UTC, so a sheet built at 8 pm in Urbana said it was
    generated the next day, beside a list that said today. UTC+14 and UTC-12 are always
    on different dates, so one of them would fail if the server's date were used."""
    _, client = make_client()
    received = build(client, pasted(client)["token"], utc_offset=str(minutes_ahead))
    today = datetime.now(timezone(timedelta(minutes=minutes_ahead)))
    assert f"Prep sheet generated {today:%Y-%m-%d}" in pack_of(received)["markdown"]


def test_a_sheet_without_a_usable_time_zone_is_dated_in_utc():
    _, client = make_client()
    received = build(client, pasted(client)["token"], utc_offset="9999")
    assert f"Prep sheet generated {datetime.now(UTC):%Y-%m-%d}" in pack_of(received)["markdown"]


def test_progress_names_the_packs_own_steps():
    _, client = make_client()

    stages = [
        data["stage"] for kind, data in build(client, pasted(client)["token"]) if kind == "step"
    ]

    assert "Writing the brief" in stages
    assert "Writing talking points and questions" in stages
    assert "Reading the company's own pages" in stages


def test_the_job_details_copy_on_click_and_missing_ones_are_named_once():
    _, client = make_client(job_boards=discord_board())
    token = client.post("/api/prep/posting", json={"link": DISCORD_LINK}).json()["token"]

    html = pack_of(build(client, token, company="Discord", website="discord.example"))["html"]

    for value in ("Discord", "Account Executive, Mobile Gaming", "$272,000–$306,000 a year"):
        assert f'data-copy="{value}"' in html, value
    # The posting's link is a plain link: no "Copy link" button after it.
    assert f'data-copy="{DISCORD_LINK}"' not in html and "Copy link" not in html
    assert "<strong>Deadline:</strong>" not in html and "Not found on the posting" not in html
    assert "Read from Greenhouse. The posting doesn't say: skills, deadline." in html
    assert f'<a href="{DISCORD_LINK}" target="_blank" rel="noopener noreferrer">' in html


def test_every_snapshot_line_cites_a_source_listed_in_the_pack():
    _, client = make_client()

    pack = pack_of(build(client, pasted(client)["token"]))

    snapshot = (
        pack["html"].split("<h2>Company snapshot</h2>")[1].split("<h2>People to know</h2>")[0]
    )
    assert "Acme sells monitoring software." in snapshot and 'class="citation"' in snapshot
    assert "Revenue: $2.684 billion" in snapshot
    # The fake brief's one development doesn't start with its date, so it isn't news.
    assert "<h3>Recent news</h3>\n<p><em>Not found in the sources checked.</em></p>" in snapshot
    assert pack["sources"] and all(
        source["url"].startswith("https://") for source in pack["sources"].values()
    )
    assert "Valuation" not in snapshot  # the financial checklist, shortened


def test_a_talking_point_with_an_invented_claim_is_left_out_and_counted():
    _, client = make_client()

    pack = pack_of(build(client, pasted(client)["token"]))

    assert "What draws me in: Acme sells monitoring software." in pack["html"]
    assert "Nobel" not in pack["html"] and "Nobel" not in pack["markdown"]
    assert INVENTED_TALKING_POINT not in pack["markdown"]
    assert "1 talking point or question left out" in pack["markdown"]
    why = pack["html"].split("<h2>Why this company</h2>")[1].split("<h2>")[0]
    assert 'class="citation"' in why  # the claim it keeps cites its fact's source


def test_the_pack_still_arrives_when_the_talking_points_cannot_be_written():
    _, client = make_client(llm=FakeLLM(prep_talk=TimeoutError("The AI timed out")))

    received = build(client, pasted(client)["token"])

    assert "couldn't be written" in pack_of(received)["markdown"]
    assert "error" not in dict(received)


def test_values_and_interview_steps_come_from_the_companys_own_pages():
    """Read from the company's own site only, each line citing its page with the page's
    words as its preview; a value whose quote isn't on the page is left out."""
    _, client = make_client()

    html = pack_of(build(client, pasted(client)["token"]))["html"]
    values = html.split("<h2>What they value</h2>")[1].split("<h2>")[0]
    steps = html.split("<h2>How they interview</h2>")[1].split("<h2>")[0]

    assert "Ownership: act like an owner of the whole product" in values
    assert 'data-quote="we act like owners of the whole product"' in values
    assert "Speed" not in values  # its quote isn't on the page
    assert "A 30-minute call with a recruiter" in steps
    assert "official company site" in html


def test_text_from_a_posting_is_shown_as_text_never_as_html():
    _, client = make_client()
    token = pasted(client, role='<img src=x onerror=alert(1)> "Intern"')["token"]

    html = pack_of(build(client, token))["html"]

    assert "<img" not in html and "onerror=alert(1)&gt;" in html


# ----- What is refused, and what it costs -----


def test_a_posting_that_was_never_read_or_is_someone_elses_starts_nothing():
    usage = Usage(MemoryStore(), lambda: None)
    _, client = make_client(usage=usage, sign_in=OneAccount())
    mine = pasted(client, headers=SIGNED_IN)["token"]

    made_up = client.get(
        "/api/prep", params={"posting": "nope", "company": "Acme", "website": "acme.example"}
    )
    as_guest = client.get(
        "/api/prep", params={"posting": mine, "company": "Acme", "website": "acme.example"}
    )

    for answer in (made_up, as_guest):
        assert answer.status_code == 410 and answer.json()["error"] == READ_AGAIN
    assert uses(usage, "research") == 0


def test_a_website_that_is_not_the_companys_costs_a_lookup_not_a_use():
    # Regression: the use was spent before the website was checked, so each try
    # with a wrong website cost one of the hour's uses.
    usage = Usage(MemoryStore(), lambda: None)
    _, client = make_client(usage=usage, site="name_not_on_page")
    token = pasted(client)["token"]

    received = dict(build(client, token))

    assert "doesn't mention" in received["error"]["message"]
    assert received["error"]["field"] == "website"  # the page opens the website box
    assert "pack" not in received
    assert uses(usage, "research") == 0
    assert uses(usage, "lookup") == 2  # reading the posting, then the website refused


def test_with_no_lookup_left_a_wrong_website_costs_the_use():
    # Trying websites is never free: once the hour's lookups are gone, a refusal costs a use.
    usage = Usage(MemoryStore(), lambda: None)
    # One lookup an hour, which reading the posting takes.
    usage.pools["lookups"] = replace(usage.pools["lookups"], per_guest=1)
    _, client = make_client(usage=usage, site="name_not_on_page")
    token = pasted(client)["token"]

    build(client, token)

    assert uses(usage, "lookup") == 1 and uses(usage, "research") == 1


# ----- Saved to the account -----


def test_a_signed_in_pack_is_saved_listed_and_reopened_without_a_use():
    usage, packs, briefs = (
        Usage(MemoryStore(), lambda: None),
        MemoryPacks(),
        MemoryBriefs(),
    )
    _, client = make_client(usage=usage, sign_in=OneAccount(), prep_packs=packs, briefs=briefs)

    sent = pack_of(build(client, pasted(client, SIGNED_IN)["token"], SIGNED_IN))
    [listed] = client.get("/api/prep-packs", headers=SIGNED_IN).json()["packs"]
    reopened = client.get(f"/api/prep-packs/{listed['id']}", headers=SIGNED_IN).json()

    assert sent["id"] == listed["id"]
    assert "claim" not in sent  # saved already: nothing is held to claim
    assert (listed["company"], listed["role"]) == ("Acme", "Data Analyst Intern")
    assert reopened["html"] == sent["html"] and reopened["markdown"] == sent["markdown"]
    assert uses(usage, "research") == 1
    # The company's brief is kept too, so the next sheet on Acme reuses it.
    assert briefs.latest("user-1", "Acme") is not None


def test_download_all_gets_every_saved_sheet_in_one_request():
    # Regression: Download all opened each sheet with its own request, and the
    # 30th of an account's up to 50 sheets was refused as too many requests.
    packs = MemoryPacks()
    saved_at = datetime(2026, 11, 20, tzinfo=UTC)
    for n in range(35):
        sheet = {"company": f"Company {n}", "role": "Intern", "markdown": f"# Sheet {n}"}
        packs.save("user-1", f"https://jobs.example/{n}", sheet, saved_at + timedelta(minutes=n))
    _, client = make_client(sign_in=OneAccount(), prep_packs=packs)

    answer = client.get("/api/prep-packs/download", headers=SIGNED_IN)

    assert answer.status_code == 200
    texts = answer.json()["texts"]
    assert len(texts) == 35 and texts[0] == "# Sheet 34" and texts[-1] == "# Sheet 0"
    assert client.get("/api/prep-packs/download").status_code == 401  # guests' stay in the browser
    assert client.get("/api/limits", headers=SIGNED_IN).status_code == 200


def test_saved_packs_are_listed_newest_first():
    packs = MemoryPacks()
    _, client = make_client(sign_in=OneAccount(), prep_packs=packs)
    for n, role in enumerate(("First", "Second", "Third")):
        packs.save(
            "user-1",
            f"k{n}",
            {"company": "Acme", "role": role},
            datetime(2026, 11, 16, n, tzinfo=UTC),
        )

    answer = client.get("/api/prep-packs", headers=SIGNED_IN).json()["packs"]

    assert [pack["role"] for pack in answer] == ["Third", "Second", "First"]


def test_packs_can_be_deleted_one_by_one_or_all_at_once():
    packs = MemoryPacks()
    _, client = make_client(sign_in=OneAccount(), prep_packs=packs)
    ids = [
        packs.save("user-1", f"k{n}", {"company": "Acme", "role": f"Role {n}"}) for n in range(3)
    ]

    assert client.delete(f"/api/prep-packs/{ids[0]}", headers=SIGNED_IN).json() == {"deleted": 1}
    assert client.get(f"/api/prep-packs/{ids[0]}", headers=SIGNED_IN).status_code == 404
    assert client.delete("/api/prep-packs", headers=SIGNED_IN).json() == {"deleted": 2}
    assert client.get("/api/prep-packs", headers=SIGNED_IN).json() == {"packs": []}


def test_guests_have_no_packs_on_the_server_and_accounts_only_their_own():
    packs = MemoryPacks()
    theirs = packs.save("user-other", "k", {"company": "Secret Co", "role": "Spy"})
    _, client = make_client(sign_in=TwoAccounts(), prep_packs=packs)

    assert client.get("/api/prep-packs").status_code == 401
    assert client.get("/api/prep-packs", headers=ME).json() == {"packs": []}
    assert client.get(f"/api/prep-packs/{theirs}", headers=ME).status_code == 404
    assert client.delete(f"/api/prep-packs/{theirs}", headers=ME).json() == {"deleted": 0}
    assert client.get("/api/prep-packs", headers=OTHER).json()["packs"][0]["role"] == "Spy"


def test_a_failed_save_never_stops_the_pack():
    class BrokenPacks(MemoryPacks):
        def save(self, user_id, key, pack, now=None):
            raise ConnectionError("database down")

    _, client = make_client(sign_in=OneAccount(), prep_packs=BrokenPacks())

    received = dict(build(client, pasted(client, SIGNED_IN)["token"], SIGNED_IN))

    assert "pack" in received and "error" not in received and "id" not in received["pack"]


def claim(client, token: str, headers=SIGNED_IN):
    return client.post("/api/prep-packs/claim", json={"claim": token}, headers=headers)


def test_a_sheet_begun_as_a_guest_is_saved_to_the_account_signed_in_since():
    """Regression: a guest who signed in while their sheet was being built
    got it saved nowhere. The run was a guest's, so the server didn't save it, and the page
    keeps sheets in the browser only for guests."""
    packs = MemoryPacks()
    _, client = make_client(sign_in=OneAccount(), prep_packs=packs)
    pack = pack_of(build(client, pasted(client)["token"]))  # begun as a guest

    claimed = claim(client, pack["claim"])
    [listed] = client.get("/api/prep-packs", headers=SIGNED_IN).json()["packs"]
    reopened = client.get(f"/api/prep-packs/{listed['id']}", headers=SIGNED_IN).json()

    assert claimed.status_code == 200 and claimed.json() == {"id": listed["id"]}
    assert (listed["company"], listed["role"]) == ("Acme", "Data Analyst Intern")
    assert reopened["html"] == pack["html"] and "claim" not in reopened
    again = claim(client, pack["claim"])  # once saved, it's let go
    assert again.status_code == 410 and again.json() == {"error": CLAIM_GONE}


def test_only_a_signed_in_reader_with_the_sheets_own_token_can_claim_it():
    packs = MemoryPacks()
    _, client = make_client(sign_in=OneAccount(), prep_packs=packs)
    pack = pack_of(build(client, pasted(client)["token"]))

    assert claim(client, pack["claim"], headers=None).status_code == 401
    assert claim(client, pack["claim"] + "x").status_code == 410
    for wrong in ("", "x" * 101):
        assert claim(client, wrong).json() == {"error": UNREADABLE_REQUEST}
    assert packs.rows == []
    assert claim(client, pack["claim"]).status_code == 200  # still there for its reader


def test_a_claim_that_cannot_be_saved_can_be_tried_again():
    class BrokenPacks(MemoryPacks):
        def save(self, user_id, key, pack, now=None):
            raise ConnectionError("database down")

    app, client = make_client(sign_in=OneAccount(), prep_packs=BrokenPacks())
    pack = pack_of(build(client, pasted(client)["token"]))

    answer = claim(client, pack["claim"])

    assert answer.status_code == 503
    assert app.state.server.guest_sheets.get(pack["claim"]) is not None


def test_a_guests_sheet_is_held_ten_minutes_and_at_most_a_hundred_at_once():
    now = [0.0]
    held = GuestSheets(clock=lambda: now[0])
    first = held.keep("job-1", {"title": "First"})

    assert held.get(first) == ("job-1", {"title": "First"})
    now[0] = 599
    assert held.get(first) is not None
    now[0] = 600
    assert held.get(first) is None
    tokens = [held.keep(f"job-{n}", {}) for n in range(101)]
    assert held.get(tokens[0]) is None and held.get(tokens[1]) is not None  # the oldest go
    assert len(held.kept) == 100


# ----- A second job at a company researched today -----


def only_company_pages(queries: list[str]) -> bool:
    """The searches a sheet makes for the company's values and interview process."""
    return all(query.endswith(tuple(TOPICS_ENDINGS)) for query in queries)


TOPICS_ENDINGS = [topic.removeprefix("{company}") for topic in TOPICS.values()]


def test_a_second_job_at_the_same_company_reuses_todays_brief_without_new_research():
    usage, search = Usage(MemoryStore(), lambda: None), FakeSearch()
    briefs = MemoryBriefs()
    _, client = make_client(usage=usage, sign_in=OneAccount(), briefs=briefs, search=search)
    build(client, pasted(client, SIGNED_IN, role="Data Analyst Intern")["token"], SIGNED_IN)
    searches = len(search.queries)

    received = build(client, pasted(client, SIGNED_IN, role="Marketing Intern")["token"], SIGNED_IN)
    pack = pack_of(received)

    # No new research: only the company's own pages are looked up again, which the shared
    # search cache answers for free within a day.
    assert only_company_pages(search.queries[searches:])
    assert dict(received)["plan"] == {"steps": PACK_STEPS}
    assert pack["role"] == "Marketing Intern" and "Acme sells monitoring software." in pack["html"]
    assert "No new research was needed" in pack["markdown"]
    assert uses(usage, "research") == 2  # still one use each
    assert len(client.get("/api/prep-packs", headers=SIGNED_IN).json()["packs"]) == 2


def test_a_brief_older_than_a_day_is_researched_again():
    search, briefs = FakeSearch(), MemoryBriefs()
    _, client = make_client(sign_in=OneAccount(), briefs=briefs, search=search)
    build(client, pasted(client, SIGNED_IN)["token"], SIGNED_IN)
    then = (datetime.now(UTC) - timedelta(days=3)).isoformat()
    for row in briefs.rows:
        row["brief"]["research"] |= {"researched_at": then, "full_research_at": then}
        row["saved_at"] = datetime.now(UTC) - timedelta(days=3)
    searches = len(search.queries)

    pack = pack_of(
        build(client, pasted(client, SIGNED_IN, role="Marketing Intern")["token"], SIGNED_IN)
    )

    assert len(search.queries) > searches
    assert "No new research was needed" not in pack["markdown"]


def test_the_same_name_on_another_website_is_researched_not_reused():
    """Mercury the bank and Mercury the insurer: a sheet for one must never be cut from a
    brief on the other, though the account researched it an hour ago."""
    search = FakeSearch()
    _, client = make_client(sign_in=OneAccount(), briefs=MemoryBriefs(), search=search)
    build(client, pasted(client, SIGNED_IN)["token"], SIGNED_IN, website="acme.example")
    searches = len(search.queries)

    other = build(
        client,
        pasted(client, SIGNED_IN, role="Marketing Intern")["token"],
        SIGNED_IN,
        website="acme-anvils.example",
    )

    assert len(search.queries) > searches
    assert "No new research was needed" not in pack_of(other)["markdown"]


def test_how_the_website_is_typed_does_not_stop_the_reuse():
    search = FakeSearch()
    _, client = make_client(sign_in=OneAccount(), briefs=MemoryBriefs(), search=search)
    build(client, pasted(client, SIGNED_IN)["token"], SIGNED_IN, website="acme.example")
    searches = len(search.queries)

    received = build(
        client,
        pasted(client, SIGNED_IN, role="Marketing Intern")["token"],
        SIGNED_IN,
        website="https://WWW.Acme.example/about",
    )

    assert "error" not in dict(received)
    assert only_company_pages(search.queries[searches:])
    assert "No new research was needed" in pack_of(received)["markdown"]


# ----- The page -----


@pytest.mark.parametrize("path", ["/sign-in", "/create-account"])
def test_a_link_to_sign_in_opens_over_the_home_page(path):
    """The pop-up's own addresses show the home page behind it, not an empty page."""
    _, client = make_client()

    page = client.get(path)

    assert page.status_code == 200 and 'id="home-prep"' in page.text
    assert '<meta name="robots" content="noindex" />' in page.text


# ----- The dashboard's summaries -----


def test_each_sheet_and_each_refused_link_is_counted_for_the_dashboard():
    from firmfinds.research.run_stats import MemoryRunStats

    stats = MemoryRunStats()
    _, client = make_client(run_stats=stats, job_boards=discord_board(), job_pages=robots_refused)
    token = client.post("/api/prep/posting", json={"link": DISCORD_LINK}).json()["token"]
    build(client, token, company="Discord", website="discord.example", found_by="search")
    client.post("/api/prep/posting", json={"link": "https://www.linkedin.com/jobs/view/1"})

    sheet = next(r for r in stats.rows if r.get("kind") == "sheet")
    refused = next(r for r in stats.rows if r.get("kind") == "refused")
    assert (sheet["source"], sheet["site"]) == ("Greenhouse", "job-boards.greenhouse.io")
    assert sheet["found_by"] == "search" and sheet["brief"] == "new"
    assert "Pay" in sheet["fields"] and "tavily_credits" in sheet  # the fakes cost nothing
    assert refused["site"] == "linkedin.com" and refused["reason"] == "unreadable"


def test_the_server_decides_when_a_website_came_from_the_list():
    """The page's word is taken only for what the server can't see itself."""
    from firmfinds.research.run_stats import MemoryRunStats

    class Listed:
        def listed(self, company: str, website: str):
            return "Acme" if website.endswith("acme.example") else None

        def find(self, name: str):
            return None

    stats = MemoryRunStats()
    _, client = make_client(run_stats=stats, known_websites=Listed())
    build(client, pasted(client)["token"], found_by="typed")

    sheet = next(r for r in stats.rows if r.get("kind") == "sheet")
    assert sheet["found_by"] == "list"


# ----- Practice interview -----

PRACTICE = {
    "company": "Acme",
    "role": "Data Analyst Intern",
    "question": "Tell me about a time you built a dashboard to help someone decide.",
    "posting_lines": ["You'll build dashboards and reports with SQL and Python."],
    "values": [],
}
FULL_ANSWER = (
    "At the campus club last spring, sign-ups were dropping. "
    "I built a SQL dashboard of weekly sign-ups for the board. "
    "The board moved the event night, so sign-ups rose 20% in a month."
)


def test_a_sheet_carries_what_its_practice_interview_needs():
    _, client = make_client()

    practice = pack_of(build(client, pasted(client)["token"]))["practice"]

    assert practice["questions"] == ["Tell me about a time you explained data to someone."]
    assert any("SQL and Python" in line for line in practice["posting_lines"])
    assert practice["values"] == ["Ownership: act like an owner of the whole product"]
    # "Why do you want to work here?" is judged against the sheet's company facts.
    assert "Acme sells monitoring software." in practice["company_facts"]


def test_an_answer_gets_a_score_feedback_and_one_follow_up():
    usage = Usage(MemoryStore(), lambda: None)
    _, client = make_client(usage=usage)

    answer = client.post("/api/practice", json=PRACTICE | {"answer": FULL_ANSWER})

    assert answer.status_code == 200, answer.text
    feedback = answer.json()
    assert feedback["score"] == 5
    assert {part["name"] for part in feedback["parts"]} == {
        "situation",
        "action",
        "result",
        "fit",
    }
    assert all(part["quote"] in FULL_ANSWER for part in feedback["parts"])
    assert feedback["follow_up"].endswith("?")
    assert uses(usage, "practice") == 1 and uses(usage, "research") == 0


def test_a_too_short_answer_is_refused_before_a_use_or_an_ai_call():
    usage = Usage(MemoryStore(), lambda: None)
    _, client = make_client(usage=usage)

    answer = client.post("/api/practice", json=PRACTICE | {"answer": "I did it."})

    assert answer.status_code == 400 and "a little more" in answer.json()["error"]
    assert uses(usage, "practice") == 0


def test_practice_has_its_own_hourly_limit():
    usage = Usage(MemoryStore(), lambda: None)
    usage.pools["practice"] = replace(usage.pools["practice"], per_guest=2)
    _, client = make_client(usage=usage)

    codes = [
        client.post("/api/practice", json=PRACTICE | {"answer": FULL_ANSWER}).status_code
        for _ in range(3)
    ]

    assert codes == [200, 200, 429]


def test_an_overlong_answer_or_context_is_refused():
    _, client = make_client()

    too_long = client.post("/api/practice", json=PRACTICE | {"answer": "word " * 1000})
    too_many = client.post(
        "/api/practice",
        json=PRACTICE | {"answer": FULL_ANSWER, "posting_lines": ["line"] * 50},
    )

    assert too_long.status_code == 422 and too_many.status_code == 422
    # In words the page shows, like every refusal: FastAPI's own answer has no "error", so
    # the page said FirmFinds "may be waking up".
    assert too_long.json() == {"error": UNREADABLE_REQUEST}


def test_a_request_in_the_wrong_form_gets_a_plain_error_that_names_no_field():
    _, client = make_client()

    no_question = client.post("/api/practice", json={"answer": FULL_ANSWER})
    not_json = client.post(
        "/api/practice", content=b"{", headers={"Content-Type": "application/json"}
    )

    for answer in (no_question, not_json):
        assert answer.status_code == 422 and answer.json() == {"error": UNREADABLE_REQUEST}


def test_why_this_company_is_judged_against_the_sheets_facts():
    _, client = make_client()
    why = PRACTICE | {
        "question": "Why do you want to work at Acme?",
        "kind": "why",
        "company_facts": ["Acme sells monitoring software for cloud teams."],
    }

    generic = client.post(
        "/api/practice",
        json=why
        | {"answer": "Acme is a great company and I really want to work there for my career."},
    ).json()
    specific = client.post(
        "/api/practice",
        json=why
        | {
            "answer": "Acme sells monitoring "
            "software for cloud teams. I use those dashboards in class, so I care about it."
        },
    ).json()

    assert specific["score"] > generic["score"]
    assert generic["fact_to_use"] == "Acme sells monitoring software for cloud teams."


class OnePageTldr(FakeLLM):
    """The writer's TL;DR: two lines from the same page, the second on how Acme makes money."""

    def structured(self, schema, system, user, step):
        answer = super().structured(schema, system, user, step)
        if isinstance(answer, Brief):
            answer.tldr = [
                Bullet(text="Acme sells monitoring software.", source_ids=[1]),
                Bullet(text="Revenue was $2,684 million in 2025.", source_ids=[1]),
            ]
            answer.financials = []
        return answer


def test_a_line_keeps_its_hover_quote_when_its_whole_section_cites_one_page():
    """Regression: when every line of a section cited the same page, the brief cited it
    once above them ("All from [1]"), so on the sheet those lines had no quote under their
    citation; 2 of 15 briefs did that."""
    _, client = make_client(llm=OnePageTldr())
    html = pack_of(build(client, pasted(client)["token"]))["html"]
    money = html.split("<li>Revenue was", 1)[1].split("</li>", 1)[0]  # amounts show in words
    assert 'data-quote="Revenue was $2,684 million in 2025."' in money


def test_a_page_that_lost_the_stream_gets_its_sheet_with_the_runs_token():
    """Regression: reloading or leaving the page while a sheet was built lost it, though
    its use was spent; building again spent another."""
    from tests.web.test_app import research

    usage = Usage(MemoryStore(), lambda: None)
    _, client = make_client(usage=usage)
    received = events(research(client))
    token = dict(received)["run"]["token"]

    again = client.get(f"/api/prep/run/{token}")

    assert again.status_code == 200
    assert again.json()["pack"]["markdown"] == dict(received)["pack"]["markdown"]
    assert uses(usage, "research") == 1
    gone = client.get("/api/prep/run/not-a-token")
    assert gone.status_code == 410 and gone.json() == {"error": RUN_GONE}


def test_a_runs_steps_and_outcome_are_held_ten_minutes_after_it_ends():
    from firmfinds.web.runs import RunResults

    now = [0.0]
    results = RunResults(clock=lambda: now[0])
    token = results.start()
    now[0] = 5.0
    results.note(token, "step", {"phase": "start", "stage": "Searching the web"})
    now[0] = 20.0
    step = {"kind": "step", "data": {"phase": "start", "stage": "Searching the web"}}
    assert results.progress(token) == ([step | {"ago": 15.0}], None)  # running
    now[0] = 140.0
    results.finish(token, {"error": {"message": "x"}})
    now[0] = 140.0 + 599
    outcome = {"error": {"message": "x"}, "seconds": 140.0}  # how long the run took
    assert results.progress(token) == ([step | {"ago": 734.0}], outcome)
    now[0] = 140.0 + 600
    assert results.progress(token) is None
