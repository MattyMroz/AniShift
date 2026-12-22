"""Catalog domain exception hierarchy."""

from __future__ import annotations

from anishift.errors import TransientError

__all__ = ["TitleCatalogError", "TitleNotFoundError"]


class TitleCatalogError(TransientError):
    """Raised when the title catalog is unreachable or answers with an unusable body."""


class TitleNotFoundError(TitleCatalogError):
    """Raised when a working title catalog answers that it has no such entry."""
