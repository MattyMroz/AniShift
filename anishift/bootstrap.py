"""Application composition root."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from anishift.config.env_file import env_path
from anishift.config.settings import Settings
from anishift.config.user_settings import UserSettings, load_user_settings
from anishift.config.workspace import WorkspaceConflict, ensure_workspace_dir, resolve_workspace_root
from anishift.utils.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Sequence

    import httpx

    from anishift.application.acquisition import AcquisitionService
    from anishift.application.artifacts import SourceGroup
    from anishift.application.cancellation import CancellationToken
    from anishift.application.discovery import DiscoveryResult
    from anishift.application.mal_list import MalList
    from anishift.application.service import AppService
    from anishift.services.http_requests import RequestControl
    from anishift.services.torrents import Release

__all__ = ["AppContext", "bootstrap", "create_app_service", "production_service"]

logger = get_logger(__name__)


@dataclass(slots=True)
class AppContext:
    """Wired application context."""

    settings: Settings
    user_settings: UserSettings
    workspace_root: Path
    workspace_conflicts: tuple[WorkspaceConflict, ...] = ()


def bootstrap(
    *,
    settings: Settings | None = None,
    create_dirs: bool = True,
) -> AppContext:
    """Load config, resolve the workspace, and return an :class:`AppContext`."""
    resolved = settings if settings is not None else Settings(_env_file=env_path())
    user_settings = load_user_settings()
    workspace_root = resolve_workspace_root(
        override=resolved.workspace_root or None,
    )
    conflicts: tuple[WorkspaceConflict, ...] = ensure_workspace_dir(workspace_root) if create_dirs else ()

    logger.debug(
        "Application context composed",
        create_dirs=create_dirs,
        workspace_name=workspace_root.name,
        translation_engine=user_settings.translation_engine,
        tts_engine=user_settings.tts_engine,
    )

    return AppContext(
        settings=resolved,
        user_settings=user_settings,
        workspace_root=workspace_root,
        workspace_conflicts=conflicts,
    )


def create_app_service(context: AppContext, *, managed_torrents: bool = False) -> AppService:
    """Build the shared application facade while keeping providers lazy."""
    import httpx  # noqa: PLC0415

    from anishift.application.inspection import WorkspaceInspector  # noqa: PLC0415
    from anishift.application.runtime import ProductionHandlerFactory  # noqa: PLC0415
    from anishift.application.service import AppService  # noqa: PLC0415
    from anishift.services.http_requests import RequestControl  # noqa: PLC0415
    from anishift.services.media import DefaultMediaProbe  # noqa: PLC0415

    request_control: RequestControl = RequestControl(httpx.HTTPTransport(retries=0))
    http: httpx.Client = httpx.Client(transport=request_control, follow_redirects=True)
    acquisition: AcquisitionService = _acquisition_service(
        context, http, request_control, managed_torrents=managed_torrents
    )
    service: AppService = AppService(
        workspace_root=context.workspace_root,
        settings=context.settings,
        user_settings=context.user_settings,
        inspector=WorkspaceInspector(DefaultMediaProbe()),
        prepare_workspace=_prepare_workspace_binaries,
        handler_factory=ProductionHandlerFactory(
            lambda: service.current_settings(),  # noqa: PLW0108 - defers the lookup until the service exists
        ),
        acquisition=acquisition,
        mal_list=_mal_list(context, http, request_control),
    )
    return service


def _mal_list(context: AppContext, http: httpx.Client, request_control: RequestControl) -> MalList:
    """Wire the MyAnimeList list, which reads no file and sends nothing until the resident starts it."""
    from anishift.application.mal_list import MalList, MalListStore  # noqa: PLC0415
    from anishift.paths import mal_dir  # noqa: PLC0415
    from anishift.services.mal import MalClient, MalConnection, MalSession, MalTokenStore  # noqa: PLC0415

    session: MalSession = MalSession(
        MalConnection(http, request_control), context.settings.mal_client_id, MalTokenStore(mal_dir() / "token.bin")
    )
    return MalList(MalClient(session), session, MalListStore(mal_dir()))


def _acquisition_service(
    context: AppContext, http: httpx.Client, request_control: RequestControl, *, managed_torrents: bool = False
) -> AcquisitionService:
    """Wire the public release index and the local torrent client from the environment settings."""
    from anishift.application.acquisition import AcquisitionService, TorrentClient  # noqa: PLC0415
    from anishift.application.episode_search import EpisodeSearch  # noqa: PLC0415
    from anishift.paths import saved_catalog_dir, torrent_profile_dir  # noqa: PLC0415
    from anishift.platform.qbittorrent_process import ManagedQBittorrent  # noqa: PLC0415
    from anishift.services.catalog import (  # noqa: PLC0415
        AniZipCatalog,
        ArmCatalog,
        KitsuCatalog,
        SavedAniListCatalog,
        TvMazeCatalog,
    )
    from anishift.services.torrents import (  # noqa: PLC0415
        QBittorrentClient,
        TorrentioSource,
        parse_release_name,
        search_releases,
    )
    from anishift.services.torrents.categories import SEARCH_CATEGORIES  # noqa: PLC0415
    from anishift.services.torrents.knaben import KnabenSource  # noqa: PLC0415
    from anishift.services.torrents.nekobt import NekoBTSource  # noqa: PLC0415
    from anishift.services.torrents.tsukihime import TsukiHimeSource  # noqa: PLC0415

    class NyaaSource:
        """Public nyaa.si index queried through the shared HTTP client."""

        def search(self, query: str, *, categories: Sequence[str] = SEARCH_CATEGORIES) -> tuple[Release, ...]:
            """Return the anime releases matching *query* in *categories*."""
            return search_releases(query, http=http, categories=categories)

    external: QBittorrentClient = QBittorrentClient(
        context.settings.qbittorrent_url,
        username=context.settings.qbittorrent_username,
        password=context.settings.qbittorrent_password,
        http=http,
    )
    managed: ManagedQBittorrent | None = (
        ManagedQBittorrent(torrent_profile_dir(), http=http, previous=external) if managed_torrents else None
    )
    client: TorrentClient = managed if managed is not None else external
    nyaa: NyaaSource = NyaaSource()
    torrentio: TorrentioSource = TorrentioSource(http)
    anilist: SavedAniListCatalog = SavedAniListCatalog(http, saved_catalog_dir())
    anizip: AniZipCatalog = AniZipCatalog(http)
    return AcquisitionService(
        source=nyaa,
        client=client,
        workspace_root=context.workspace_root,
        parse_name=parse_release_name,
        title_catalog=anilist,
        saved_schedule=anilist.saved_schedule,
        request_control=request_control,
        torrent_management=managed,
        episode_catalog=anizip,
        id_catalog=ArmCatalog(http),
        anidb_catalog=anizip,
        kitsu_catalog=KitsuCatalog(http),
        episode_titles=TvMazeCatalog(http),
        stream_source=torrentio,
        episode_search=EpisodeSearch(
            torrentio=torrentio,
            nyaa=nyaa,
            knaben=KnabenSource(http),
            nekobt=NekoBTSource(http),
            tsukihime=TsukiHimeSource(http),
            request_control=request_control,
            pack_name=lambda name: parse_release_name(name).is_pack,
        ),
    )


def _narrates_text(group: SourceGroup) -> bool:
    """Whether the place of *group* may read a document aloud, which needs FFmpeg like any recording."""
    from anishift.application.artifacts import ArtifactKind  # noqa: PLC0415
    from anishift.application.workflows import WorkflowTarget  # noqa: PLC0415

    target: WorkflowTarget | None = group.route.target
    if target in {WorkflowTarget.AUDIOBOOK, WorkflowTarget.COVER}:
        return True
    return target is WorkflowTarget.VIDEO and any(
        artifact.kind is ArtifactKind.STANDALONE_TEXT for artifact in group.artifacts
    )


def _prepare_workspace_binaries(discovery: DiscoveryResult, cancel: CancellationToken) -> None:
    """Prepare media tools before probing without opening another renderer."""
    from anishift.application.artifacts import ArtifactKind  # noqa: PLC0415
    from anishift.errors import ErrorContext, ExecutionError  # noqa: PLC0415
    from anishift.platform.binaries import Binary, BinaryNotFoundError  # noqa: PLC0415
    from anishift.setup.installer import InstallerError, ensure_binary  # noqa: PLC0415

    kinds: set[ArtifactKind] = {artifact.kind for group in discovery.groups for artifact in group.artifacts}
    binaries: list[Binary] = []
    if ArtifactKind.VIDEO_MKV in kinds:
        binaries.extend((Binary.MKVMERGE, Binary.MKVEXTRACT))
    if kinds.intersection(
        {
            ArtifactKind.VIDEO_MKV,
            ArtifactKind.VIDEO_MP4,
            ArtifactKind.NARRATION_AUDIO,
            ArtifactKind.SOURCE_AUDIO,
        }
    ) or any(_narrates_text(group) for group in discovery.groups):
        binaries.extend((Binary.FFMPEG, Binary.FFPROBE))
    for binary in binaries:
        cancel.raise_if_cancelled()
        logger.debug("Preparing workspace media tool", binary=binary.value)
        try:
            ensure_binary(binary, show_progress=False, cancel=cancel.is_cancelled)
        except (InstallerError, BinaryNotFoundError) as error:
            raise ExecutionError(
                context=ErrorContext(
                    code=error.context.code,
                    message=f"External tool preparation failed: {binary.value}",
                    suggestion="Check the connection and disk access, then retry or run `anishift setup`.",
                ),
            ) from error
    cancel.raise_if_cancelled()


def production_service(*, managed_torrents: bool = False) -> AppService:
    """Compose the one application facade every production entry point runs on."""
    return create_app_service(bootstrap(), managed_torrents=managed_torrents)
