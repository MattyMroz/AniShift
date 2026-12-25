"""Application directory layout, free of domain imports and filesystem mutations."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

__all__ = [
    "AUDIOBOOK_DIRECTORY",
    "COVER_DIRECTORY",
    "ENV_CONFIG_DIR",
    "QUALITY_DIRECTORY",
    "READY_DIRECTORY",
    "RESTORE_STAGING_PREFIX",
    "SUBS_DIRECTORY",
    "TASK_DIRECTORIES",
    "TMP_DIRECTORY",
    "TRANSLATE_DIRECTORY",
    "WATCH_DIRECTORY",
    "WORKSPACE_DIRECTORY",
    "config_dir",
    "config_path",
    "default_workspace_dir",
    "elevenreader_dir",
    "env_path",
    "external_bin_root",
    "external_dir",
    "log_path",
    "logs_dir",
    "mal_covers_dir",
    "mal_dir",
    "mal_manga_covers_dir",
    "quality_dir",
    "ready_dir",
    "relocation_journal_dir",
    "repo_root",
    "run_journal_dir",
    "season_covers_dir",
    "task_dir",
    "tmp_dir",
    "torrent_data_dir",
    "torrent_download_dir",
    "torrent_profile_dir",
    "watch_dir",
]

# ── Constants ──────────────────────────────────────────────────────────────

ENV_CONFIG_DIR: Final[str] = "ANISHIFT_CONFIG_DIR"
"""Env var replacing ``<repo>/config`` as the directory of every runtime file."""

_CONFIG_DIR_NAME: Final[str] = "config"
"""Name of the directory holding panel preferences under the repo root."""

_CONFIG_FILE_NAME: Final[str] = "settings.json"
"""Filename of the panel-preferences JSON file."""

READY_DIRECTORY: Final[str] = "ready"
"""Workspace subdirectory collecting completed sources and their durable products."""

WORKSPACE_DIRECTORY: Final[str] = "workspace"
"""Default library directory under the repository root."""

TMP_DIRECTORY: Final[str] = "tmp"
"""Private run staging directory inside a workspace."""

QUALITY_DIRECTORY: Final[str] = ".quality"
"""Default-workspace subdirectory holding untracked quality corpora and test recordings."""

RESTORE_STAGING_PREFIX: Final[str] = f"{TMP_DIRECTORY}/.restore-"
"""Workspace-relative beginning of every private staging path a restore reserves."""

WATCH_DIRECTORY: Final[str] = "watch"
"""Resident state directory inside runtime configuration."""

SUBS_DIRECTORY: Final[str] = "subs"
"""Workspace task folder pairing one video with the sidecar subtitles it must use."""

TRANSLATE_DIRECTORY: Final[str] = "translate"
"""Workspace task folder translating text or subtitles without any video."""

AUDIOBOOK_DIRECTORY: Final[str] = "audiobook"
"""Workspace task folder turning text or subtitles into standalone narration."""

COVER_DIRECTORY: Final[str] = "cover"
"""Workspace task folder exporting one still image and audio into a single video."""

TASK_DIRECTORIES: Final[tuple[str, ...]] = (
    SUBS_DIRECTORY,
    TRANSLATE_DIRECTORY,
    AUDIOBOOK_DIRECTORY,
    COVER_DIRECTORY,
)
"""The one collection of workspace task folders, beside the data areas ``ready`` and ``tmp``."""

COVER_PAYLOADS: Final[str] = "sixel"
"""Directory beside the cover images holding their encoded SIXEL payloads."""

COVER_ENCODING: Final[int] = 2
"""Version of the cover encoding in every stored payload name; payloads of another version are deleted."""


def repo_root() -> Path:
    """Return the single repository anchor used by the application layout."""
    return Path(__file__).resolve().parents[1]


def config_dir() -> Path:
    """Return the directory holding every runtime configuration file."""
    override: str | None = os.environ.get(ENV_CONFIG_DIR)
    if override is not None and override.strip():
        return Path(override.strip()).expanduser().resolve()
    return repo_root() / _CONFIG_DIR_NAME


def default_workspace_dir() -> Path:
    """Return the default library location before workspace overrides and validation."""
    return repo_root() / WORKSPACE_DIRECTORY


def quality_dir() -> Path:
    """Return the untracked quality corpus and test recording root inside the default workspace."""
    return default_workspace_dir() / QUALITY_DIRECTORY


def config_path() -> Path:
    """Return the absolute path to ``settings.json`` inside :func:`config_dir`."""
    return config_dir() / _CONFIG_FILE_NAME


def watch_dir() -> Path:
    """Return the state and local-control directory of the resident."""
    return config_dir() / WATCH_DIRECTORY


def elevenreader_dir() -> Path:
    """Return the ElevenReader browser profile and session-check root."""
    return config_dir() / "elevenreader"


def mal_dir() -> Path:
    """Return the private directory of the MyAnimeList sign-in, list copy and waiting changes."""
    return config_dir() / "mal"


def mal_covers_dir() -> Path:
    """Return the cache of MyAnimeList covers, apart from AniList covers because their numbers overlap."""
    return config_dir() / "mal-covers"


def mal_manga_covers_dir() -> Path:
    """Return the cache of MyAnimeList manga covers, whose numbers overlap with those of the anime."""
    return config_dir() / "mal-manga-covers"


def season_covers_dir() -> Path:
    """Return the panel's cache of AniList covers of whole seasons, which the resident does not prune."""
    return config_dir() / "season-covers"


def covers_dir() -> Path:
    """Return the cache of AniList cover images of Library and subscription titles."""
    return config_dir() / "covers"


def saved_catalog_dir() -> Path:
    """Return the last AniList answers the application uses while AniList fails."""
    return watch_dir() / "catalog"


def cover_name(anilist_id: int) -> str:
    """Return the file name of the cached cover of one AniList entry."""
    return f"{anilist_id}.jpg"


def cover_payload_name(anilist_id: int, pixels: tuple[int, int]) -> str:
    """Return the file name of the SIXEL payload of one cover encoded at one pixel size."""
    return f"{anilist_id}-{pixels[0]}x{pixels[1]}-v{COVER_ENCODING}.six"


def torrent_profile_dir() -> Path:
    """Return the private torrent client's configuration and resume-data root."""
    return config_dir() / "qbittorrent"


def torrent_data_dir(profile: Path) -> Path:
    """Return the vendor data directory inside a private torrent profile."""
    return profile / "qBittorrent"


def torrent_download_dir(profile: Path) -> Path:
    """Return the private client's fallback destination used to verify its profile."""
    return torrent_data_dir(profile) / "downloads"


def ready_dir(workspace: Path) -> Path:
    """Return the completed-media directory inside the selected workspace."""
    return workspace / READY_DIRECTORY


def relocation_journal_dir(state_dir: Path) -> Path:
    """Return pending file-move journals inside the selected resident state directory."""
    return state_dir / "relocations"


def tmp_dir(workspace: Path) -> Path:
    """Return private run staging inside the selected workspace."""
    return workspace / TMP_DIRECTORY


def task_dir(workspace: Path, task: str) -> Path:
    """Return one of :data:`TASK_DIRECTORIES` inside the selected workspace."""
    if task not in TASK_DIRECTORIES:
        msg = f"Unknown workspace task folder: {task}"
        raise ValueError(msg)
    return workspace / task


def run_journal_dir(state_dir: Path) -> Path:
    """Return processing checkpoints inside the selected resident state directory."""
    return state_dir / "runs"


def external_dir() -> Path:
    """Return the repository's external tools and their manifest directory."""
    return repo_root() / "external"


def external_bin_root() -> Path:
    """Return the directory containing the application's downloaded executables."""
    return external_dir() / "bin"


def logs_dir() -> Path:
    """Return application logs beside the selected runtime configuration directory."""
    return config_dir().parent / "logs"


def log_path() -> Path:
    """Return the structured application log selected by the process boundary."""
    return logs_dir() / "anishift.log.jsonl"


def env_path() -> Path:
    """Return the repository-level environment file."""
    return repo_root() / ".env"
