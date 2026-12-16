"""B11 identity session (tasks.md §4): who is signed in on this capture computer."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Literal

from ..contracts import AccountInfoView, AccountView
from ..platform import PlatformAccount, PlatformAuthError, PlatformError

if TYPE_CHECKING:
    from ..platform import TaskPlatform
    from ..store.database import AppStore

logger = logging.getLogger(__name__)

ACCOUNT_SETTING = "tasks.account"
AccountState = Literal["signed_in", "signed_out", "expired"]


class AccountSession:
    """Current account. Until the account platform exists, the adapter's `get_me` is the login."""

    def __init__(self, store: AppStore, platform: TaskPlatform, *, station_id: str) -> None:
        self._store = store
        self._platform = platform
        self.station_id = station_id
        self.state: AccountState = "signed_out"
        self.account: PlatformAccount | None = None

    @property
    def mock(self) -> bool:
        return getattr(self._platform, "kind", "") == "mock"

    @property
    def account_id(self) -> str | None:
        return self.account.account_id if self.account and self.state != "signed_out" else None

    @property
    def can_sync(self) -> bool:
        return self.state == "signed_in" and self.account is not None

    def restore(self) -> None:
        """Load the cached account so cached tasks are usable before (or without) the network."""
        cached = self._store.get_setting(ACCOUNT_SETTING)
        if isinstance(cached, dict):
            try:
                self.account = PlatformAccount.from_dict(cached)
                self.state = "signed_in"
            except PlatformError:
                logger.warning("忽略无法识别的缓存账号: %r", cached)

    async def refresh(self) -> bool:
        """Ask the platform who is signed in. Returns True when the account changed."""
        try:
            account = await self._platform.get_me()
        except PlatformAuthError:
            if self.account is not None:
                self.state = "expired"
            return True
        # Network failures keep the cached account signed in (offline use); other errors propagate.
        changed = account != self.account or self.state != "signed_in"
        self.account = account
        self.state = "signed_in"
        if changed:
            self._store.set_setting(ACCOUNT_SETTING, account.to_dict())
        return changed

    def view(self) -> AccountView:
        account = self.account if self.state != "signed_out" else None
        return AccountView(
            state=self.state,
            account=AccountInfoView(**account.to_dict()) if account else None,
            station_id=self.station_id,
            mock=self.mock,
        )
