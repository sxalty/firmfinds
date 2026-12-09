"""The visitor's uses left this hour, an account's settings, and deleting the account."""

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from firmfinds.accounts.settings import BadSettings, clean_settings
from firmfinds.messages import (
    ACCOUNT_UNAVAILABLE,
    TOO_MANY_REQUESTS,
    TYPE_TO_DELETE,
    USES_UNREACHABLE,
)
from firmfinds.web.server import ServerDep, or_unavailable

DELETE_CONFIRMATION = "delete my account"

router = APIRouter()


class AccountDeletion(BaseModel):
    confirm: str = ""


@router.get("/api/limits")
def uses_left(request: Request, server: ServerDep) -> Response:
    visitor = server.person(request)
    if not server.limits_rate.allow(visitor.key):
        return JSONResponse({"error": TOO_MANY_REQUESTS}, status_code=429)
    try:
        allowance = server.usage.allowance(visitor).as_json()
    except Exception:
        return JSONResponse({"error": USES_UNREACHABLE}, status_code=503)
    allowance["ai_paused"] = server.ai_health.down()
    if visitor.user_id and visitor.user_id in server.admins:
        allowance["admin"] = True  # shows the Dashboard button; absent for everyone else
    return JSONResponse(allowance)


@router.get("/api/account/settings")
def account_settings(request: Request, server: ServerDep) -> Response:
    user_id = server.account(request)
    return or_unavailable(lambda: JSONResponse(server.preferences.get(user_id)))


@router.put("/api/account/settings")
def save_account_settings(request: Request, sent: dict[str, Any], server: ServerDep) -> Response:
    user_id = server.account(request)
    try:
        cleaned = clean_settings(sent)
    except BadSettings as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    try:
        server.preferences.save(user_id, cleaned)
    except Exception:
        return JSONResponse({"error": ACCOUNT_UNAVAILABLE}, status_code=503)
    return JSONResponse(cleaned)


@router.post("/api/account/delete")
def delete_account(request: Request, sent: AccountDeletion, server: ServerDep) -> Response:
    """Deletes the signed-in account and everything kept about it, once the reader has
    typed the confirmation; the page then signs out."""
    user_id = server.account(request)
    if sent.confirm.strip().lower() != DELETE_CONFIRMATION:
        return JSONResponse(
            {"error": TYPE_TO_DELETE.format(phrase=DELETE_CONFIRMATION)}, status_code=400
        )
    try:
        server.briefs.delete_all(user_id)
        server.packs.delete_all(user_id)
        server.preferences.delete_account(user_id)
    except Exception:
        return JSONResponse({"error": ACCOUNT_UNAVAILABLE}, status_code=503)
    return JSONResponse({"deleted": True})
