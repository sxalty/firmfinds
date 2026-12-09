"""Answers the page's sign-in requests the way Supabase's servers do.

Only the network answer is fake. The page's real Supabase script makes the requests, and the
real server checks each token's signature, so sign-in is tested from form to account.
"""

import json
import time
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlparse

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from playwright.sync_api import Route

AUTH_URL = "https://auth.firmfinds.test"
PUBLISHABLE_KEY = "e2e-publishable-key"
PASSWORD = "correct-horse-battery"
ACCESS_CONTROL = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "*, authorization, apikey, content-type, x-client-info, "
    "x-supabase-api-version",
    "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
}


@dataclass
class FakeSupabase:
    accounts: dict[str, str] = field(default_factory=dict)  # email -> password
    confirm_by_email: bool = False
    reset_emails: list[str] = field(default_factory=list)
    private_key: ec.EllipticCurvePrivateKey = field(
        default_factory=lambda: ec.generate_private_key(ec.SECP256R1())
    )

    @property
    def public_key(self) -> ec.EllipticCurvePublicKey:
        return self.private_key.public_key()

    def add_account(self, email: str, password: str = PASSWORD) -> str:
        self.accounts[email] = password
        return email

    @staticmethod
    def user_id(email: str) -> str:
        return f"user-{email.split('@')[0]}"

    def _user(self, email: str) -> dict:
        return {
            "id": self.user_id(email),
            "aud": "authenticated",
            "role": "authenticated",
            "email": email,
            "app_metadata": {"provider": "email"},
            "user_metadata": {},
            "created_at": "2026-11-01T00:00:00Z",
        }

    def _session(self, email: str) -> dict:
        expires_at = int(time.time()) + 3600
        token = jwt.encode(
            {
                "sub": self.user_id(email),
                "email": email,
                "aud": "authenticated",
                "role": "authenticated",
                "iss": f"{AUTH_URL}/auth/v1",
                "exp": expires_at,
            },
            self.private_key,
            algorithm="ES256",
        )
        return {
            "access_token": token,
            "token_type": "bearer",
            "expires_in": 3600,
            "expires_at": expires_at,
            "refresh_token": f"refresh-{email}",
            "user": self._user(email),
        }

    def _email_in(self, route: Route) -> str:
        token = route.request.headers["authorization"].removeprefix("Bearer ")
        return jwt.decode(token, options={"verify_signature": False})["email"]

    def _password_grant(self, body: dict) -> tuple[int, dict]:
        email = body.get("email", "")
        if self.accounts.get(email) != body.get("password"):
            return 400, {"error_code": "invalid_credentials", "msg": "Invalid login credentials"}
        return 200, self._session(email)

    def _sign_up(self, body: dict) -> tuple[int, dict]:
        email = body["email"]
        if email in self.accounts and self.confirm_by_email:
            # Supabase with email confirmation on: an email that already has an account gets
            # the same answer as a new one, and no email, so as not to reveal who has one.
            return 200, self._user(email) | {"identities": []}
        if email in self.accounts:
            return 422, {"error_code": "user_already_exists", "msg": "User already registered"}
        self.accounts[email] = body["password"]
        return 200, self._user(email) if self.confirm_by_email else self._session(email)

    def _answer(self, route: Route) -> tuple[int, dict]:
        request = route.request
        url = urlparse(request.url)
        path = url.path.removeprefix("/auth/v1/")
        body = request.post_data_json if request.post_data else {}
        email_grant = parse_qs(url.query).get("grant_type") == ["password"]
        answers = {
            ("POST", "token"): lambda: (
                self._password_grant(body)
                if email_grant
                else (200, self._session(body["refresh_token"].removeprefix("refresh-")))
            ),
            ("POST", "signup"): lambda: self._sign_up(body),
            ("POST", "logout"): lambda: (200, {}),
            ("GET", "user"): lambda: (200, self._user(self._email_in(route))),
            ("PUT", "user"): lambda: (200, self._user(self._email_in(route))),
        }
        if request.method == "POST" and path == "recover":
            self.reset_emails.append(body["email"])
            return 200, {}
        return answers[(request.method, path)]()

    def handle(self, route: Route) -> None:
        if route.request.method == "OPTIONS":
            route.fulfill(status=204, headers=ACCESS_CONTROL)
            return
        status, answer = self._answer(route)
        route.fulfill(
            status=status,
            headers=ACCESS_CONTROL | {"Content-Type": "application/json"},
            body=json.dumps(answer),
        )
