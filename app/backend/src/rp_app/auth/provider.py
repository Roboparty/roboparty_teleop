"""Account sources. The built-in provider is the only one this release; a platform provider can replace it later."""

from __future__ import annotations

from dataclasses import dataclass
import hmac
from typing import Protocol


@dataclass(frozen=True)
class Account:
    account: str
    display_name: str
    roles: tuple[str, ...] = ()


class AccountProviderUnavailable(Exception):
    """The account source cannot answer right now (future remote platform timeout / 5xx)."""


class AccountProvider(Protocol):
    async def authenticate(self, account: str, password: str) -> Account | None:
        """Return the account on a correct password, None on a wrong one; raise AccountProviderUnavailable."""
        ...


class BuiltinAccountProvider:
    """Single built-in administrator. The account name is case-sensitive; the caller strips surrounding spaces."""

    ADMIN = Account(account="admin", display_name="管理员", roles=("admin",))

    def __init__(self, admin_password: str) -> None:
        self._password = admin_password.encode("utf-8")

    async def authenticate(self, account: str, password: str) -> Account | None:
        # Always run the constant-time comparison so an unknown account costs the same as a wrong password.
        password_ok = hmac.compare_digest(password.encode("utf-8"), self._password)
        account_ok = hmac.compare_digest(account.encode("utf-8"), self.ADMIN.account.encode("utf-8"))
        return self.ADMIN if (password_ok and account_ok) else None
