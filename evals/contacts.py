"""Check contact details on real company websites from many countries.

    uv run python -m evals.contacts

Reads each company's homepage, /contact, and /contact-us pages (Tavily Extract: about
1 credit per 5 pages, cached for 24 hours; no Gemini), then runs the app's own code on
them: page cleaning, the website check, and the code that finds team emails and phone
lines. It tests that code on many countries' formats without paying for full briefs.
"""

from company_brief.checks import published_phones, published_team_emails
from company_brief.models import Source
from company_brief.pages import MAX_SOURCE_CHARS, readable_text
from company_brief.services import Budget, RunLog, StepRecord, real_services
from company_brief.urls import domain_of
from company_brief.websites import verify_website

# One company per tech country (include Vietnam and Indonesia).
COMPANIES = [
    ("United States", "Asana", "asana.com"),
    ("Canada", "Lightspeed", "lightspeedhq.com"),
    ("Brazil", "TOTVS", "totvs.com"),
    ("United Kingdom", "Darktrace", "darktrace.com"),
    ("Germany", "Personio", "personio.de"),
    ("France", "OVHcloud", "ovhcloud.com"),
    ("Netherlands", "Mollie", "mollie.com"),
    ("Sweden", "Sinch", "sinch.com"),
    ("Finland", "RELEX", "relexsolutions.com"),
    ("Ireland", "Intercom", "intercom.com"),
    ("Estonia", "Pipedrive", "pipedrive.com"),
    ("Switzerland", "Nexthink", "nexthink.com"),
    ("Spain", "Factorial", "factorialhr.com"),
    ("Israel", "monday.com", "monday.com"),
    ("India", "Freshworks", "freshworks.com"),
    ("Singapore", "Grab", "grab.com"),
    ("Japan", "freee", "freee.co.jp"),
    ("South Korea", "Naver", "navercorp.com"),
    ("Taiwan", "Appier", "appier.com"),
    ("Australia", "Atlassian", "atlassian.com"),
    ("Vietnam", "VNG", "vng.com.vn"),
    ("Indonesia", "Telkom Indonesia", "telkom.co.id"),
]
PATHS = ("", "contact", "contact-us")
MAX_CREDITS = 20


def main() -> int:
    budget = Budget(max_credits=MAX_CREDITS, pool_credits={})
    services = real_services("contacts eval", budget, RunLog("eval", echo=lambda _: None))
    urls = [f"https://{domain}/{path}".rstrip("/") for _, _, domain in COMPANIES for path in PATHS]
    step = StepRecord(name="eval", started_at="", input="")
    pages: dict[str, str] = {}
    for start in range(0, len(urls), 20):  # Tavily reads at most 20 pages per request
        pages |= services.search.extract(urls[start : start + 20], step)

    for country, name, domain in COMPANIES:
        sources = [
            Source(id=n, url=url, title=url, groups=["people"], content=text)
            for n, url in enumerate(
                (f"https://{domain}/{path}".rstrip("/") for path in PATHS), start=1
            )
            if (text := readable_text(pages.get(url, ""), MAX_SOURCE_CHARS))
        ]
        site = verify_website(domain, name).status
        emails = published_team_emails(sources, domain_of(f"https://{domain}"), [])
        phones = published_phones(sources, domain_of(f"https://{domain}"), [])
        found = [f"{c.channel}: {c.label}: {c.value}" for c in emails + phones] or ["nothing found"]
        print(f"\n{country} · {name} ({domain}) · pages read {len(sources)}/3 · site {site}")
        for line in found:
            print(f"    {line}")
    print(f"\nTavily credits used: {step.credits:g}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
