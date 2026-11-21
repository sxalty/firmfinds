"""Who is signed in: checks the token the page sends after a Supabase sign-in.

The page signs people in with Supabase directly (email and password; Google or GitHub only
if they're switched on in Supabase), so this server never sees a password. After sign-in,
the page sends a token signed by Supabase with every request. The server checks the
signature with Supabase's public keys, so a token can't be made up or edited. A missing,
expired, or unreadable token simply means a guest, never an error.
"""

import os
from collections.abc import Callable
from typing import Any

import jwt
from dotenv import load_dotenv

from firmfinds.accounts.usage import Person

KEYS_TIMEOUT = 5  # seconds to wait for Supabase's public keys


class SignIn:
    def __init__(
        self,
        supabase_url: str | None,
        key_for_token: Callable[[str], Any] | None = None,
    ):
        self.supabase_url = (supabase_url or "").rstrip("/")
        self.issuer = f"{self.supabase_url}/auth/v1"
        self._key_for_token = key_for_token
        self._keys: jwt.PyJWKClient | None = None

    @property
    def enabled(self) -> bool:
        return bool(self.supabase_url)

    def key_for_token(self, token: str) -> Any:
        if self._key_for_token:
            return self._key_for_token(token)
        if self._keys is None:
            # Supabase publishes its public keys here; they are cached for an hour. A short
            # wait: the library's 30 seconds would hold every signed-in request behind one
            # fetch if Supabase hung (security cycle, 2026-11-11).
            self._keys = jwt.PyJWKClient(
                f"{self.issuer}/.well-known/jwks.json", lifespan=3600, timeout=KEYS_TIMEOUT
            )
        return self._keys.get_signing_key_from_jwt(token).key

    def person(self, authorization: str | None) -> Person | None:
        """The signed-in account in an "Authorization: Bearer <token>" header, or None."""
        if not self.enabled or not authorization or not authorization.startswith("Bearer "):
            return None
        token = authorization.removeprefix("Bearer ").strip()
        try:
            claims = jwt.decode(
                token,
                self.key_for_token(token),
                algorithms=["ES256", "RS256"],
                audience="authenticated",
                issuer=self.issuer,
                options={"require": ["exp", "sub"]},
            )
        # TypeError: a header naming RSA for Supabase's EC key, which anyone can write
        # (pentest, 2026-10-31: it was a server error on every page, not a guest).
        except (jwt.PyJWTError, TypeError, ValueError):
            return None
        # Anonymous sign-ins are off in Supabase; if they were ever switched on, anyone
        # could make as many "accounts" as they liked, each with its own uses.
        if claims.get("is_anonymous"):
            return None
        email = claims.get("email")
        return Person(user_id=claims["sub"], email=email if isinstance(email, str) else None)


def sign_in_from_env() -> SignIn:
    load_dotenv()
    return SignIn(os.environ.get("SUPABASE_URL"))


def page_settings() -> dict:
    """What the page needs to sign people in. The publishable key is public by design: it
    only lets the page start a sign-in, and the database table refuses it."""
    load_dotenv()
    return {
        "supabase_url": os.environ.get("SUPABASE_URL") or None,
        "supabase_key": os.environ.get("SUPABASE_PUBLISHABLE_KEY") or None,
    }
