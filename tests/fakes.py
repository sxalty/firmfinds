"""Fake Tavily and AI services so tests run offline, for free, and repeatably."""

import json
import re
import time

from pydantic import BaseModel

from firmfinds.core.budget import Budget
from firmfinds.core.models import (
    AnalystFindings,
    Brief,
    Bullet,
    Candidate,
    ClaimCheck,
    ClaimChecks,
    CompanyChannel,
    CompanyEstimate,
    CompanyEstimates,
    CompanyKind,
    CompanyKinds,
    CriterionScore,
    DiscoveryFindings,
    ExpertReview,
    Fact,
    Gap,
    Homepage,
    HomepageOption,
    HomepageOptions,
    Homepages,
    PersonContact,
    Recommendation,
    SearchQuery,
    SearchResult,
    SiteResult,
)
from firmfinds.core.run_log import RunLog, StepRecord
from firmfinds.prep.pack import PrepItem, PrepTalk
from firmfinds.prep.posting import PostingFields
from firmfinds.services import Services

CONTACT_PAGE = (
    "Reach our CEO Jane Doe at jane.doe@acme.example for anything. "
    "Partnership requests go to partners@acme.example and our partner team. "
    "Call our sales team at +1 612.517.2100 on weekdays. Press: press@acme.example."
)


def page_text(url: str) -> str:
    return (
        f"Full text of {url}. Revenue was $2,684 million in 2025. "
        "Acme launched Acme AI on 2026-06-10."
    )


# Website pages are numbered in PROFILE_PATHS order: "", about, partners, contact, contact-us.
CONTACT_PAGE_ID = 4


class FakeSearch:
    def __init__(self, failing_groups: tuple[str, ...] = ()):
        self.failing_groups = failing_groups
        self.queries: list[str] = []

    def search(self, query: SearchQuery, step: StepRecord) -> list[SearchResult]:
        self.queries.append(query.query)
        if query.group in self.failing_groups:
            raise ConnectionError("network down")
        step.credits += 1
        return [
            SearchResult(
                group=query.group,
                query=query.query,
                url=f"https://news.example/{abs(hash(query.query)) % 1000}/{n}",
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
        return {url: CONTACT_PAGE if url.endswith("/contact") else page_text(url) for url in urls}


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
        growth=[Bullet(text="AI products could expand the market.", source_ids=[1])],
        people=[
            Bullet(text="Jane Doe, CEO", source_ids=[1]),
            Bullet(text="Sam Roe, CTO", source_ids=cto_source_ids),
        ],
        questions=["How is Acme AI changing your roadmap?"],
    )


def fake_review() -> ExpertReview:
    good = CriterionScore(score=4, reason="Figures match source [1].")
    return ExpertReview(
        accuracy=good,
        source_support=good,
        completeness=good,
        relevance=good,
        clarity=good,
        decision_usefulness=good,
        missing_information=[
            Gap(
                item="Customer count",
                kind="likely_not_public",
                suggestion="Ask how many customers use the product.",
            )
        ],
        verdict="improvements_recommended",
        recommendations=[
            Recommendation(
                section="Past business deals",
                issue="No deals listed.",
                suggestion="Search 'Acme acquisition 2026'.",
                priority="high",
            )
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
    """Call one of the agent's real tools, recording it the way the ReAct loop does."""
    tool = next(t for t in tools if t.name == name)
    observation = tool.run(tool.args_schema(**args), step)
    step.trace.append(
        {
            "turn": len(step.trace) + 1,
            "action": name,
            "reason": args["reason"],
            "observation": observation[:300],
        }
    )
    return observation


def fake_estimate(name: str, headquarters, employees, where: str) -> CompanyEstimate:
    """The model's answer that should lead the code to conclude `where` (the area is in
    the United States)."""
    country = {"same_country": "USA", "other_country": "Hungary"}.get(where)
    in_area = {"in_area": "yes", "unclear": "unclear"}.get(where, "no")
    return CompanyEstimate(
        name=name, headquarters=headquarters, employees=employees, country=country, in_area=in_area
    )


class FakeLLM:
    """Stands in for the AI (Lumen). Its agents use their real tools, so tests cover the plumbing:
    the People analyst searches for the CTO and the reviewer checks a figure."""

    def __init__(
        self,
        failing_groups: tuple[str, ...] = (),
        agent_failing_groups: tuple[str, ...] = (),
        discovery_candidates: list[Candidate] | None = None,
        kinds: dict[str, str] | None = None,
        homepages: dict[str, str] | None = None,
        website_options: dict[str, list[tuple[str, str]]] | None = None,
        estimates: dict[str, tuple[str | None, str | None, str]] | None = None,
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
        self.discovery_candidates = discovery_candidates or []
        self.kinds = kinds or {}  # name -> product/services/unclear (default product)
        self.homepages = homepages or {}  # name -> suggested homepage
        self.website_options = website_options or {}  # typed name -> [(company, url)]
        # name -> (headquarters, employees, where): where is "in_area", "same_country",
        # "other_country", or "unclear" (default), as the code should conclude it
        self.estimates = estimates or {}
        # claim text (or part of it) -> fact-check verdict; default "supported"
        self.verdicts = verdicts or {}
        self.reviewer_prompt: str | None = None

    def backup_note(self) -> str | None:
        return None

    def run_agent[T: BaseModel](
        self,
        system: str,
        user: str,
        tools: list,
        finish: type[T],
        step: StepRecord,
        max_tool_calls: int,
        min_tool_calls: int = 0,
    ) -> T:
        step.llm_calls += 1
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
                step.stop_reason = "finished"
                return AnalystFindings(
                    facts=facts,
                    contacts=[
                        PersonContact(
                            name="Jane Doe",
                            email="jane.doe@acme.example",
                            source_ids=[CONTACT_PAGE_ID],
                        ),
                        # Guessed from the name pattern: the check must remove it.
                        PersonContact(
                            name="Sam Roe",
                            email="sam.roe@acme.example",
                            source_ids=[CONTACT_PAGE_ID],
                        ),
                    ],
                    channels=[
                        CompanyChannel(
                            channel="partnerships",
                            label="Partner team",
                            value="partners@acme.example",
                            source_ids=[CONTACT_PAGE_ID],
                        ),
                        CompanyChannel(
                            channel="sales",
                            label="Sales line",
                            value="+1 612.517.2100",
                            source_ids=[CONTACT_PAGE_ID],
                        ),
                        # Reaches journalists, not buyers: left out.
                        CompanyChannel(
                            channel="sales",
                            label="Press",
                            value="press@acme.example",
                            source_ids=[CONTACT_PAGE_ID],
                        ),
                    ],
                )
            step.stop_reason = "finished"
            return AnalystFindings(facts=facts)
        if finish is ExpertReview:
            self.reviewer_prompt = user
            run_tool(tools, "FindInSources", step, text="Revenue", reason="Verify revenue.")
            step.stop_reason = "finished"
            return fake_review()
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
        step.llm_calls += 1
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
        if schema is ExpertReview:
            return fake_review()
        if schema is HomepageOptions:
            return HomepageOptions(
                options=[
                    HomepageOption(company=company, website=url)
                    for company, url in self.website_options.get(user, [])
                ]
            )
        if schema in (PostingFields, PrepTalk):
            return self.prep_answer(schema, user)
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
        if schema is DiscoveryFindings:
            return DiscoveryFindings(candidates=self.discovery_candidates)
        names = [line[2:].split(" | ")[0] for line in user.splitlines() if line.startswith("- ")]
        if schema is CompanyKinds:
            return CompanyKinds(
                companies=[
                    CompanyKind(
                        name=n,
                        kind=self.kinds.get(n, "product"),
                        why="fake",
                        summary=f"{n} software",
                    )
                    for n in names
                ]
            )
        if schema is CompanyEstimates:
            return CompanyEstimates(
                area_country="United States",
                companies=[
                    fake_estimate(n, *self.estimates.get(n, (None, None, "unclear"))) for n in names
                ],
            )
        if schema is Homepages:
            return Homepages(
                companies=[Homepage(name=n, website=self.homepages.get(n)) for n in names]
            )
        raise AssertionError(f"unexpected schema {schema}")


def site_result(url: str | None, answer: str | SiteResult) -> SiteResult:
    """What a fake website visit finds: 'missing' without a URL, else the given answer."""
    if not url:
        return SiteResult(status="missing")
    return answer if isinstance(answer, SiteResult) else SiteResult(status=answer)


def fake_services(tmp_path, search=None, llm=None, sites=None) -> tuple[Services, list[str]]:
    """`sites` maps a company name to what visiting its website finds: a status such as
    "blocked", or a full SiteResult (default: confirmed)."""
    printed: list[str] = []
    sites = sites or {}
    services = Services(
        search=search or FakeSearch(),
        llm=llm or FakeLLM(),
        budget=Budget(),
        log=RunLog("Acme", runs_dir=tmp_path / "runs", echo=printed.append),
        check_site=lambda url, name: site_result(url, sites.get(name, "confirmed")),
    )
    return services, printed


def run_slot_freed(app, seconds: float = 2) -> bool:
    """Whether the run gave its slot back. The page gets the brief before the hidden
    review ends, and the run keeps its slot until then, so this waits a moment.
    Regression (2026-10-29): checking at once failed about 1 run in 50."""
    deadline = time.monotonic() + seconds
    while app.state.runs.busy() and time.monotonic() < deadline:
        time.sleep(0.01)
    return not app.state.runs.busy()
