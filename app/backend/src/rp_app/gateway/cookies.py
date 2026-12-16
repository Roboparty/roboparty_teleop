"""Session cookies scoped to a backend database, with read compatibility for the old shared cookie."""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
from pathlib import Path

from fastapi import Response

from ..auth import COOKIE_NAME


class SessionCookies:
    def __init__(self, db_path: Path) -> None:
        # Cookies share a host across ports. Independent databases need independent names.
        namespace = hashlib.sha256(str(db_path.resolve()).encode("utf-8")).hexdigest()[:16]
        self.name = f"{COOKIE_NAME}_{namespace}"

    def token(self, cookies: Mapping[str, str]) -> str | None:
        # An explicitly supplied scoped cookie always wins, including invalid or revoked tokens.
        if self.name in cookies:
            return cookies[self.name]
        return cookies.get(COOKIE_NAME)

    def set(self, response: Response, token: str, max_age_s: int) -> None:
        response.set_cookie(
            self.name, token, max_age=max_age_s, path="/", httponly=True, samesite="strict", secure=False
        )

    def clear(self, response: Response) -> None:
        # Do not remove another backend's cookies, including the legacy shared cookie.
        response.delete_cookie(self.name, path="/", httponly=True, samesite="strict", secure=False)
