# catalog

Granica katalogu tytułów: rozpoznanie anime po ludzkim haśle i numeracja sezonów z AniList.
Domena bez rejestru silników — zwykłe moduły. Nie szuka wydań, nie wybiera folderu i nie tłumaczy
statusu na polski; te decyzje należą do warstwy aplikacyjnej.

## Pliki

- `types.py` — `TitleCandidate` (frozen, slots) z `aliases()`, `TitleStatus`; wyświetlany tytuł wpisu daje jedno `application.entry_title`
- `errors.py` — `TitleCatalogError` (transient)
- `anilist.py` — `AniListCatalog`: title search, prequels, airing schedules, full franchise graphs, the batched
  `library_graph` of many entries, `cover_urls` (`coverImage.extraLarge`, 50 IDs per request) and `cover`
  (only `https://s4.anilist.co`, no redirects, at most `MAX_COVER_BYTES`)
- `season.py` — `read_season` behind `AniListCatalog.season_titles`: every non-adult anime of one `BroadcastSeason` as
  `SeasonTitle`, fifty per page, at most `MAX_SEASON_PAGES`. A failed or malformed page fails the whole season, so a
  part never passes for all of it; `AcquisitionService.season_titles` keeps seasons in memory only, never on disk.
  `start_month` keeps the month of a start whose day AniList does not know yet, because `candidate.start` is then `None`
- `saved.py` trzyma ostatnie surowe odpowiedzi AniList, a `outage.py` (`SavedAniListCatalog`) używa ich tylko po nieudanym
  żądaniu i przez `OUTAGE_PAUSE_S` po nim; kopię czyta ten sam parser co odpowiedź na żywo, a wynik z kopii ma `as_of`
- `covers.py` — `store_cover` (Pillow verify, RGB JPEG, temporary file and replace), `stored_covers` and `prune_covers`;
  file names come only from `paths.cover_name(anilist_id)` and `paths.cover_payload_name`
- `anizip.py` — `AniZipCatalog.mapping`, `mapping_by_anidb` and `parse_mapping`: episode metadata with raw identity fields
- `arm.py` — `ArmCatalog.ids`: AniDB ID and `thetvdb-season` from arm-server (404 → both `None`)
- `kitsu.py` — `KitsuCatalog.kitsu_id`: one Kitsu anime confirmed by its own mappings, at most two requests,
  any next page or ambiguity → `None`
- `tvmaze.py` — `TvMazeCatalog.episode_titles`: English titles of regular episodes keyed by `(season, number)`,
  series found only by `tvdbShowId` (lookup 404 → `{}`)

## Inwarianty

- `httpx.Client` jest wstrzykiwany przez wywołującego; moduł go nie tworzy i nie zamyka.
- Status ≠ 200 (429 też), błąd transportu i ciało bez `data.Page.media` kończą się `TitleCatalogError`
  z kodem `TITLE_CATALOG_FAILED`; węzeł bez `id` lub bez `romaji` jest pomijany.
- Pusty wynik to jedna ponowna próba ze słowami uciętymi do `max(3, int(len * 0.6))` znaków —
  tylko gdy któreś słowo faktycznie się skraca. Nigdy dwie próby.
- `aliases()` zwraca wyłącznie nazwy zapisane alfabetem łacińskim (romaji, angielska, synonimy),
  casefold-unikalne, w kolejności AniList; `native` jest tylko do wyświetlania.
- `episode_offset` jest leniwy (osobne zapytania), liczy tylko formaty `TV`/`TV_SHORT`/`ONA`,
  ignoruje cykle, traktuje nieznane `episodes` jako 0 i zatrzymuje się po `MAX_PREQUEL_HOPS` wpisach.
- `franchise` expands a depth-three graph in at most four requests, retaining nodes outside the
  displayed entries. `FranchiseGraph` and raw `AniZipMapping` stay inside the service; IPC carries
  projections. Identity input is built in `application/episode_selection.py`, without H1 evidence.
- ani.zip 404 means an absent mapping; transport, status and malformed data failures use
  `EPISODE_CATALOG_FAILED`. Preserve raw episode order and fields, including `S…`; these feed H1.
  Do not normalize them to fix identity errors: follow `application/AGENTS.md` regression rules.
- TVmaze: the placeholder `Episode N`, an empty name and a `(season, number)` pair listed twice give no title;
  transport, status and malformed data failures use `EPISODE_CATALOG_FAILED`. Titles are never written to
  `AniZipMapping`, `raw_episodes` or disk; the repo keeps only a trimmed CC BY-SA recording (see the fixture manifest).
- Logs contain counts, operation and timing, never search text or response bodies.

## Testy

```bash
uv run pytest tests/services/catalog -v
```
