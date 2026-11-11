"""Forged, odd, and borrowed sign-in tokens (pentest, 2026-10-31). Whatever the header
says, a token that Supabase's key didn't sign for this project means a guest: never an
error, never someone's account. Supabase's real key list is faked (no network)."""

import base64
import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient
from jwt.algorithms import ECAlgorithm

from firmfinds.accounts.sign_in import SignIn
from firmfinds.accounts.usage import MemoryStore, Usage
from firmfinds.web.app import create_app
from tests.security.harness import services_factory

URL = "https://project.supabase.example"
KEY = ec.generate_private_key(ec.SECP256R1())
KID = "supabase-key-1"
ATTACKER = ec.generate_private_key(ec.SECP256R1())


def claims(**changes) -> dict:
    return {
        "sub": "0b6f5e2a-1111-2222-3333-444455556666",
        "email": "pat@example.com",
        "aud": "authenticated",
        "iss": f"{URL}/auth/v1",
        "exp": int(time.time()) + 3600,
    } | changes


def signed(key=KEY, headers=None, **changes) -> str:
    return jwt.encode(
        claims(**changes), key, algorithm="ES256", headers={"kid": KID} | (headers or {})
    )


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def handmade(header: dict, body: dict, signature: bytes = b"x") -> str:
    """A token with any header, which no library would sign that way."""
    return ".".join(
        [b64(json.dumps(header).encode()), b64(json.dumps(body).encode()), b64(signature)]
    )


@pytest.fixture
def jwks_fetches(monkeypatch) -> list[str]:
    """Supabase's published keys, served from memory; each fetch is recorded."""
    fetches: list[str] = []
    published = {"keys": [ECAlgorithm.to_jwk(KEY.public_key(), as_dict=True) | {"kid": KID}]}

    def fetch_data(self):
        fetches.append(self.uri)
        return published

    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", fetch_data)
    return fetches


@pytest.fixture
def sign_in(jwks_fetches) -> SignIn:
    return SignIn(URL)  # the real key client, as on Render


def test_a_real_token_is_still_an_account(sign_in):
    person = sign_in.person(f"Bearer {signed()}")

    assert person is not None and person.email == "pat@example.com"


def public_pem() -> bytes:
    return KEY.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )


FORGED = {
    "alg none": lambda: handmade({"alg": "none", "kid": KID}, claims(), b""),
    "HS256 signed with the public key": lambda: _hs256_with_public_key(),
    # The header names RSA but the published key is EC: PyJWT raised TypeError, a 500.
    "RS256 header on an EC key": lambda: jwt.encode(
        claims(),
        rsa.generate_private_key(public_exponent=65537, key_size=2048),
        algorithm="RS256",
        headers={"kid": KID},
    ),
    "unknown kid": lambda: signed(headers={"kid": "made-up"}),
    "no kid": lambda: jwt.encode(claims(), KEY, algorithm="ES256"),
    "signed by another key": lambda: signed(ATTACKER),
    "key list on the attacker's site": lambda: signed(
        ATTACKER, headers={"jku": "https://evil.example/jwks.json"}
    ),
    "key inside the token": lambda: signed(
        ATTACKER, headers={"jwk": ECAlgorithm.to_jwk(ATTACKER.public_key(), as_dict=True)}
    ),
    "expired": lambda: signed(exp=int(time.time()) - 10),
    "not valid yet": lambda: signed(nbf=int(time.time()) + 3600),
    "wrong audience": lambda: signed(aud="anon"),
    "wrong issuer": lambda: signed(iss="https://evil.example/auth/v1"),
    "another Supabase project": lambda: signed(iss="https://other.supabase.example/auth/v1"),
    "no expiry": lambda: _without("exp"),
    "no account id": lambda: _without("sub"),
    "account id not text": lambda: signed(sub=12345),
}


def _hs256_with_public_key() -> str:
    import hashlib
    import hmac

    header = b64(json.dumps({"alg": "HS256", "kid": KID}).encode())
    body = b64(json.dumps(claims()).encode())
    signature = hmac.new(public_pem(), f"{header}.{body}".encode(), hashlib.sha256).digest()
    return f"{header}.{body}.{b64(signature)}"


def _without(name: str) -> str:
    body = {key: value for key, value in claims().items() if key != name}
    return jwt.encode(body, KEY, algorithm="ES256", headers={"kid": KID})


@pytest.mark.parametrize("kind", FORGED)
def test_a_forged_or_borrowed_token_is_a_guest_never_an_error(sign_in, kind):
    assert sign_in.person(f"Bearer {FORGED[kind]()}") is None


@pytest.mark.parametrize(
    "header",
    [
        "Bearer",
        "Bearer ",
        "bearer " + "a.b.c",
        "Basic dXNlcjpwYXNz",
        "Bearer a.b",
        "Bearer " + "A" * 200_000,
        "Bearer " + b64(b"\xff\xfe") + ".e30.x",
        "Bearer " + handmade({"alg": "ES256", "kid": ["a"]}, claims()),
        "Bearer " + handmade({"alg": ["ES256"], "kid": KID}, claims()),
    ],
)
def test_malformed_headers_are_guests(sign_in, header):
    assert sign_in.person(header) is None


def test_an_email_that_is_not_text_is_left_out(sign_in):
    person = sign_in.person(f"Bearer {signed(email=['a@example.com', 'b@example.com'])}")

    assert person is not None and person.email is None


def test_made_up_key_ids_cannot_make_the_server_refetch_keys_on_every_request(
    sign_in, jwks_fetches
):
    """PyJWT refetches the key list for an unknown kid at most once every 30 seconds."""
    for number in range(50):
        sign_in.person(f"Bearer {signed(headers={'kid': f'made-up-{number}'})}")

    assert len(jwks_fetches) <= 2


def test_the_app_answers_a_mismatched_token_as_a_guest(tmp_path, jwks_fetches):
    app = create_app(
        services_factory(tmp_path),
        usage=Usage(MemoryStore(), lambda: None),
        sign_in=SignIn(URL),
        salt="s",
    )
    token = FORGED["RS256 header on an EC key"]()

    response = TestClient(app).get("/api/limits", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200 and response.json()["signed_in"] is False


def test_an_anonymous_supabase_sign_in_is_a_guest(sign_in):
    """Anonymous sign-ins are switched off in Supabase. If that setting were ever turned
    on, anyone could make as many as they liked, and each would count as an account with
    its own uses (security cycle, 2026-11-11). The server no longer relies on the setting."""
    assert sign_in.person(f"Bearer {signed(is_anonymous=True)}") is None
    assert sign_in.person(f"Bearer {signed(is_anonymous=False)}") is not None


def test_supabases_keys_are_fetched_with_a_short_wait(monkeypatch):
    """PyJWT waits up to 30 seconds for the keys and holds every other signed-in request
    meanwhile, so a Supabase that hung would hang them all (security cycle, 2026-11-11).
    A failed fetch is a guest, as before."""
    made = {}

    class RecordingClient:
        def __init__(self, uri, **settings):
            made.update(settings)

        def get_signing_key_from_jwt(self, token):
            raise jwt.PyJWKClientConnectionError("Supabase didn't answer")

    monkeypatch.setattr(jwt, "PyJWKClient", RecordingClient)

    person = SignIn(URL).person(f"Bearer {signed()}")

    assert person is None
    assert made["timeout"] <= 5
    assert made["lifespan"] == 3600
