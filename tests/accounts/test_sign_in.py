"""Checking the sign-in token from Supabase, with a test signing key (no network)."""

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from firmfinds.accounts.sign_in import SignIn

URL = "https://project.supabase.co"
KEY = ec.generate_private_key(ec.SECP256R1())


def token(key=KEY, **changes) -> str:
    claims = {
        "sub": "0b6f5e2a-1111-2222-3333-444455556666",
        "email": "pat@example.com",
        "aud": "authenticated",
        "iss": f"{URL}/auth/v1",
        "exp": int(time.time()) + 3600,
    } | changes
    return jwt.encode(claims, key, algorithm="ES256")


@pytest.fixture
def sign_in():
    return SignIn(URL, key_for_token=lambda _: KEY.public_key())


def test_a_signed_token_gives_the_account(sign_in):
    person = sign_in.person(f"Bearer {token()}")

    assert person.user_id == "0b6f5e2a-1111-2222-3333-444455556666"
    assert person.email == "pat@example.com"
    assert person.signed_in


@pytest.mark.parametrize(
    "header",
    [
        None,
        "",
        "Basic abc",
        "Bearer not-a-token",
        f"Bearer {token(exp=int(time.time()) - 10)}",  # expired
        f"Bearer {token(aud='anon')}",  # the public key itself, not a signed-in person
        f"Bearer {token(iss='https://other.supabase.co/auth/v1')}",
        f"Bearer {token(key=ec.generate_private_key(ec.SECP256R1()))}",  # made-up signature
    ],
)
def test_anything_else_is_a_guest_not_an_error(sign_in, header):
    assert sign_in.person(header) is None


def test_without_supabase_settings_everyone_is_a_guest():
    assert SignIn(None).person(f"Bearer {token()}") is None


def test_without_a_test_key_supabase_public_keys_are_fetched_once_and_reused(monkeypatch):
    fetched = []

    class FakeKeyClient:
        def __init__(self, url, lifespan, timeout):
            fetched.append(url)

        def get_signing_key_from_jwt(self, token):
            return type("Key", (), {"key": KEY.public_key()})()

    monkeypatch.setattr("jwt.PyJWKClient", FakeKeyClient)
    sign_in = SignIn(URL)

    assert sign_in.person(f"Bearer {token()}").email == "pat@example.com"
    assert sign_in.person(f"Bearer {token()}") is not None
    assert fetched == [f"{URL}/auth/v1/.well-known/jwks.json"]
