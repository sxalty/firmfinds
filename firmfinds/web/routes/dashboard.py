"""The admin dashboard's figures, for the accounts in ADMIN_USER_IDS only."""

from datetime import UTC, datetime

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from firmfinds.research.run_stats import dashboard_data
from firmfinds.web.server import ServerDep

DASHBOARD_UNAVAILABLE = "Couldn't load the dashboard right now. Please try again in a minute."

router = APIRouter()


@router.get("/api/dashboard")
def dashboard(request: Request, server: ServerDep, days: int = 7) -> Response:
    """Cost and quality of recent runs (research/run_stats.py), for the accounts in
    ADMIN_USER_IDS only; anyone else gets a 404 "Not found.", though its body and HEAD
    answer differ from those of an address that doesn't exist. There is no
    /dashboard address (even a page saying "Not found." would tell visitors
    a dashboard exists): admins open it from a Dashboard button that /api/limits's
    "admin" field reveals to them only."""
    visitor = server.person(request)
    if not visitor.user_id or visitor.user_id not in server.admins:
        return JSONResponse({"error": "Not found."}, status_code=404)
    usage = server.usage
    try:
        data = dashboard_data(
            server.run_stats,
            datetime.now(UTC),
            usage.credits_left(),
            usage.credit_reserve,
            usage.limits(),
            days,
        )
    except Exception:
        return JSONResponse({"error": DASHBOARD_UNAVAILABLE}, status_code=503)
    return JSONResponse(data)
