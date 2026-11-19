"""Data shapes shared by the research workflow: inputs, sources, facts, and the brief."""

import operator
from datetime import date
from typing import Annotated, Literal, Required, TypedDict

from pydantic import BaseModel, Field, model_validator

# The analysts split the research into these groups. Each search query and
# each source is tagged with the group(s) it serves.
ResearchGroup = Literal["overview", "financials", "news_deals", "people"]
RESEARCH_GROUPS: tuple[ResearchGroup, ...] = ("overview", "financials", "news_deals", "people")

# What each analyst looks for, to pick the parts of long pages it reads (core/chunks.py).
# What each analyst looks for in long pages, as separate questions so each gets its best
# chunk (core/chunks.py): one question with every topic let one kind of chunk (cash flow
# tables) win every place. Measured on a test set since removed (2026-10-27).
GROUP_QUESTIONS: dict[ResearchGroup, list[str]] = {
    "overview": [
        "what the company does products services",
        "customers industry",
        "founded headquarters employees",
        "business model",
    ],
    "financials": [
        "revenue",
        "net income operating income profit",
        "free cash flow",
    ],
    "news_deals": [
        "acquired acquisition",
        "partnership agreement",
        "launch announced",
        "investment",
    ],
    "people": [
        "chief officer founder",
        "vice president head",
        "head of engineering product design data",
    ],
}


def reading_questions(group: ResearchGroup, this_year: int | None = None) -> list[str]:
    """What to look for on a long page. "revenue" alone favors whichever chunks say it most,
    so Notion's newest figure stayed unread deep in a page that mentions revenue 23 times."""
    questions = GROUP_QUESTIONS[group]
    if group != "financials":
        return questions
    year = this_year or date.today().year
    return [questions[0], f"revenue ARR {year}", *questions[1:]]


class SearchQuery(BaseModel):
    group: ResearchGroup
    query: str
    topic: Literal["general", "news", "finance"] = "general"
    time_range: Literal["day", "week", "month", "year"] | None = None
    # Only these sites (and their subdomains): a prep sheet reads the company's own pages.
    include_domains: tuple[str, ...] = ()


class SearchResult(BaseModel):
    group: ResearchGroup
    query: str
    url: str
    title: str
    snippet: str
    score: float
    published_date: str | None = None


class Source(BaseModel):
    """A web page the analysts may cite, numbered [id] in the brief."""

    id: int
    url: str
    title: str
    groups: list[ResearchGroup]
    published_date: str | None = None
    official: bool = False
    content: str = ""
    # From the last brief's research record (update mode): only its cited passages.
    reused: bool = False


# ----- What the Analyst returns (structured LLM output) -----


class Fact(BaseModel):
    section: Literal["tldr", "financials", "developments", "deals", "people"]
    claim: str = Field(description="One self-contained factual statement.")
    source_ids: list[int] = Field(description="Ids of the sources that state this claim.")
    date: str | None = Field(
        default=None, description="Date the event happened or the figure applies to, if known."
    )
    kind: Literal["reported", "estimate", "fact"] = Field(
        default="fact",
        description="'reported' for officially reported figures, 'estimate' for third-party "
        "estimates, 'fact' for everything else.",
    )


class AnalystFindings(BaseModel):
    facts: list[Fact]
    conflicts: list[str] = Field(
        default_factory=list, description="Places where sources disagree, naming the source ids."
    )
    unavailable: list[str] = Field(
        default_factory=list,
        description="Information that was looked for but is not in the sources.",
    )


# ----- What the Writer returns (structured LLM output) -----

BulletTag = Literal[
    "", "reported", "estimate", "unavailable", "conflicting", "outdated", "analysis", "unconfirmed"
]


class Bullet(BaseModel):
    text: str
    source_ids: list[int] = Field(default_factory=list)
    tag: BulletTag = Field(
        default="",
        description="'' (no label) for an ordinary sourced statement; a label only when its "
        "rule applies.",
    )

    @model_validator(mode="after")
    def cited_is_not_unavailable(self) -> "Bullet":
        """A bullet with sources was found in them. On Lumen, qwen3.6-35b-a3b tagged every
        cited TL;DR bullet 'unavailable', so the brief said "Not found in sources" beside
        citations."""
        if self.tag == "unavailable" and self.source_ids:
            self.tag = ""
        return self


class Brief(BaseModel):
    tldr: list[Bullet]
    financials: list[Bullet]
    developments: list[Bullet]
    deals: list[Bullet]
    people: list[Bullet]
    caveats: list[str] = Field(
        default_factory=list, description="Conflicting sources and other uncertainty to flag."
    )
    financial_summary: str = Field(
        default="",
        description="One sentence of analysis: what the financial figures mean for someone "
        "applying to work at this company, using only figures in financials.",
    )


# ----- What the Fact-checker returns -----

Verdict = Literal["supported", "partly", "not_supported", "contradicted"]


class ClaimCheck(BaseModel):
    """The reason comes before the verdict, so the model decides after explaining: with
    the verdict first it wrote "the passages do not state her current title" and still
    answered "supported" (fact-check test set, 2026-10-16)."""

    claim_id: int
    reason: str = Field(
        description="First, under 25 words: what the passages say about this claim. If "
        "contradicted, what the source says instead."
    )
    verdict: Verdict


class ClaimChecks(BaseModel):
    checks: list[ClaimCheck]


# Sections whose bullets must cite at least one source.
CITED_SECTIONS = ("tldr", "financials", "developments", "deals", "people")


# ----- Shared graph state -----


class ResearchState(TypedDict, total=False):
    # Given when a run starts; every other field is filled in by the workflow's steps.
    company: Required[str]
    website: Required[str]
    # The last brief's research record, when this run updates it (research/update.py).
    previous: dict
    # Links any user's brief on this company cited in the last month, by search group;
    # those groups aren't searched again (research/shared_links.py).
    shared_links: list[SearchResult]
    profile_pages: dict[str, str]
    # The company's Wikipedia article, for the overview only (research/wikipedia.py).
    reference_sources: list[Source]
    queries: list[SearchQuery]
    # Parallel steps append to these lists instead of overwriting each other.
    search_results: Annotated[list[SearchResult], operator.add]
    findings: Annotated[list[AnalystFindings], operator.add]
    # Sources the ReAct analysts found or read in full with their own tools.
    extra_sources: Annotated[list[Source], operator.add]
    errors: Annotated[list[str], operator.add]
    sources: list[Source]
    brief: Brief
    removed_claims: list[str]
    markdown: str
    # Internal source id -> the number the brief shows for it ([1], [2]… in reading order).
    display_numbers: dict[int, int]


# ----- Finding a company's website -----


class HomepageOption(BaseModel):
    company: str = Field(description="The company's full name, e.g. 'Mercury (banking)'.")
    website: str = Field(description="Its official homepage, e.g. https://mercury.com.")


class HomepageOptions(BaseModel):
    options: list[HomepageOption]


class WebsiteMatch(BaseModel):
    """A homepage found for a company name, ready to offer the user."""

    company: str
    website: str  # the domain to fill in, e.g. "datadoghq.com"


class WebsiteLookup(BaseModel):
    """Sites for the name as typed, or, if none, for the name the model thinks was meant
    ("Datadg" -> Datadog), offered as "Did you mean…?"."""

    matches: list[WebsiteMatch]
    did_you_mean: list[WebsiteMatch] = []
    unsure: bool = False  # the model couldn't be asked and no search ran: nothing is known


SiteCheck = Literal[
    "confirmed",
    "redirected",
    "blocked",
    "unreachable",
    "name_not_on_page",
    "name_not_in_address",
    "missing",
]


class SiteResult(BaseModel):
    status: SiteCheck
    redirected_to: str | None = None  # the other company's domain, when "redirected"
