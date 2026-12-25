# config/

Preferences and hand-written runtime files live here, not in `workspace/`.

This directory holds every hand-editable runtime file AniShift keeps next to
the code:

- `settings.json` stores workflow and engine preferences;
- `presets.json` stores reusable run presets and the default preset;
- `watch/` stores resident control state, including subscriptions in
  `watch/state.json`, and its local endpoint credentials. `watch/recognition.json`
  caches the AniList entry found (or not found) for each hand-added Library title;
  deleting it only makes the resident search those titles again. `watch/catalog/` keeps the last raw AniList
  answers about the entries AniShift itself read, `franchise-<anilist_id>.json` and `schedule-<anilist_id>.json`,
  at most 256 of each kind. They are used only while AniList fails; deleting them loses no state, but an outage
  then stops subscription checks until AniList answers again;
- `qbittorrent/` stores the resident's private client profile, process
  receipt and credentials. The executable is in `external/bin/qbittorrent/`;
- `elevenreader/` stores the ElevenReader browser profile in `chrome-profile/`
  (the signed-in session, restricted to the current account), while recording copies of that profile for the
  extra recording browsers in `tmp/<n>/` (deleted when recording ends), and the last
  session check in `session.json` (`signed_in`, `checked_at` and the account cleanup still owed:
  `restore` with the previous voice and speed, `delete_document`; never a read id or token).
- `covers/` caches the AniList cover images of Library and subscription titles,
  one `<anilist_id>.jpg` per entry, written by the resident and shown in the panel.
  Deleting a file only makes the resident download it again. `covers/sixel/` keeps the panel's encoded SIXEL
  payloads of those images, one per cover, cell size and encoding version; deleting them only makes the panel
  encode them again. The resident deletes the cover of a title no longer in the Library, processing,
  subscriptions or this session's search results, and payloads without their cover or of an older encoding.
- `mal/` belongs to the MyAnimeList list and is restricted to the current account. `token.bin` holds the sign-in,
  encrypted for the current Windows account. `list.json` is a copy of both lists; deleting it only makes the
  resident read them again. `queue.json` holds the changes MyAnimeList has not confirmed yet and up to 20 notices the
  panel has not shown yet; deleting it loses those changes. A damaged queue is renamed to
  `queue-damaged-<number>.json`, never overwritten. `ids.json` holds the AniList and MyAnimeList numbers of the
  downloaded and followed titles, the data of downloaded titles outside the list and the titles hidden from the Lista
  tab; deleting it makes the resident ask for the numbers again and brings the hidden titles back.
  `anishift list logout` removes the sign-in, the copy, the queue and the numbers.
- `mal-covers/` caches the MyAnimeList cover images of the titles shown in the Lista tab, apart from `covers/`
  because MyAnimeList and AniList numbers overlap. `mal-manga-covers/` does the same for manga, whose numbers overlap
  with those of the anime. The panel fetches the covers of the whole list ahead and keeps each folder under
  320 MB, oldest first.
- `season-covers/` caches the AniList cover images of the seasons shown in the Anime tab, apart from `covers/`
  because the resident deletes there every cover outside its own titles. The panel fetches a whole season ahead and
  keeps the folder under 320 MB, oldest first; deleting it only makes the panel download the covers again.

`ANISHIFT_CONFIG_DIR` replaces this directory entirely, so a test or a second
account can keep its own preferences and watch state elsewhere.

`watch/runs/` holds processing checkpoints and `watch/relocations/` holds unfinished
moves into `workspace/ready/`. These contain state, never media.
Shared locations are defined in `anishift/paths.py`; resolving a path does not create it.
Durable products are published beside their source and collect in `workspace/ready/`, never here.
Per-machine files are gitignored; only this README is tracked.
The Palantir model catalog comes from the built-in list in
`anishift/services/llm/engines/palantir/constants.py`.

The private torrent profile is restricted to the current account. Its first
creation imports only speed and connection-count preferences from an existing
personal qBittorrent profile. It does not import torrents, history, credentials,
ports or media paths. Downloads run concurrently; completed torrents stop
seeding, and only a proven, idle private process is shut down. The personal
client is not stopped or reconfigured.

## LLM translation prompts

Translation prompts are versioned application resources under
`anishift/services/translation/engines/llm/prompts/`, not runtime config.
The fixed files are `system.md`, `translation.md` and `retry.md`; selectable
styles are immediate `styles/*.md` files.

`settings.json` stores only the selected style name in
`llm_translation_style`. To add a style, add and ship another UTF-8 Markdown
file in the module's `styles/` directory. Missing, empty or invalid packaged
resources are configuration errors.
