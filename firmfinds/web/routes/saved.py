"""Prep sheets saved to an account (accounts/prep_packs.py): the list, one sheet, Download
all, deleting, and saving a sheet whose run began before its reader signed in."""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from firmfinds.web.server import ServerDep, or_unavailable

PACK_NOT_FOUND = "That prep sheet isn't saved anymore. It may have been removed on another device."
CLAIM_GONE = "This prep sheet couldn't be saved to your account. Copy or download it to keep it."
PACKS_UNAVAILABLE = "Couldn't reach your saved prep sheets right now. Please try again in a minute."

router = APIRouter()


class PackClaim(BaseModel):
    """The token a guest's sheet came with (GuestSheets), sent once its reader has signed in."""

    claim: str = Field(min_length=1, max_length=100)


@router.get("/api/prep-packs")
def saved_packs(request: Request, server: ServerDep) -> Response:
    user_id = server.account(request)
    return or_unavailable(
        PACKS_UNAVAILABLE,
        lambda: JSONResponse({"packs": [p.as_json() for p in server.packs.recent(user_id)]}),
    )


# Before /api/prep-packs/{pack_id}, which would read "download" as an id.
@router.get("/api/prep-packs/download")
def download_saved_packs(request: Request, server: ServerDep) -> Response:
    """Every saved prep sheet's text, newest first, for Settings' Download all."""
    user_id = server.account(request)
    return or_unavailable(
        PACKS_UNAVAILABLE, lambda: JSONResponse({"texts": server.packs.texts(user_id)})
    )


@router.post("/api/prep-packs/claim")
def claim_guest_pack(request: Request, sent: PackClaim, server: ServerDep) -> Response:
    """A sheet whose run began before its reader signed in, saved to the account now
    (GuestSheets). It's let go only once saved, so a failed save can be tried again."""
    user_id = server.account(request)
    held = server.guest_sheets.get(sent.claim)
    if held is None:
        return JSONResponse({"error": CLAIM_GONE}, status_code=410)
    key, pack = held

    def answer() -> Response:
        pack_id = server.packs.save(user_id, key, pack)
        server.guest_sheets.forget(sent.claim)
        return JSONResponse({} if pack_id is None else {"id": pack_id})

    return or_unavailable(PACKS_UNAVAILABLE, answer)


@router.get("/api/prep-packs/{pack_id}")
def saved_pack(request: Request, pack_id: int, server: ServerDep) -> Response:
    user_id = server.account(request)

    def answer() -> Response:
        pack = server.packs.get(user_id, pack_id)
        if pack is None:
            return JSONResponse({"error": PACK_NOT_FOUND}, status_code=404)
        return JSONResponse(pack)

    return or_unavailable(PACKS_UNAVAILABLE, answer)


@router.delete("/api/prep-packs/{pack_id}")
def delete_saved_pack(request: Request, pack_id: int, server: ServerDep) -> Response:
    user_id = server.account(request)
    return or_unavailable(
        PACKS_UNAVAILABLE,
        lambda: JSONResponse({"deleted": int(server.packs.delete(user_id, pack_id))}),
    )


@router.delete("/api/prep-packs")
def delete_all_saved_packs(request: Request, server: ServerDep) -> Response:
    """Every prep sheet, and the company research kept to build the next ones from."""
    user_id = server.account(request)

    def answer() -> Response:
        deleted = server.packs.delete_all(user_id)
        server.briefs.delete_all(user_id)
        return JSONResponse({"deleted": deleted})

    return or_unavailable(PACKS_UNAVAILABLE, answer)
