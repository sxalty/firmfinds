"""Check contact details on real company websites from many countries.

    uv run python -m evals.contacts [main|emerging]

Reads each company's homepage, /contact, and /contact-us pages (Tavily Extract: about
1 credit per 5 pages, cached for 24 hours; no AI calls), then runs the app's own code on
them: page cleaning, the website check, and the code that finds team emails and phone
lines. It tests that code on many countries' formats without paying for full briefs.
"""

import sys

from firmfinds.core.budget import Budget
from firmfinds.core.models import Source
from firmfinds.core.pages import MAX_SOURCE_CHARS, readable_text
from firmfinds.core.run_log import RunLog, StepRecord
from firmfinds.core.services import real_services
from firmfinds.core.urls import domain_of
from firmfinds.discovery.websites import verify_website
from firmfinds.research.checks import published_phones, published_team_emails

# One company per tech country (include Vietnam and Indonesia, and Africa and Asia
# for diversity, so only four EU countries remain).
COMPANIES = [
    ("United States", "Asana", "asana.com"),
    ("Canada", "Lightspeed", "lightspeedhq.com"),
    ("Brazil", "TOTVS", "totvs.com"),
    ("United Kingdom", "Darktrace", "darktrace.com"),
    ("Germany", "Personio", "personio.de"),
    ("Sweden", "Sinch", "sinch.com"),
    ("Ireland", "Intercom", "intercom.com"),
    ("Israel", "monday.com", "monday.com"),
    ("Nigeria", "Flutterwave", "flutterwave.com"),
    ("Kenya", "Safaricom", "safaricom.co.ke"),
    ("South Africa", "Yoco", "yoco.com"),
    ("Egypt", "Fawry", "fawry.com"),
    ("Ghana", "Hubtel", "hubtel.com"),
    ("India", "Freshworks", "freshworks.com"),
    ("Pakistan", "Systems Limited", "systemsltd.com"),
    ("Bangladesh", "bKash", "bkash.com"),
    ("China", "Huawei", "huawei.com"),
    ("Japan", "freee", "freee.co.jp"),
    ("South Korea", "Naver", "navercorp.com"),
    ("Taiwan", "Appier", "appier.com"),
    ("Philippines", "Globe Telecom", "globe.com.ph"),
    ("Thailand", "True Corporation", "true.th"),
    ("Malaysia", "Carsome", "carsome.my"),
    ("Singapore", "Grab", "grab.com"),
    ("Vietnam", "VNG", "vng.com.vn"),
    ("Indonesia", "Telkom Indonesia", "telkom.co.id"),
    ("Australia", "Atlassian", "atlassian.com"),
]
# Fast-growing tech countries not covered above, from StartupBlink's 2026 index (fastest
# risers: Uzbekistan, Saudi Arabia, Cyprus; Central Asia the fastest region; Istanbul the
# fastest top-10 city; Spain the fastest of Europe's top 10), plus Latin America, Eastern
# Europe, and Africa for diversity. Run with: uv run python -m evals.contacts emerging
EMERGING = [
    ("Uzbekistan", "Uzum", "uzum.uz"),
    ("Kazakhstan", "Kaspi.kz", "kaspi.kz"),
    ("Saudi Arabia", "Foodics", "foodics.com"),
    ("Cyprus", "Exness", "exness.com"),
    ("Turkey", "Insider", "useinsider.com"),
    ("Spain", "Typeform", "typeform.com"),
    ("United Arab Emirates", "Careem", "careem.com"),
    ("Mexico", "Clip", "clip.mx"),
    ("Colombia", "Rappi", "rappi.com.co"),
    ("Argentina", "Mercado Libre", "mercadolibre.com.ar"),
    ("Chile", "Buk", "buk.cl"),
    ("Morocco", "Maroc Telecom", "iam.ma"),
    ("Rwanda", "MTN Rwanda", "mtn.co.rw"),
    ("Poland", "Booksy", "booksy.com"),
    ("Romania", "UiPath", "uipath.com"),
    ("Estonia", "Bolt", "bolt.eu"),
    ("Ukraine", "MacPaw", "macpaw.com"),
    ("Portugal", "Feedzai", "feedzai.com"),
    ("Greece", "Skroutz", "skroutz.gr"),
    ("Sri Lanka", "WSO2", "wso2.com"),
]
SETS = {"main": COMPANIES, "emerging": EMERGING}
PATHS = ("", "contact", "contact-us")
MAX_CREDITS = 25


def main() -> int:
    budget = Budget(max_credits=MAX_CREDITS, pool_credits={})
    services = real_services("contacts eval", budget, RunLog("eval", echo=lambda _: None))
    companies = SETS[sys.argv[1] if len(sys.argv) > 1 else "main"]
    urls = [f"https://{domain}/{path}".rstrip("/") for _, _, domain in companies for path in PATHS]
    step = StepRecord(name="eval", started_at="", input="")
    pages: dict[str, str] = {}
    for start in range(0, len(urls), 20):  # Tavily reads at most 20 pages per request
        pages |= services.search.extract(urls[start : start + 20], step)

    for country, name, domain in companies:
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
