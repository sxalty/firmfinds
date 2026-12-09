"""Finding a company's website from its name (discovery/lookup.py)."""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from firmfinds.core.run_log import RunLog
from firmfinds.discovery.lookup import find_company_websites, lookup_budget
from firmfinds.messages import TOO_MANY_REQUESTS
from firmfinds.research.graph import InvalidInput, clean_company_name
from firmfinds.web.runs import friendly_error
from firmfinds.web.server import ServerDep

router = APIRouter()


@router.get("/api/website")
def website(request: Request, server: ServerDep, company: str = "") -> Response:
    """Find the website for a company name. Quick, so it doesn't take a run slot."""
    usage = server.usage
    try:
        name = clean_company_name(company)
        visitor = server.person(request)
        if server.known_websites:
            # Free, so it uses up no lookup, but each one is a database
            # read, so it has its own limit per visitor.
            if not server.known_rate.allow(visitor.key):
                return JSONResponse({"error": TOO_MANY_REQUESTS}, status_code=429)
            if match := server.known_websites.find(name):
                return JSONResponse({"matches": [match.model_dump()], "did_you_mean": []})
        refusal = usage.try_start(visitor, "lookup")
        if refusal:
            return JSONResponse({"error": refusal}, status_code=429)
        services = server.make_services(name, lookup_budget(), RunLog())

        def may_search() -> bool:
            """The paid fallback search has its own, smaller limits, and waits while the
            AI isn't answering: no sheet could be built from what it finds."""
            if server.ai_health.down():
                return False
            return usage.try_start(visitor, "lookup_search") is None

        lookup = find_company_websites(name, services, may_search)
    except InvalidInput as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    except Exception as error:
        return JSONResponse({"error": friendly_error(error)}, status_code=503)
    # Whether the paid search ran, so the sheet's summary can say so (the dashboard).
    searched = services.budget.credits_used > 0
    return JSONResponse(lookup.model_dump() | {"searched": searched})
