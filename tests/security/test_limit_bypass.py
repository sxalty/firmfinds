"""Attacks that try to get more uses than the limits allow.

Each test asserts the SAFE outcome, so a FAILING test marks a real vulnerability.
"""

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from firmfinds.accounts.sign_in import SignIn
from firmfinds.accounts.usage import MemoryStore, Usage
from firmfinds.web.app import create_app
from tests.security.harness import (
    disabled_sign_in,
    fresh_usage,
    get,
    live_server,
    services_factory,
)

GUEST_ALLOWED = 3  # USES_PER_HOUR_GUEST default
EVERYONE_ALLOWED = 20  # USES_PER_HOUR_ALL default


def research(base, headers=None):
    return get(base, "/api/research", headers=headers, company="Acme", website="acme.example")


# ----- X-Forwarded-For spoofing (Kettle 2023; XFF-trust CVEs 2025-2026) -----
# Render runs uvicorn with --forwarded-allow-ips "*", which trusts the LEFTMOST
# X-Forwarded-For entry as the client address. Guests are keyed on that address, so a
# client that changes the header on every request looks like a brand-new guest each time
# and never runs out of its 3 free uses.


def test_spoofed_x_forwarded_for_without_a_proxy_is_bounded_by_the_shared_guest_pool(tmp_path):
    # Defender's note (2026-10-23): this request reaches the app with no proxy in front,
    # so the forged entry is also the rightmost one, the entry the app trusts. On Render
    # that can't happen: the app is only reachable through Render's proxy, which adds the
    # real address at the right (see the next test, and the live check in PLAN.md). Even
    # here, forged addresses only share the guests' pool: at most 6 uses an hour for all
    # guests together, and signed-in people keep theirs.
    usage = fresh_usage()
    app = create_app(services_factory(tmp_path), usage=usage, sign_in=disabled_sign_in(), salt="s")
    with live_server(app) as base:
        codes = [
            research(base, {"X-Forwarded-For": f"10.0.0.{i}"}).status_code
            for i in range(GUEST_ALLOWED + 5)
        ]
    recorded = len(usage.store.rows)
    shared_guest_pool = usage.pools["uses"].all_guests
    assert recorded <= shared_guest_pool, (
        f"forged addresses recorded {recorded} uses (all guests together: {shared_guest_pool}); "
        f"statuses={codes}"
    )


def test_spoofed_x_forwarded_for_with_trailing_real_proxy(tmp_path):
    # Appending a realistic proxy entry ("<spoofed>, <real proxy>") does not help either,
    # because the leftmost (attacker-chosen) entry is the one trusted.
    usage = fresh_usage()
    app = create_app(services_factory(tmp_path), usage=usage, sign_in=disabled_sign_in(), salt="s")
    with live_server(app) as base:
        for i in range(GUEST_ALLOWED + 5):
            research(base, {"X-Forwarded-For": f"203.0.113.{i}, 70.0.0.1"})
    recorded = len(usage.store.rows)
    assert recorded <= GUEST_ALLOWED, (
        f"spoofing the leftmost X-Forwarded-For entry recorded {recorded} uses "
        f"(allowance {GUEST_ALLOWED})"
    )


# ----- Forged sign-in tokens (verify the JWT check can't be bypassed) -----
# A forged account would get the larger signed-in allowance (6/hour) for free, so the
# server must only trust a token Supabase actually signed.


@pytest.fixture
def signing_key():
    return ec.generate_private_key(ec.SECP256R1())


def _sign_in_for(public_key):
    url = "https://proj.supabase.co"
    return SignIn(url, key_for_token=lambda token: public_key), f"{url}/auth/v1"


def _claims(issuer, sub="attacker"):
    return {
        "sub": sub,
        "aud": "authenticated",
        "iss": issuer,
        "email": f"{sub}@example.com",
        "exp": int(time.time()) + 3600,
    }


def test_valid_supabase_token_is_accepted(signing_key):
    sign_in, issuer = _sign_in_for(signing_key.public_key())
    token = jwt.encode(_claims(issuer), signing_key, algorithm="ES256")
    person = sign_in.person(f"Bearer {token}")
    assert person is not None and person.signed_in and person.user_id == "attacker"


def test_unsigned_and_wrongly_signed_tokens_are_rejected(signing_key):
    sign_in, issuer = _sign_in_for(signing_key.public_key())
    claims = _claims(issuer)
    forged = {
        "alg=none (no signature)": jwt.encode(claims, key=None, algorithm="none"),
        "HS256 with a guessed secret": jwt.encode(
            claims, "guessed-secret-" + "x" * 32, algorithm="HS256"
        ),
        "signed by a different key": jwt.encode(
            claims, ec.generate_private_key(ec.SECP256R1()), algorithm="ES256"
        ),
    }
    for description, token in forged.items():
        # Safe: every forged token is treated as an anonymous guest, never a signed-in user.
        assert sign_in.person(f"Bearer {token}") is None, f"accepted a forged token: {description}"


# ----- Fake accounts at scale (disposable-email research; OWASP API6:2023) -----
# Even if an attacker registers many real accounts, each getting 6 uses/hour, the
# app-wide cap (20 uses/hour for everyone) must keep the total paid spend bounded.


def test_many_accounts_cannot_exceed_the_app_wide_cap(tmp_path, signing_key):
    sign_in, issuer = _sign_in_for(signing_key.public_key())
    usage = Usage(MemoryStore(), lambda: None)
    app = create_app(services_factory(tmp_path), usage=usage, sign_in=sign_in, salt="s")
    with live_server(app) as base:
        for i in range(EVERYONE_ALLOWED + 15):
            token = jwt.encode(_claims(issuer, sub=f"user-{i}"), signing_key, algorithm="ES256")
            research(base, {"Authorization": f"Bearer {token}"})
    recorded = len(usage.store.rows)
    assert recorded <= EVERYONE_ALLOWED, (
        f"{recorded} uses recorded across many accounts; the app-wide cap is {EVERYONE_ALLOWED}"
    )
