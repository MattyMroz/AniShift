# AniShift

[Polski](README.pl.md)

Terminal-based Polish voice-over pipeline for anime.

AniShift finds and downloads anime episodes, then turns MKV sources into Polish subtitles or a
Polish lector track: subtitle extraction, translation, TTS, audio processing and final media
composition. Completed sources and products collect in the flat `workspace/ready/` directory.
Regeneration runs there without moving files back. Temporary run data stays in `workspace/tmp/`.

AniShift currently supports Windows only.

## Quick start

```bash
uv sync                                   # Python dependencies
uv run anishift setup                     # MKVToolNix and FFmpeg into external/bin/
uv run anishift doctor                    # everything green? then:
uv run anishift                           # the interactive interface
```

API keys go into `.env` (see "Configuration"); `doctor` lists which engines have one.
Opening the interface starts or connects to one background resident. Optionally run
`uv run anishift autostart enable` to start the resident after every logon.

If the shell still has another project's virtual environment active, start with
`uv run --no-active anishift`. This selects AniShift's `.venv` and silences the
mismatch warning. See the
[uv project environment documentation](https://docs.astral.sh/uv/concepts/projects/config/#project-environment-path).

## The interface

Running `anishift` without a subcommand opens Home with four items:

- **Panel** — the main window with five tabs: Anime, Lista, Subskrypcje, Przetwarzanie and Biblioteka. Lista shows
  your MyAnimeList lists of anime and manga (sign in under Ustawienia → Połączenia); `anishift list` reads and changes
  them from the command line.
- **Ręczny** — choose sources, output and per-run overrides before execution.
- **Ustawienia** — edit preferences, engines, models, download sources and connections.
- **Wyjście** — close the interface; accepted work continues in the resident.

Home shows an animated pixel-art slime on terminals with SIXEL support; other terminals
use a text fallback. The interface uses one Prompt Toolkit renderer.

In Panel, switch tabs with Left/Right, Tab/Shift+Tab or a click. **O** turns the automation
on or off from any tab, **L** shows the latest log entries live, **?** lists the keys of the
current screen and **Esc** goes back.
Panel opens on Subskrypcje.

### Anime: search and download

Type a title the way you would say it, for example `frieren` or `solo leveling`. AniList
turns it into a series, you pick the entry (season, film, special) and get its episodes
with titles and air dates. For each episode AniShift searches Torrentio, Nyaa, Knaben,
nekoBT and TsukiHime, merges the results and ranks the releases with **Jakość** (quality)
and **Pewność** (confidence that the release is this episode).

In the episode list:

- **Space** ticks an episode, **A** ticks all, **Z** asks for a range;
- **D** downloads the ticked episodes, or the highlighted one;
- **I** (or Enter) opens the release list for the episode, where **D** downloads a chosen release;
- **P** downloads an episode again;
- **S** subscribes to the series;
- **B** switches the Blu-ray preference, in the episode list and in the release list: while its
  footer hint is highlighted, Blu-ray and remux releases lead the release list and are what **D**
  downloads; subscriptions are not affected;
- Enter on a ready episode plays it.

Release rows are ranked so that releases with Polish subtitles come first. Blu-ray rows show
`BD` beside the resolution in the **Obraz** column. Subscriptions
wait for Polish subtitles (2 hours by default, configurable in Ustawienia › Pobieranie)
before taking the best other release; a manual **D** downloads at once. Each source can be
switched off in the same place.

**↓** in the empty search field opens the season view: every anime of one season from AniList, with its cover. It
starts with the running season, or with the next one in the three weeks before it begins. There:

- **←→**, or a click on a season name, moves to the previous or the next season;
- **T** opens the trailer from YouTube in your browser;
- **S** subscribes to the title, **N** opens its MyAnimeList form and **Enter** its episodes; **Esc** comes back to the
  same title;
- **F** switches between TV, every format and films, **G** the order: popularity, start date or title;
- **R** asks AniList again; otherwise the panel asks for one season at most once an hour;
- **W** chooses the columns of the season, as on the Lista tab;
- **Esc** returns to the search field, and **/** lets you type there at once.

Downloads go through AniShift's own verified qBittorrent in `external/bin/qbittorrent/`.
Its profile, credentials and history live in `config/qbittorrent/`, separate from your
personal installation, and it picks its own free Web UI port. Downloads run concurrently;
completed jobs stop seeding and release their files before processing.

```bash
uv run anishift qbit setup    # optional: prepare the private client before the first download
uv run anishift qbit status   # inspect readiness without starting the client
```

### Subscriptions

**S** in the episode list opens a subscription draft; already aired episodes are ticked and
download right away, later ones download after they air. The **Subskrypcje** tab lists
subscriptions:

- **Enter** opens the season's episodes, where **T** downloads a waiting episode now;
- **D** adds a new subscription through the Anime search;
- **W** pauses or resumes, **R** checks now;
- **Del** removes, **Ctrl+Z** restores the last removed one.

A subscription closes itself when the season has finished and every episode is in place.
Subscriptions are stored in the resident state, `config/watch/state.json`.

```bash
uv run anishift subs list        # subscriptions, next episode, last check
uv run anishift subs check ID    # check one subscription now
uv run anishift subs remove ID   # remove one subscription
```

### Lista: your MyAnimeList list

The tab shows your anime with the MyAnimeList mean, your score, episodes, season and type. Every change is visible at
once and reaches MyAnimeList by itself, also after a break without a network. **G** switches to manga, manhwa and light
novels, where the same keys count chapters and the form also has volumes; the tab opens on anime again with the next
panel.

- **+** and **−** change the watched episodes by one. The last episode sets Obejrzane (completed), and **+** on a planned,
  on-hold or dropped title sets Oglądam (watching).
- **1**–**9** set the score and **0** sets 10. **C** sets Obejrzane with the full number of episodes.
- **Enter** opens the status, score and episodes in a form with every choice in sight; the arrows, the digits and the
  mouse change it. Leaving the form saves what it shows, with **Esc** as well as **Enter**, as one change that **Ctrl+Z**
  takes back. When MyAnimeList changed the title in the meantime, the form shows the new values and asks first.
  **Backspace** clears the score.
- **Space** marks a title and **A** all shown ones, so one key changes them together. A change of more than 20 titles,
  also taking it back, asks for a second press. A key held down never answers such a question by itself.
- **N** searches MyAnimeList; **Enter** on a found title opens the form that adds it. **Esc** in a form you did not
  change adds nothing.
- **Del** pressed twice removes a title from the list together with its dates and notes on MyAnimeList.
- **Ctrl+Z** takes back the last change made here, then the earlier ones until the panel closes. Held down it takes back
  only one. It leaves a title that you changed elsewhere since, and a completed title always returns with its full
  number, because MyAnimeList stores no other one there.
- A title you changed on your phone in the meantime keeps the state from the phone: **+** never lowers its number, and
  **−**, **Ctrl+Z** and a newly added title give way to it. The panel says so. A score, **C** and the numbers from the
  form replace an older change.
- **D** opens the episodes of the title in the Anime tab with the next three you do not have yet marked; **D** there
  downloads them. **S** opens the choice that adds a subscription. **Esc** comes back to the same title.
- **F** switches the status, **T** the order, **/** searches your list and **R** reads it from MyAnimeList again.
- **W** chooses the columns: **Space** or a click shows or hides one, **←→** moves it, **R** brings the initial ones back
  and **Esc** saves. Anime, manga and the season view each keep their own choice. Studio, genres, dates of airing and the
  day of the last change wait there switched off. In a narrow window columns go from the end, and their values stand
  under the table.

Titles with a later episode downloaded than watched stand on top, also after its file is deleted. A downloaded title that
is not on your list stands above them with dashes:
**+** or **Enter** adds it and **Del** hides it. **E** on an episode in Biblioteka or in the episodes of a subscription
marks it as watched on MyAnimeList. It never lowers the number, adds a title outside the list, and **Ctrl+Z** in Lista
takes it back. Downloading or deleting a file never changes the list by itself.

A changed title keeps its place until you switch the filter or the order, search or open the tab again.

The search results in Anime show your score and watched episodes beside every season that is on your list. **N** there
opens the same form for the title under the cursor, also for one that is not on your list, and leaving it comes back to
the same results. It works in the list of episodes too, for the title they belong to. **Ctrl+Z** there takes back what
you changed with **N**.

### Processing and the library

**Przetwarzanie** shows ordered, downloading, waiting, failed and processed episodes: **W** pauses
or resumes a transfer and **H** opens the history. **Del** works on every row, at once and without
confirmation: it cancels the download or processing and moves files already on disk to the Recycle
Bin. An episode that was ready before the cancellation stays, and the panel says so. **P** retries
a failed download or processing. **Space** marks a row and **A** marks all of them for one **Del**
or **P**. **Ctrl+Z** takes back the last Del made in this tab: it restores the files and orders the
cancelled episodes again, or says why it cannot. A subscription does not download a cancelled
episode again until you order it.

`workspace/` may hold one subfolder per series. Discovery reads the root and every subfolder
except the managed `tmp/` directory and hidden directories. With the automation on,
stable inputs enter the same scheduler used by Ręczny; confirmed existing products are reused.
After successful processing, sources and products move to `ready/` without rewriting their
contents on the same volume. Name collisions keep both episodes. An episode downloaded from
Anime or a subscription is named `<series> - SxxEyy - <episode title>` (for example
`Blue Box - S02E07 - I Need to Tell You Something.mkv`) with the English AniList title of the
series, and every product of the episode shares that name; a film keeps the series title alone.
Files put into `workspace/` by hand keep their own names.

In **Biblioteka**, Enter opens the result, **F** shows it in Explorer and **Del** moves the
whole set, a whole title or the marked episodes to the Recycle Bin without confirmation.
When something stays, the panel says how much and why until you press a key other than Del;
without an open panel a notification says how much.
**Ctrl+Z** restores everything the last Del of this tab removed, also after a resident restart; each
further Ctrl+Z restores the previous Del made while the resident runs. A deletion whose files are
no longer in the Recycle Bin is skipped. It never overwrites an occupied destination.

The resident state in `config/watch/state.json` is versioned (schema 5). A build reads
older schemas and migrates them, but an older build refuses a newer state, so do not run
an older AniShift on a state a newer one has written.

After an interruption the resident verifies saved work and resumes safe unfinished operations.
An unconfirmed remote operation or an exhausted retry budget stays visible for manual recovery.
Existing products stay available while a replacement is being prepared.

## Resident and autostart

```bash
uv run anishift autostart enable    # register the logon task and start the resident now
uv run anishift autostart disable   # remove the task and stop the resident
uv run anishift autostart status    # enabled | disabled | missing
uv run anishift watch               # run the resident in this terminal instead
uv run anishift watch status        # running (pid N) | stopped
uv run anishift watch stop          # stop the resident
```

The resident runs without console windows and has a tray icon that opens AniShift.

## Technical commands

```bash
uv run anishift run --preset ID   # run one stored preset without interaction
uv run anishift doctor            # inspect tools, credentials, workspace, encoding, watch, autostart
uv run anishift setup [--force]   # download and verify tools in external/bin/
```

Before inspecting media, AniShift prepares missing MKVToolNix and FFmpeg from the verified
manifest (SHA256). TXT-only workspaces do not trigger these downloads.

Non-interactive runs use the resident and exit with `0` for full success, `1` when
refused before start, `3` for a failed or partial run, and `4` when cancelled.
User-facing errors stay concise; developer diagnostics go to the structured log.

## Configuration

Ustawienia saves each supported value immediately. Configuration files remain available
for advanced or initial setup:

| File | Contents |
|---|---|
| `config/presets.json` | Presets for `run --preset` and the default preset |
| `config/settings.json` | Workflow, engine and download preferences |
| `.env` | API keys and tokens |

Translation uses Google by default; LLM translation is chosen in Ustawienia, where the
provider and model are picked (Gemini by default). Each provider reads its own key from
`.env`. Palantir Foundry is one of the providers; its model list is built into
`anishift/services/llm/engines/palantir/constants.py` and its token is read from
`ANISHIFT_PALANTIR_TOKEN`, or from `FOUNDRY_API_TOKEN` when the prefixed value is absent.
Secrets are never displayed; diagnostics only report whether one is configured.

Ustawienia › Napisy › Plik czcionki dialogów chooses the font for the lines the narrator
reads. AniShift draws them with it, attaches that file and its variants from the same
folder to the MKV and burns MP4 subtitles with them. A sign keeps its release font when the
MKV carries that font with all Polish letters and it is of another kind: with serifs or drawn
by hand; other signs and songs take the dialogue font.

Ustawienia > Napisy > Lektor a napisy ekranowe decides whether the narrator also reads
on-screen signs in the pauses between lines: never, when they matter and fit (default), or
whenever they fit. Spoken lines keep their exact places either way. Songs, subtitle credits
and comic captions of one or two words in capitals are never read.

## Requirements

- Windows and Python 3.15+
- MKVToolNix and FFmpeg in `external/bin/`, installed on demand or by `anishift setup`
- qBittorrent is prepared privately on demand; a personal installation is not required
- API credentials required by the selected translation or TTS engines
- Google Chrome for the ElevenReader narrator, with the ElevenReader account signed in once through
  Ustawienia › Lektor › Zaloguj (otwórz okno Chrome)
- Optional Windows SAPI voices must be installed separately with a valid license
  and be available to the Python process architecture. AniShift does not install
  or activate commercial voices; an expired voice can display its own vendor dialog.

## Data sources

Episode titles also come from [TVmaze](https://www.tvmaze.com) (CC BY-SA).

## Documentation

See the [documentation map](docs/README.md) for the current work, the ideas file and
historical implementation records.
