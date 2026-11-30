"""What each address serves and what every answer carries: each page's title and
description, the sitemap, robots.txt and security.txt, the security headers, the limit on a
request's size, and the visitor's network address."""

import ipaddress
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
)

from firmfinds.accounts.sign_in import page_settings
from firmfinds.core.urls import host_of

STATIC_DIR = Path(__file__).parent / "static"


# ----- Pages and what search engines read -----

SITE_ADDRESS = "https://firmfinds.com"
ROBOTS = f"User-agent: *\nDisallow: /api/\n\nSitemap: {SITE_ADDRESS}/sitemap.xml\n"
# Where to report a security problem (RFC 9116). It expires the day the domain's
# registration ends; renew both together.
SECURITY_TXT = (
    "Contact: mailto:hello@firmfinds.com\n"
    "Expires: 2027-10-23T00:00:00+00:00\n"
    "Preferred-Languages: en\n"
    f"Canonical: {SITE_ADDRESS}/.well-known/security.txt\n"
)


@dataclass(frozen=True)
class ToolPage:
    title: str
    description: str
    listed: bool = True  # False: needs an account or is personal, so kept out of search
    content: str | None = None  # the page's own content, put into index.html's main area


TOOL_PAGES = {
    # The home page, the one tool: paste a job, get a prep sheet (2026-11-17; tried at
    # /new beside the old site's four tools, which are kept on the archive/old-tools branch).
    "/": ToolPage(
        "FirmFinds: A Cited Prep Sheet for Any Job in Two Minutes",
        "Paste a job link or posting and get a prep sheet in about two minutes: the job's "
        "details, a cited company snapshot, people to know, talking points, and questions to ask.",
        content="home.html",
    ),
    "/settings": ToolPage(
        "Settings | FirmFinds",
        "Change FirmFinds' look, motion, and how prep sheets behave, or download or delete your "
        "prep sheets or account.",
        listed=False,
    ),
    # The sign-in pop-up's own addresses open it over the home page.
    "/sign-in": ToolPage(
        "Sign in | FirmFinds",
        "Sign in to keep your prep sheets on every device.",
        listed=False,
        content="home.html",
    ),
    "/create-account": ToolPage(
        "Create an account | FirmFinds",
        "Create a free FirmFinds account to keep your prep sheets on every device.",
        listed=False,
        content="home.html",
    ),
    "/about": ToolPage(
        "About FirmFinds: How a Cited Prep Sheet Is Made",
        "How FirmFinds researches a job's company, what each part of a prep sheet means, and "
        "what the site stores.",
        content="about.html",
    ),
    "/legal": ToolPage(
        "Privacy and Terms | FirmFinds",
        "What FirmFinds keeps about you, who else handles it, how to delete it, and the terms for "
        "using the site.",
        content="legal.html",
    ),
}
# Addresses of the old site that now open the home page: the old tools (on the
# archive/old-tools branch since 2026-11-17), Saved, and the home page's trial address.
MOVED_TO_HOME = ("/new", "/prep", "/companies", "/jobs", "/ask", "/saved")


def sitemap() -> str:
    paths = [path for path, page in TOOL_PAGES.items() if page.listed]
    urls = "".join(f"<url><loc>{SITE_ADDRESS}{path}</loc></url>" for path in paths)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>'
    )


@lru_cache
def tool_page_html(path: str) -> str:
    """The app's one page with this address's title, description, and canonical address."""
    page = TOOL_PAGES[path]
    head_tags = {
        r"<title>[^<]*</title>": f"<title>{page.title}</title>"
        + ("" if page.listed else '\n    <meta name="robots" content="noindex" />'),
        r'(?<=name="description"\n      content=")[^"]*': page.description,
        r'(?<=rel="canonical" href=")[^"]*': f"{SITE_ADDRESS}{path}",
        r'(?<=property="og:url" content=")[^"]*': f"{SITE_ADDRESS}{path}",
        # A shared link's preview names the page it opens, not the home page.
        r'(?<=property="og:title" content=")[^"]*': page.title,
        r'(?<=property="og:description"\n      content=")[^"]*': page.description,
    }
    text = (STATIC_DIR / "index.html").read_text()
    for pattern, value in head_tags.items():
        text, replaced = re.subn(pattern, value, text, count=1)
        if not replaced:
            raise RuntimeError(f"index.html has no tag matching {pattern}")
    if page.content:
        text = text.replace("<!-- page content -->", (STATIC_DIR / page.content).read_text())
    return text


def tool_page(path: str) -> HTMLResponse:
    return HTMLResponse(tool_page_html(path))


# ----- Headers, and what a request may be -----


def outside_scripts() -> list[str]:
    """The address of each script index.html loads from another site."""
    page = (STATIC_DIR / "index.html").read_text()
    return re.findall(r'<script\b[^>]*?\bsrc="(https://[^"]+)"', page)


def content_security_policy() -> str:
    """Scripts only from this site and the pinned Supabase script; no inline script or
    style, so text that slips into the page's HTML still can't run (pentest, 2026-10-31).
    The outside script is named by its whole address: naming only its site would let
    every other file there run too (security cycle, 2026-11-09).
    The page talks only to this server and the Supabase project it signs in with."""
    supabase = host_of(page_settings()["supabase_url"] or "")
    connect = f"'self' https://{supabase}" if supabase else "'self'"
    scripts = " ".join(["'self'", *outside_scripts()])
    return (
        f"default-src 'self'; script-src {scripts}; style-src 'self'; "
        f"img-src 'self' data:; font-src 'self'; connect-src {connect}; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"
    )


# Device features the page never uses, switched off for it and anything it embeds. The
# microphone is the site's own only: a practice answer can be spoken (2026-11-19).
UNUSED_FEATURES = (
    "accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), "
    "microphone=(self), payment=(), usb=()"
)


def security_headers(policy: str) -> dict[str, str]:
    return {
        "Content-Security-Policy": policy,
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",  # older browsers' frame-ancestors
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
        "Permissions-Policy": UNUSED_FEATURES,
    }


FROM_ANOTHER_SITE = "This request came from another website, so it wasn't run."


# Every body the page sends (a report, settings, a saved job) is under 3 KB. Starlette reads
# a whole body into memory, so without a limit a few 100 MB bodies could use up the free
# server's 512 MB (pentest, 2026-10-31).
MAX_BODY_BYTES = 64_000
TOO_LARGE = "That request is too large."


class BodyLimit:
    """Refuses request bodies over MAX_BODY_BYTES, by their stated length or, without
    one, as soon as more than that has arrived."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        stated = dict(scope["headers"]).get(b"content-length", b"0")
        if not stated.isdigit() or int(stated) > MAX_BODY_BYTES:
            too_large = JSONResponse({"error": TOO_LARGE}, status_code=413)
            return await too_large(scope, receive, send)
        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > MAX_BODY_BYTES:
                raise HTTPException(status_code=413, detail=TOO_LARGE)
            return message

        return await self.app(scope, limited_receive, send)


def visitor_address(request: Request) -> str:
    """The visitor's network address.

    On Render, requests pass Cloudflare, then Render's load balancer and a local proxy.
    Cloudflare puts the visitor's address in CF-Connecting-IP and rejects requests that
    try to set it themselves, so that header is used first. X-Forwarded-For can't be
    trusted the same way: its left entries are whatever the visitor sent, and its
    rightmost entry is one of Render's proxies, which changes from request to request
    (seen live 2026-10-23). Without CF-Connecting-IP (a laptop, the tests), the rightmost
    X-Forwarded-For entry or the direct connection is used."""
    cloudflare = request.headers.get("cf-connecting-ip", "").strip()
    if is_ip_address(cloudflare):
        return cloudflare
    forwarded = request.headers.get("x-forwarded-for", "")
    if entries := [entry.strip() for entry in forwarded.split(",") if entry.strip()]:
        return entries[-1]
    return request.client.host if request.client else "unknown"


def is_ip_address(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True
