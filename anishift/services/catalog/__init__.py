"""Anime title catalog: candidates, aliases, and season episode offsets."""

from anishift.services.catalog.anilist import AniListCatalog
from anishift.services.catalog.anizip import AniZipCatalog
from anishift.services.catalog.arm import ArmCatalog, ArmIds
from anishift.services.catalog.errors import TitleCatalogError
from anishift.services.catalog.kitsu import KitsuCatalog
from anishift.services.catalog.outage import SavedAniListCatalog
from anishift.services.catalog.tvmaze import TvMazeCatalog
from anishift.services.catalog.types import (
    BroadcastSeason,
    EpisodeAiring,
    PrequelEntry,
    SeasonAiring,
    SeasonName,
    SeasonTitle,
    TitleCandidate,
    TitleStatus,
    is_cour_title,
)

__all__ = [
    "AniListCatalog",
    "AniZipCatalog",
    "ArmCatalog",
    "ArmIds",
    "BroadcastSeason",
    "EpisodeAiring",
    "KitsuCatalog",
    "PrequelEntry",
    "SavedAniListCatalog",
    "SeasonAiring",
    "SeasonName",
    "SeasonTitle",
    "TitleCandidate",
    "TitleCatalogError",
    "TitleStatus",
    "TvMazeCatalog",
    "is_cour_title",
]
