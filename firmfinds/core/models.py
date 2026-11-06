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
# tables) win every place. Measured on evals/retrieval_cases.json (2026-10-27).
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
        "cash equivalents free cash flow",
        "guidance outlook expects",
        "funding valuation market cap",
        "balance sheet total assets",
    ],
    "news_deals": [
        "acquired acquisition",
        "partnership agreement",
        "launch announced",
        "investment",
    ],
    "people": [
        "chief officer founder",
        "email contact",
        "vice president head",
        "partners sales",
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


ContactChannel = Literal["partnerships", "sales", "general"]
CONTACT_CHANNELS: tuple[ContactChannel, ...] = ("partnerships", "sales", "general")


class PersonContact(BaseModel):
    """A leader's work email, copied exactly from a source."""

    name: str = Field(description="The person's full name, as in the people facts.")
    email: str = Field(description="This person's work email, only if a source prints it.")
    source_ids: list[int] = Field(description="Sources that print the email.")


class CompanyChannel(BaseModel):
    """An official way to reach a team: an email like partners@ or a phone number."""

    channel: ContactChannel
    label: str = Field(description="Short name, e.g. 'Partner team' or 'Sales line'.")
    value: str = Field(description="The email address or phone number, copied exactly.")
    source_ids: list[int]


class AnalystFindings(BaseModel):
    facts: list[Fact]
    contacts: list[PersonContact] = Field(
        default_factory=list, description="People analyst only: leaders' public contacts."
    )
    channels: list[CompanyChannel] = Field(
        default_factory=list, description="People analyst only: official company channels."
    )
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
    growth: list[Bullet]
    people: list[Bullet]
    questions: list[str]
    caveats: list[str] = Field(
        default_factory=list, description="Conflicting sources and other uncertainty to flag."
    )
    financial_summary: str = Field(
        default="",
        description="One sentence of analysis: what the financial figures mean for someone "
        "about to pitch or work with this company, using only figures in financials.",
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


# ----- What the Expert reviewer returns (log only, never shown to users) -----


class CriterionScore(BaseModel):
    score: int = Field(ge=1, le=5, description="1 = poor, 5 = excellent.")
    reason: str = Field(description="One or two sentences naming specific bullets or sources.")


class Recommendation(BaseModel):
    section: str = Field(description="Brief section the change applies to.")
    issue: str
    suggestion: str = Field(description="A specific, actionable change, e.g. a search to run.")
    priority: Literal["high", "medium", "low"]


class Gap(BaseModel):
    item: str = Field(description="The missing information, e.g. 'Head of engineering'.")
    kind: Literal["missed_in_sources", "not_searched", "likely_not_public"] = Field(
        description="'missed_in_sources': a source has it but the brief does not; "
        "'not_searched': we never looked for it; 'likely_not_public': companies rarely "
        "publish it, so turn it into a question to ask."
    )
    suggestion: str = Field(description="How to fill it, or the question to ask instead.")


REVIEW_CRITERIA = (
    "accuracy",
    "source_support",
    "completeness",
    "relevance",
    "clarity",
    "decision_usefulness",
)


class ExpertReview(BaseModel):
    accuracy: CriterionScore
    source_support: CriterionScore
    completeness: CriterionScore
    relevance: CriterionScore
    clarity: CriterionScore
    decision_usefulness: CriterionScore
    missing_information: list[Gap] = Field(
        default_factory=list, description="Important information a startup owner would want."
    )
    verdict: Literal["no_changes_needed", "improvements_recommended"]
    recommendations: list[Recommendation] = Field(default_factory=list)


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
    # Contact details that passed the source check in step 8.
    contacts: list[PersonContact]
    channels: list[CompanyChannel]
    markdown: str
    # Internal source id -> the number the brief shows for it ([1], [2]… in reading order).
    display_numbers: dict[int, int]
    review: ExpertReview | None


# ----- Discovery (find companies to research) -----


class DiscoveryCriteria(BaseModel):
    industry: str
    location: str
    size: str | None = None
    min_employees: int | None = None
    max_employees: int | None = None


# Where a company is based compared with the requested area, closest first.
Area = Literal["in_area", "same_country", "other_country", "unclear"]


class Candidate(BaseModel):
    """One company a source names, with only what the sources state about it, plus the
    AI's estimates (filled in later, always labeled when shown)."""

    name: str
    does: str | None = None
    website: str | None = None
    location: str | None = None
    employees: str | None = None
    source_ids: list[int]
    location_estimate: str | None = None
    employees_estimate: str | None = None
    area: Area | None = None
    distance_miles: float | None = None  # from the requested area, computed by code


class DiscoveryFindings(BaseModel):
    candidates: list[Candidate]


class CompanyKind(BaseModel):
    name: str
    kind: Literal["product", "services", "unclear"] = Field(
        description="'product': sells its own software; 'services': mainly consulting, "
        "implementation, staffing, managed IT, or agency work; 'unclear': can't tell."
    )
    why: str = Field(description="Under 15 words.")
    summary: str = Field(
        description="What it sells, in plain English a non-technical reader understands, "
        "under 12 words."
    )


class CompanyKinds(BaseModel):
    companies: list[CompanyKind]


class CompanyEstimate(BaseModel):
    name: str
    headquarters: str | None = Field(
        default=None, description="City and state or country, e.g. 'Champaign, Illinois'."
    )
    employees: str | None = Field(
        default=None, description="Approximate range, e.g. '11-50', '51-200', or '10,000+'."
    )
    country: str | None = Field(default=None, description="Country of the headquarters.")
    latitude: float | None = Field(default=None, description="Of the headquarters city.")
    longitude: float | None = Field(default=None, description="Of the headquarters city.")
    in_area: Literal["yes", "no", "unclear"] = Field(
        description="'yes' if the company itself is based in or near the requested area "
        "(an office or partnership there is not enough)."
    )


class CompanyEstimates(BaseModel):
    area_country: str | None = Field(
        default=None, description="The country the requested area is in."
    )
    area_latitude: float | None = Field(default=None, description="Of the requested area.")
    area_longitude: float | None = Field(default=None, description="Of the requested area.")
    companies: list[CompanyEstimate]


class Homepage(BaseModel):
    name: str
    website: str | None = Field(
        default=None, description="Official homepage, e.g. https://example.com, or empty."
    )


class Homepages(BaseModel):
    companies: list[Homepage]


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


KindCheck = Literal["product", "unclear", "unknown"]
SizeFit = Literal["in_range", "outside_range", "unknown"]


class Match(BaseModel):
    """A checked candidate, ready to show."""

    candidate: Candidate
    site: SiteResult
    size_fit: SizeFit
    kind: KindCheck
    summary: str | None = None  # the model's plain-English summary, labeled when shown


class DiscoveryState(TypedDict, total=False):
    criteria: Required[DiscoveryCriteria]  # given when a run starts
    queries: list[SearchQuery]
    search_results: Annotated[list[SearchResult], operator.add]
    errors: Annotated[list[str], operator.add]
    sources: list[Source]
    candidates: list[Candidate]
    shortlist: list[Candidate]
    kinds: dict[str, CompanyKind]
    matches: list[Match]
    markdown: str
