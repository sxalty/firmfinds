"""The site's own pages and files: each page's address (its title and description are in
web/pages.py), addresses that open the home page, robots.txt, the sitemap, security.txt, the icons
browsers ask for, Render's health check, and what the page needs to offer sign-in."""

from collections.abc import Callable
from functools import partial

from fastapi import APIRouter
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)

from firmfinds.accounts.sign_in import page_settings
from firmfinds.web.pages import (
    MOVED_TO_HOME,
    ROBOTS,
    SECURITY_TXT,
    STATIC_DIR,
    TOOL_PAGES,
    sitemap,
    tool_page,
)

router = APIRouter()


def add_page(path: str, make_page: Callable[[], Response]) -> None:
    def page() -> Response:
        return make_page()

    # HEAD too: link checkers and uptime monitors ask with it.
    router.add_api_route(path, page, methods=["GET", "HEAD"], include_in_schema=False)


# One page with one top bar everywhere; app.js picks the view from the address, and the
# server gives each address its own title so search results describe the right page.
for path in TOOL_PAGES:
    add_page(path, partial(tool_page, path))
for path in MOVED_TO_HOME:
    add_page(path, partial(RedirectResponse, "/", status_code=301))
add_page("/robots.txt", partial(PlainTextResponse, ROBOTS))
add_page("/sitemap.xml", partial(Response, sitemap(), media_type="application/xml"))
add_page("/.well-known/security.txt", partial(PlainTextResponse, SECURITY_TXT))
# Browsers and search engines ask for these icons on their own.
add_page("/favicon.ico", partial(FileResponse, STATIC_DIR / "favicon.ico"))
add_page("/apple-touch-icon.png", partial(FileResponse, STATIC_DIR / "apple-touch-icon.png"))
# Render checks this to know the app is up.
add_page("/health", partial(JSONResponse, {"status": "ok"}))


@router.get("/api/settings")
def settings() -> dict:
    """What the page needs to offer sign-in (nothing secret)."""
    return page_settings()
