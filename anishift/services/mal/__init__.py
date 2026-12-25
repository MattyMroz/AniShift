"""MyAnimeList client: sign-in, the owner's lists, changes and search."""

from anishift.services.mal.auth import MalSession
from anishift.services.mal.callback import CALLBACK_URL
from anishift.services.mal.client import MalClient
from anishift.services.mal.connection import MalConnection
from anishift.services.mal.errors import (
    MalError,
    MalLoginRequiredError,
    MalPausedError,
    MalRefusedError,
    MalSignInError,
    MalStorageError,
    MalUnavailableError,
    MalUnconfirmedError,
    SignInFailure,
)
from anishift.services.mal.tokens import MalTokenStore
from anishift.services.mal.types import (
    MalAnswer,
    MalChange,
    MalEntry,
    MalKind,
    MalListed,
    MalSeason,
    MalStatus,
    MalTitle,
)

__all__ = [
    "CALLBACK_URL",
    "MalAnswer",
    "MalChange",
    "MalClient",
    "MalConnection",
    "MalEntry",
    "MalError",
    "MalKind",
    "MalListed",
    "MalLoginRequiredError",
    "MalPausedError",
    "MalRefusedError",
    "MalSeason",
    "MalSession",
    "MalSignInError",
    "MalStatus",
    "MalStorageError",
    "MalTitle",
    "MalTokenStore",
    "MalUnavailableError",
    "MalUnconfirmedError",
    "SignInFailure",
]
