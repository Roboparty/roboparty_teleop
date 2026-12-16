"""B1 login sessions, account seats and server-side kick (see app/backend/docs/auth.md)."""

from .provider import Account, AccountProvider, AccountProviderUnavailable, BuiltinAccountProvider
from .service import AUTH_CLOSE_CODE, AuthError, AuthService, LoginResult, watch_only
from .sessions import COOKIE_NAME, AuthSession, summarize_agent

__all__ = [
    "AUTH_CLOSE_CODE",
    "COOKIE_NAME",
    "Account",
    "AccountProvider",
    "AccountProviderUnavailable",
    "AuthError",
    "AuthService",
    "AuthSession",
    "BuiltinAccountProvider",
    "LoginResult",
    "summarize_agent",
    "watch_only",
]
