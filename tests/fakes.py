"""Fake Tavily and AI services so tests run offline, for free, and repeatably."""

import json
import re
import threading
import time
import zlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel

from firmfinds.accounts.usage import Usage
from firmfinds.core.budget import Budget, BudgetExceeded
from firmfinds.core.models import (
    AnalystFindings,
    Brief,
    Bullet,
    ClaimCheck,
    ClaimChecks,
    Fact,
    HomepageOption,
    HomepageOptions,
    SearchQuery,
    SearchResult,
    SiteResult,
    Source,
)
from firmfinds.core.run_log import RunLog, StepRecord
from firmfinds.prep.company_pages import PageItem, PagePicks
from firmfinds.prep.pack import LeaderPick, PrepItem, PrepTalk
from firmfinds.prep.posting import PostingFields
from firmfinds.prep.practice import AnswerReview, PartCheck, WhyReview
from firmfinds.services import Services

CLOCK_START = datetime(2026, 10, 22, 15, 0, tzinfo=UTC)


class Clock:
    """A clock that moves only when the test moves it."""

    def __init__(self, now: datetime = CLOCK_START):
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def wait(self, minutes: float) -> None:
        self.now += timedelta(minutes=minutes)


def brief_with(**sections) -> Brief:
    """A brief with only the given sections filled."""
    empty = {name: [] for name in ("tldr", "financials", "developments", "deals", "people")}
    return Brief(**(empty | sections))


def page(source_id: int, content: str, url: str = "") -> Source:
    """A page the research read, with the given text."""
    return Source(
        id=source_id,
        url=url or f"https://acme.example/{source_id}",
        title="Page",
        groups=["overview"],
        content=content,
    )


def page_text(url: str) -> str:
    return (
        f"Full text of {url}. Revenue was $2,684 million in 2025. "
        "Acme launched Acme AI on 2026-06-10."
    )


# The company's own pages a prep sheet reads for its values and interview steps
# (prep/company_pages.py): a search limited to the company's site finds these two.
VALUES_PATH, HIRING_PATH = "/about/values", "/careers/how-we-hire"
OWN_PAGES = {
    VALUES_PATH: "Our values. Ownership: we act like owners of the whole product. "
    "Candor: we say what we think, kindly and early.",
    HIRING_PATH: "How we hire. It starts with a 30-minute call with a recruiter. "
    "Then a take-home exercise, and a final round with the team.",
}


def own_page_text(url: str) -> str | None:
    return next((text for path, text in OWN_PAGES.items() if url.endswith(path)), None)


class FakeSearch:
    def __init__(self, failing_groups: tuple[str, ...] = ()):
        self.failing_groups = failing_groups
        self.queries: list[str] = []

    def search(self, query: SearchQuery, step: StepRecord) -> list[SearchResult]:
        self.queries.append(query.query)
        if query.group in self.failing_groups:
            raise ConnectionError("network down")
        step.credits += 1
        if query.include_domains:  # the company's own pages
            path = HIRING_PATH if "interview" in query.query else VALUES_PATH
            url = f"https://{query.include_domains[0]}{path}"
            return [
                SearchResult(
                    group=query.group, query=query.query, url=url, title=path, snippet="", score=1
                )
            ]
        return [
            SearchResult(
                group=query.group,
                query=query.query,
                # A checksum, not hash(), which changes every run: two queries' pages got
                # the same address in about 1 run in 200, and a test failed.
                url=f"https://news.example/{zlib.crc32(query.query.encode()) % 1000}/{n}",
                title=f"{query.group} story {n}",
                snippet="snippet",
                score=0.9 - n / 10,
                published_date="2026-09-01",
            )
            for n in range(3)
        ] + [
            # Every query also finds this page, to test that duplicates merge.
            SearchResult(
                group=query.group,
                query=query.query,
                url="https://acme.example/press",
                title="Acme press",
                snippet="press",
                score=0.5,
            ),
        ]

    def extract(self, urls: list[str], step: StepRecord) -> dict[str, str]:
        step.credits += 1
        return {url: own_page_text(url) or page_text(url) for url in urls}


ANALYST_FACTS = {
    "tldr": Fact(section="tldr", claim="Acme sells monitoring software.", source_ids=[1]),
    "financials": Fact(
        section="financials",
        claim="Revenue was $2,684 million in fiscal 2025.",
        source_ids=[1],
        date="2025",
        kind="reported",
    ),
    "developments": Fact(
        section="developments", claim="Acme launched Acme AI.", source_ids=[1], date="2026-06-10"
    ),
    "people": Fact(section="people", claim="Jane Doe is CEO.", source_ids=[1]),
}

SECTION_FOR_GROUP = {
    "overview": "tldr",
    "financials": "financials",
    "news_deals": "developments",
    "people": "people",
}


def analyst_fact(group: str) -> Fact:
    """A fresh copy of the group's fact, like a real AI answer. Regression: handing out
    the shared object let one test's run change the facts every later test received
    (the analyst trims each fact's sources in place), so results depended on test order."""
    return ANALYST_FACTS[SECTION_FOR_GROUP[group]].model_copy(deep=True)


def fake_brief(cto_source_ids: list[int]) -> Brief:
    return Brief(
        tldr=[
            Bullet(text="Acme sells monitoring software.", source_ids=[1]),
            Bullet(text="Acme is beloved by everyone.", source_ids=[]),
        ],
        financials=[
            Bullet(text="Revenue: $2,684 million (fiscal 2025).", source_ids=[1], tag="reported"),
            Bullet(text="Valuation: $40 billion.", source_ids=[1], tag="estimate"),
            Bullet(text="Funding: not found in the sources checked.", tag="unavailable"),
        ],
        developments=[Bullet(text="Launched Acme AI (2026-06-10).", source_ids=[1, 99])],
        deals=[],
        people=[
            Bullet(text="Jane Doe, CEO", source_ids=[1]),
            Bullet(text="Sam Roe, CTO", source_ids=cto_source_ids),
        ],
    )


INVENTED_TALKING_POINT = "Acme won the Nobel Prize in 2031, which is why I want to join."


def fake_prep_talk(request: str) -> PrepTalk:
    """Talking points and questions resting on the pack's first fact, as a careful AI would
    write them, plus one that invents a prize and a year: the pack must leave that one out."""
    first_fact = re.search(r"^1\. (.*)$", request, re.MULTILINE)
    fact = first_fact.group(1) if first_fact else "nothing"
    return PrepTalk(
        talking_points=[
            PrepItem(text=f"What draws me in: {fact}", facts=[1]),
            PrepItem(text=INVENTED_TALKING_POINT, facts=[1]),
        ],
        likely_questions=[PrepItem(text="Tell me about a time you explained data to someone.")],
        recruiter_questions=[PrepItem(text="What does the interview process look like?")],
        manager_questions=[PrepItem(text=f"How does this team build on this: {fact}", facts=[1])],
    )


def posting_text(company: str = "Acme", role: str = "Data Analyst Intern") -> str:
    """A whole posting as someone would paste it from LinkedIn or Handshake; the fake AI
    reads its company and role (labeled_fields)."""
    return (
        f"Role: {role}\nCompany: {company}\nLocation: Urbana, IL\n"
        "About the job: you'll build dashboards and reports with SQL and Python, working with "
        "the analytics team on questions from the product and sales teams.\n"
        "What we look for: curiosity, clear writing, and coursework in statistics.\n"
    )


def labeled_fields(posting: str) -> PostingFields:
    """A posting's "Company: …" and "Role: …" lines, as the AI would point at them."""

    def labeled(label: str) -> str:
        found = re.search(rf"^{label}: (.+)$", posting, re.MULTILINE)
        return found.group(1).strip() if found else ""

    return PostingFields(company=labeled("Company"), role=labeled("Role"))


def group_in(system: str) -> str:
    return next(g for g in SECTION_FOR_GROUP if f"section '{SECTION_FOR_GROUP[g]}'" in system)


def run_tool(tools: list, name: str, step: StepRecord, **args) -> str:
    """Call one of the agent's real tools the way the ReAct loop does (ai/react.py), which
    answers a tool out of credits with a note instead of failing."""
    tool = next(t for t in tools if t.name == name)
    try:
        observation = tool.run(tool.args_schema(**args), step)
    except BudgetExceeded as error:
        observation = f"Not done: {error}. Work with what you have."
    return observation


def fake_leader_pick(user: str) -> LeaderPick:
    """The fake brief's CTO leads the fake posting's data job, as a real model picks it."""
    role = re.search(r"^Title: (.*)$", user, re.MULTILINE)
    for number, text in re.findall(r"^(\d+)\. (.*)$", user, re.MULTILINE):
        if text.endswith(", CTO") and role:
            return LeaderPick(leader=int(number), title_words="CTO", job_words=role[1].split()[0])
    return LeaderPick()


class FakeLLM:
    """Stands in for the AI (Lumen). Its agents use their real tools, so tests cover the plumbing:
    the People analyst searches for the CTO."""

    def __init__(
        self,
        failing_groups: tuple[str, ...] = (),
        agent_failing_groups: tuple[str, ...] = (),
        website_options: dict[str, list[tuple[str, str]]] | None = None,
        verdicts: dict[str, str] | None = None,
        posting_fields: PostingFields | None = None,
        prep_talk: PrepTalk | Exception | None = None,
    ):
        # What the AI points at in a job posting (and its "Company:" and "Role:" lines
        # when these don't say), and its talking points and questions for a prep pack (default:
        # fake_prep_talk, written from the pack's first fact).
        self.posting_fields = posting_fields
        self.prep_talk = prep_talk
        self.failing_groups = failing_groups
        self.agent_failing_groups = agent_failing_groups
        self.website_options = website_options or {}  # typed name -> [(company, url)]
        # claim text (or part of it) -> fact-check verdict; default "supported"
        self.verdicts = verdicts or {}

    def backup_note(self, steps=None) -> str | None:
        return None

    def run_agent[T: BaseModel](
        self,
        system: str,
        user: str,
        tools: list,
        finish: type[T],
        step: StepRecord,
        max_tool_calls: int,
    ) -> T:
        step.tokens += 100
        if finish is AnalystFindings:
            group = group_in(system)
            if group in self.failing_groups or group in self.agent_failing_groups:
                raise TimeoutError("The AI timed out")
            facts = [analyst_fact(group)]
            if group == "people":
                observation = run_tool(
                    tools,
                    "SearchWeb",
                    step,
                    query="Acme CTO",
                    reason="Only the CEO is in my sources.",
                )
                new_id = int(re.match(r"\[(\d+)\]", observation).group(1))
                facts.append(Fact(section="people", claim="Sam Roe is CTO.", source_ids=[new_id]))
            return AnalystFindings(facts=facts)
        raise AssertionError(f"unexpected finish schema {finish}")

    def prep_answer(self, schema: type, user: str):
        """What a prep pack asks for: a posting's fields, or its talking points."""
        if schema is PostingFields:
            canned = self.posting_fields or PostingFields()
            labeled = labeled_fields(user)
            return canned.model_copy(
                update={
                    "company": canned.company or labeled.company,
                    "role": canned.role or labeled.role,
                }
            )
        if isinstance(self.prep_talk, Exception):
            raise self.prep_talk
        return self.prep_talk or fake_prep_talk(user)

    def structured[T: BaseModel](
        self, schema: type[T], system: str, user: str, step: StepRecord
    ) -> T:
        step.tokens += 100
        if schema is AnalystFindings:
            group = group_in(system)
            if group in self.failing_groups:
                raise TimeoutError("The AI timed out")
            return AnalystFindings(facts=[analyst_fact(group)])
        if schema is Brief:
            facts = json.loads(user.split("\n\n", 1)[1])["facts"]
            cto = [f["source_ids"] for f in facts if f["claim"] == "Sam Roe is CTO."]
            return fake_brief(cto[0] if cto else [])
        if schema is HomepageOptions:
            return HomepageOptions(
                options=[
                    HomepageOption(company=company, website=url)
                    for company, url in self.website_options.get(user, [])
                ]
            )
        if schema in (PostingFields, PrepTalk):
            return self.prep_answer(schema, user)
        if schema is LeaderPick:
            return fake_leader_pick(user)
        if schema is PagePicks:
            return fake_page_picks(user)
        if schema is AnswerReview:
            return fake_answer_review(user)
        if schema is WhyReview:
            return fake_why_review(user)
        if schema is ClaimChecks:
            # The brief's fact check lists "Claim 3: …"; a prep pack's, "Item 3 (rests on …): …".
            claims = re.findall(
                r"^(?:Claim|Item) (\d+)(?: \(rests on [^)]*\))?: (.*)$", user, re.MULTILINE
            )
            return ClaimChecks(
                checks=[
                    ClaimCheck(
                        claim_id=int(claim_id),
                        verdict=next(
                            (v for part, v in self.verdicts.items() if part in text), "supported"
                        ),
                        reason="fake reason",
                    )
                    for claim_id, text in claims
                ]
            )
        raise AssertionError(f"unexpected schema {schema}")


def fake_page_picks(request: str) -> PagePicks:
    """The values and interview steps on the fake company pages, quoted from them, plus one
    value whose quote isn't on its page: the sheet must leave that one out."""
    pages = re.findall(r'<page number="(\d+)" address="([^"]+)">', request)
    numbers = {address: int(number) for number, address in pages}
    values = next((n for address, n in numbers.items() if address.endswith(VALUES_PATH)), 0)
    hiring = next((n for address, n in numbers.items() if address.endswith(HIRING_PATH)), 0)
    return PagePicks(
        values=[
            PageItem(
                text="Ownership: act like an owner of the whole product",
                page=values,
                quote="we act like owners of the whole product",
            ),
            PageItem(text="Speed: ship every day", page=values, quote="we ship every single day"),
        ]
        if values
        else [],
        interview_steps=[
            PageItem(
                text="A 30-minute call with a recruiter",
                page=hiring,
                quote="It starts with a 30-minute call with a recruiter",
            )
        ]
        if hiring
        else [],
    )


def fake_answer_review(request: str) -> AnswerReview:
    """A coach that credits what the answer has: a situation ("at", "in", "when"), the
    person's own action ("I "), a result (a number, or "so"), and a word of the posting.
    It quotes the answer's own words, except that it claims a result in any answer that
    says "trust me", quoting words that aren't there: the code must not credit it."""
    answer = re.search(r"<answer>\n(.*?)\n</answer>", request, re.DOTALL)[1]
    posting = re.search(r"<posting>\n(.*?)\n</posting>", request, re.DOTALL)[1]
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", answer) if s.strip()]

    def part(test, note: str) -> PartCheck:
        found = next((s for s in sentences if test(s)), "")
        return PartCheck(shown=bool(found), note=note, quote=found.rstrip("."))

    posting_words = {w.lower() for w in re.findall(r"[A-Za-z]{3,}", posting)} - {"the", "and"}
    result = part(lambda s: bool(re.search(r"\d|\bso\b", s)), "A clear result.")
    if "trust me" in answer.lower():
        result = PartCheck(shown=True, note="Great result.", quote="sales rose 300%")
    return AnswerReview(
        situation=part(lambda s: bool(re.search(r"\b(at|in|when|during)\b", s)), "Clear."),
        action=part(lambda s: bool(re.search(r"\bI\b", s)), "You say what you did."),
        result=result,
        fit=part(
            lambda s: bool(posting_words & {w.lower() for w in re.findall(r"[A-Za-z]{3,}", s)}),
            "It matches the posting.",
        ),
        add="I would add what changed for the team afterwards.",
        follow_up="How did you know it worked?",
    )


def fake_why_review(request: str) -> WhyReview:
    """A coach that calls any sentence naming the company "specific", even "Acme is a great
    company": the code must credit only one that shares words with a sheet fact."""
    answer = re.search(r"<answer>\n(.*?)\n</answer>", request, re.DOTALL)[1]
    company = re.search(r"^Job: .* at (.+)$", request, re.MULTILINE)[1]
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", answer) if s.strip()]

    def part(test) -> PartCheck:
        found = next((s for s in sentences if test(s)), "")
        return PartCheck(shown=bool(found), note="Good.", quote=found.rstrip("."))

    return WhyReview(
        specific=part(lambda s: company.lower() in s.lower()),
        personal=part(lambda s: bool(re.search(r"\bI\b", s))),
        role=part(lambda s: bool(re.search(r"\b(data|analyst|dashboards?|SQL)\b", s, re.I))),
        contribution=part(lambda s: bool(re.search(r"\b(learn|bring|help)\b", s, re.I))),
        fact_to_use=1,
        add="I would name the product I use most.",
        follow_up="Which of our products have you used?",
    )


def site_result(url: str | None, status: str) -> SiteResult:
    """What a fake website visit finds: 'missing' without a URL, else the given status."""
    if not url:
        return SiteResult(status="missing")
    return SiteResult(status=status)


def fake_services(search=None, llm=None, sites=None) -> Services:
    """`sites` maps a company name to what visiting its website finds: a status such as
    "blocked" (default: confirmed)."""
    sites = sites or {}
    return Services(
        search=search or FakeSearch(),
        llm=llm or FakeLLM(),
        budget=Budget(),
        log=RunLog(),
        check_site=lambda url, name: site_result(url, sites.get(name, "confirmed")),
    )


def run_slot_freed(app, seconds: float = 2) -> bool:
    """Whether the run gave its slot back. The page gets the sheet before the run ends,
    and the run keeps its slot until then, so this waits a moment."""
    deadline = time.monotonic() + seconds
    while app.state.server.runs.running and time.monotonic() < deadline:
        time.sleep(0.01)
    return not app.state.server.runs.running


def without_limits(usage: Usage) -> Usage:
    """`usage` with limits nobody reaches, for a server only the person running it uses."""
    lots = 10_000_000
    usage.pools = {
        key: replace(
            pool,
            per_account=lots,
            per_guest=lots,
            all_guests=lots,
            everyone=lots,
            all_guests_per_day=lots,
            everyone_per_day=lots,
        )
        for key, pool in usage.pools.items()
    }
    return usage


class Waits(FakeLLM):
    """A fake AI whose answers of one kind (`schema`) wait until the test lets them go."""

    def __init__(self, schema: type) -> None:
        super().__init__()
        self.held = schema
        self.go = threading.Event()

    def structured(self, schema, system, user, step):
        if schema is self.held:
            self.go.wait(15)
        return super().structured(schema, system, user, step)
