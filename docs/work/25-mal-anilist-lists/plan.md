---
kind: plan
status: draft
baseline: origin/main 70e90d31
created: 2026-12-01
---

# Plan: listy MyAnimeList i AniList w AniShift

Kontrakt rezultatu: [specification.md](specification.md) (wymagania W-, inwarianty I-, decyzje D-). Fakty o API:
[research/api-and-sync.md](research/api-and-sync.md). Plan zakłada rekomendowane warianty decyzji D-01–D-09 i
ustalenia T-1–T-4; inna odpowiedź właściciela zmienia etapy wskazane w sekcji „Zależność od decyzji”. Przegląd
krytyczny i rozstrzygnięcie jego znalezisk: [reviews/round-1.md](reviews/round-1.md).

## Cel

Właściciel prowadzi listy anime, mangi i manhwy w zakładce Lista; każda zmiana trafia na MAL i AniList, obejrzany
odcinek oznacza z Biblioteki, a zakładka Anime przegląda sezony i szczegóły tytułów.

## Rezultat użytkownika

- W Ustawieniach loguje się do MAL i AniList.
- W zakładce Lista widzi całą listę w stylu swojej listy MAL, filtruje ją, szuka i zmienia wpisy klawiszem albo
  myszą; zmiana pojawia się na obu stronach.
- W Bibliotece oznacza odcinek jako obejrzany; postęp zmienia się na obu listach.
- Z Listy zakłada subskrypcję od następnego odcinka do obejrzenia.
- W zakładce Anime przegląda sezon, otwiera szczegóły tytułu z obsadą, trailerem i powiązaniami, dodaje tytuł do listy.

## Warunki końcowe

- [ ] etapy 0–6 zamknięte bramkami i przyjęte przez właściciela na jego rezydencie;
- [ ] warunki sukcesu K-1–K-10 specyfikacji spełnione;
- [ ] bramki jakości z root `AGENTS.md` zielone po każdym etapie;
- [ ] `AGENTS.md` dotkniętych obszarów i `config/README.md` opisują nowe pliki i katalogi.

## Nie-cel

Pobieranie i czytanie mangi, MangaShift, funkcje społecznościowe, inne serwisy list, automatyczne oznaczanie z
odtwarzacza (specyfikacja: „Poza zakresem” i „Odłożone”).

## Authority i baseline

- Wymagania: `specification.md` (wersja z 2026-12-01).
- Reguły repozytorium: root `AGENTS.md`, `anishift/AGENTS.md`, `anishift/application/AGENTS.md`,
  `anishift/cli/AGENTS.md`, `anishift/services/catalog/AGENTS.md`, `anishift/config/AGENTS.md`.
- Stan aktualny: `origin/main` @ `70e90d31`; kod list nie istnieje.
- Znane wcześniejsze failures: brak zapisanych w tym obszarze; etap 0 uruchamia bramki na baseline i zapisuje wynik.

## Stan aktualny

### Obecne zachowanie

- Panel ma cztery zakładki z jednym słownikiem klawiszy (`cli/interactive/actions.py`, `state.py` `_TABS`, test
  `tests/cli/test_panel_keys.py`).
- Katalog AniList pyta anonimowo. `RequestControl` (`services/http_requests.py`) rozstawia zapytania AniList co 1 s
  (do 60/min) i po 429 wstrzymuje całego dostawcę; budżetu minutowego ani priorytetów nie ma.
- Owner rezydenta (`application/automation.py`, `AutomationOwner._dispatch`) rozdziela polecenia po `kind`; receipt
  rodzajów z `_MUTATING_KINDS` trzyma w `WatchState` (`_receipt`); pracę poza swoim wątkiem rozlicza w `_drained`
  (`_SLOW_KINDS`). Jest jedynym autorem `config/watch/state.json`.
- Okładki pobiera owner do `config/covers/` dla `_cover_entries`, panel koduje SIXEL w tle i rysuje w slocie obok
  tabeli (`anime_view._layout`).
- Ustawienia mają logowanie ElevenReadera w osobnym wątku (`cli/interactive/settings.py`, `_start_sign_in`).

### Gap

Brak kont, klientów list, kopii roboczej, kolejki, synchronizacji, zakładki Lista, spisu sezonu i szczegółów tytułu.

### Istniejące rozwiązania do reuse

- `services/catalog/anilist.py` (`AniListCatalog`): dopisać zapytania sezonu, szczegółów i `idMal_in`; nie tworzyć
  drugiego klienta katalogu.
- `services/http_requests.py` (`RequestControl`): transport, rozstaw zapytań, przerwa dostawcy po 429 i
  `Retry-After`. Czego nie ma: budżetu minutowego z priorytetem (dziś AniList i Nyaa są tylko rozstawione co
  `REMOTE_INTERVAL_S = 1.0`, czyli do 60/min, a przerwa po 429 obejmuje całego dostawcę `anilist`), rozstawu dla MAL
  i przerwy po 403 „DoS detected”. To mały nowy mechanizm w etapie 1, z testem.
- `platform/private_dir.py`: katalog `config/lists/` zawężony do konta.
- `utils/safe_fs.safe_replace`: zapis atomowy pliku stanu list (`.tmp` + replace).
- `utils/secrets.py`: redaguje klucze z fragmentami `token`, `password`, `api_key`; Client ID, kod i weryfikator PKCE
  wymagają jawnej redakcji (S-6).
- `paths.cover_name`, `services/catalog/covers.py` (`store_cover`, `prune_covers`), `cli/interactive/covers.py`,
  `anime_view._layout`: cache, sprzątanie i slot okładki; okładki Listy z MAL dostają własne nazwy plików obok
  okładek AniList.
- `cli/interactive/text_input.py`: pole `/`, pole Client ID i wklejany token (maskowanie).
- `config/env_file.py`: zapis Client ID do `.env`.
- `subscription_texts.subscription_draft` i istniejąca ścieżka `subscription_add` + partia D: subskrypcja z Listy.
- `state_library.py` poziom odcinków: klawisz „obejrzane”.
- `state_texts.STATES`: słowa i style stanów Listy.

## Zakres

### In scope

Wszystko z sekcji „Zakres” specyfikacji, w etapach 0–6.

### Out of scope

Sekcje „Poza zakresem” i „Odłożone” specyfikacji.

### Forbidden

- Sekcja „Zakazane” specyfikacji (Z-1–Z-6).
- Zmiana `WATCH_STATE_SCHEMA_VERSION` i pól `WatchState` dla list: stan list ma własny plik i wersję.
- Zmiana logiki subskrypcji (`subscription_targets.py`, `subscription_choice.py`) poza wywołaniem istniejącego
  szkicu i `subscription_add`.
- Zmiana wyglądu wspólnych elementów panelu (paleta, ramka, stopka, slot okładki) poza dopisaniem zakładki.
- Testy na prawdziwych serwisach w CI; nagrania odpowiedzi z danymi konta właściciela w repozytorium.
- Zapis na MAL w pierwszej synchronizacji i po ponownym włączeniu AniList (W-10, W-11a).
- Zapis na MAL przed rozstrzygnięciem D-03 i, przy D-03 A, przed korektą liczników.

### Deferred

Tryb automatyczny oznaczania, szczegóły mangi (W-51, K), połączenie z MangaShift, znacznik subskrypcji w Liście
(W-44), jeśli nie zmieści się w etapie 5.

### Dozwolone decyzje lokalne

- Nazwy prywatnych funkcji, podział na pliki wewnątrz zaplanowanych modułów.
- Litery klawiszy Listy, o ile nie kolidują z `EVERYWHERE` i `PANEL_ACTIONS` w `actions.py` i przechodzi
  `test_panel_keys.py`; właściciel ocenia je na checkpoincie.
- Kolejność chowania kolumn na wąskim terminalu w granicach W-16.
- Budżet AniList dla list w przedziale 10–20 zapytań na minutę.
- Liczba receipt list trzymanych w stanie (co najmniej tyle, ile poleceń panel może ponowić w jednej sesji).

### Zatrzymaj się i wróć po decyzję, gdy

- etap 0 obali założenie, na którym stoi etap 1 (pola listy MAL, zachowanie `SaveMediaListEntry`, redirect MAL);
- AniList albo MAL odmówi dostępu klientowi (403 z komunikatem o wyłączeniu, odebrany Client ID);
- trzeba zmienić `WatchState`, logikę subskrypcji albo dodać zależność;
- ramka IPC nie mieści snapshotu Listy także po stronicowaniu;
- reguła konfliktu albo usunięć okaże się w testach z danymi właściciela niewystarczająca.

## Kontekst do przeczytania

Dla każdego wykonawcy etapu, w tej kolejności:

1. `docs/work/25-mal-anilist-lists/specification.md` (full): kontrakt.
2. ten plan: sekcje „Target design” i swój etap.
3. `docs/work/25-mal-anilist-lists/research/api-and-sync.md` (sekcje 1–2 i 9): fakty o API.
4. root `AGENTS.md` i `AGENTS.md` obszarów, które etap zmienia.
5. `.agents/skills/coding/SKILL.md` i `references/python.md`, `comments-docstrings.md`, `testing.md`.

Warunkowo:

- etap 1: `anishift/platform/private_dir.py`, `anishift/services/http_requests.py`, `anishift/config/settings.py`,
  `anishift/bootstrap.py` (budowa `RequestControl`), `anishift/cli/watch.py` (budowa `AutomationOwner`),
  `cli/interactive/settings.py` (`_start_sign_in`, `_run_sign_in`), w `automation.py` tylko symbole `_dispatch`,
  `_SLOW_KINDS`, `_drained`, `_receipt`, `_MUTATING_KINDS`, `_cover_entries`, `_prune_covers`;
- etap 2: `cli/interactive/state.py` (`_TABS`, `_Tab`, render zakładek), `state_library.py`, `anime_view.py`
  (`_layout`, `shown_rows`), `docs/work/18-library-titles-covers/specification.md`;
- etap 5: `subscription_texts.py`, `anime.py` (`_open_draft`, ścieżka `subscription_add`), `cli/resident.py`,
  `application/library.py` (numeracja odcinków, `EpisodeAssignment`);
- etap 6: `cli/interactive/anime.py`, `anime_state.py` (`AnimeScreen`), `anime_view.py`.

## Impact scan

- Owner rezydenta: nowe rodzaje poleceń; ryzyko blokady wątku `anishift-owner` siecią i niedokończonego drain.
  Obowiązek: polecenia list idą do własnego wątku, owner tylko przekazuje; `_drained` czeka na bezczynny `ListOwner`.
- Limit AniList: synchronizacja konkuruje z wyszukiwaniem, subskrypcjami, rozpoznaniem i okładkami, a przerwa po 429
  obejmuje całego dostawcę. Obowiązek: budżet minutowy z priorytetem katalogu w `RequestControl`, test, że
  synchronizacja nie wywołuje przerwy i że wyszukiwanie przechodzi w jej trakcie.
- Okładki: `_cover_entries` i `prune_covers` znają dziś tylko ID AniList. Obowiązek: okładki Listy (MAL) mają własne
  nazwy i własny zbiór chronionych plików podawany przez `ListOwner`; regresja `test_library_series.py` i testów
  okładek.
- `.gitignore`: `config/` jest ignorowany podkatalogami wymienionymi z nazwy, `config/lists/` nie jest. Obowiązek:
  wpis w `.gitignore` w etapie 1 i kontrola `git check-ignore`.
- Panel: piąta zakładka zmienia numerację `_Tab`, klawisze, klik w nagłówek i stopkę. Obowiązek: `test_panel_keys.py`,
  `test_panel_frame.py`, testy myszy.
- Ustawienia: nowa sekcja. Obowiązek: istniejące testy ustawień.
- Biblioteka: nowy klawisz i znacznik. Obowiązek: `test_library_titles.py`, `test_library_actions.py`.
- Subskrypcje: tylko wywołanie istniejącego szkicu. Obowiązek: testy subskrypcji bez zmian.
- Logi: nowe zdarzenia. Obowiązek: redakcja sekretów i brak tytułów list w logu (test).
- Dane właściciela: nowy katalog `config/lists/`; `config/watch/state.json` bez zmian.

## Target design

### Odpowiedzialności i ownership

- `services/lists/` (nowa domena, zwykłe moduły, bez rejestru silników): klienci MAL i AniList dla list konta
  (logowanie, odczyt listy, zapis, usunięcie, statystyki konta). Nie zna kopii roboczej, kolejki ani panelu. Dostaje
  wstrzyknięty `httpx.Client` (inwariant katalogu).
- `services/catalog/anilist.py`: anonimowe zapytania katalogu, także sezon, szczegóły i `idMal_in`.
- `platform/dpapi.py`: szyfrowanie i odszyfrowanie bajtów kluczem bieżącego konta Windows (`CryptProtectData` przez
  `ctypes`, T-1).
- `application/lists.py` (czysty, bez I/O): model wpisu, mapowanie statusów i ocen, porównanie odczytów ze stanem
  znanym, plan synchronizacji, scalanie zmian w kolejce, reguły W-22–W-23, W-32–W-36, W-38–W-39.
- `application/list_store.py`: plik stanu list i plik danych wiersza w `config/lists/`, wersja schematu, zapis
  atomowy, odmowa przy złej wersji.
- `application/list_owner.py`: `ListOwner` w rezydencie, wątek `anishift-lists`; jedyny autor `config/lists/`;
  wykonuje polecenia z panelu, kolejkę i odświeżenie; trzyma receipt poleceń list w swoim stanie; publikuje
  snapshot Listy i zbiór okładek Listy do ochrony przed sprzątaniem. Używa protokołów usług list (typy pod
  `TYPE_CHECKING`, jak `acquisition.py`).
- `AutomationOwner`: dla rodzajów `_LIST_KINDS` nie szuka receipt w `WatchState` (rodzaje spoza `_MUTATING_KINDS`) i
  oddaje polecenie razem z obiektem odpowiedzi do kolejki `ListOwner`, który odpowiada ze swojego wątku. Wzorzec
  przekazania: `_SLOW_KINDS` (praca poza wątkiem ownera, rozliczana w `_drained`); `_drained` dodatkowo wymaga
  bezczynnego `ListOwner`. Tworzy go `cli/watch.py` obok `AutomationOwner`, z klientami złożonymi w `bootstrap.py`.
  `AutomationOwner` nie trzyma stanu list.
- Panel: `cli/interactive/state_list.py` (treść zakładki), sekcja kont w `settings.py`, klawisz w Bibliotece, tryby
  Anime. Rozmawia z rezydentem przez `ResidentSession`.

### Source of truth

- autorytatywny stan: listy w MAL i AniList (D-01 = A);
- stan pochodny: stan znany w każdym serwisie osobno, dane wiersza (z MAL), snapshot Listy w panelu;
- stan własny AniShift: kolejka zmian, receipt poleceń list, odpowiedniki ręczne, rozbieżności odłożone przez
  właściciela, konto obu serwisów, tokeny;
- mutacje: wyłącznie `ListOwner`;
- odczyt: panel przez snapshot z rewizją;
- lifecycle: stan żyje do wylogowania albo zmiany konta (W-7); pozycja kolejki do przyjęcia, trwałego odrzucenia
  albo anulowania (Ctrl+Z usunięcia).

### Przepływ danych

Sesja interaktywna: połączenie Panelu albo Ustawień z rezydentem, które wysłało polecenie `list_*` albo `accounts_*`,
aż do jego rozłączenia. `AutomationOwner` przekazuje `ListOwner` zdarzenia otwarcia i zamknięcia takiej sesji
(miejsce w `_bind_session` i obsłudze rozłączenia ustala etap 1). Odświeżenie, wysyłka i ponowienia biegną tylko w
czasie sesji interaktywnej (I-6).

```text
zmiana w panelu
  - względna: postęp +1 / −1, „obejrzane do odcinka N” (postęp = max(obecny, N))
  - bezwzględna: status, ocena, formularz, powtórka
-> ResidentSession.list_change(command_id, rodzaj, klucz wpisu, operacja)
-> AutomationOwner._dispatch -> kolejka ListOwner (wątek anishift-lists)
-> receipt z tym command_id istnieje: odpowiedź z receipt, nic więcej
-> ostatni pełny odczyt serwisu starszy niż 5 minut: odczyt tego jednego wpisu z każdego serwisu aktywnego
   (MAL GET /anime|manga/{id}?fields=my_list_status, AniList MediaList(userId, mediaId)); zmiana w serwisie od k_X
   aktualizuje k_X i widok, zanim operacja zostanie zastosowana
-> lists.apply: operacja względna liczona od świeżej wartości; wynik = wartość wpisu; pozycja kolejki dla KAŻDEGO
   serwisu aktywnego (scalona z poprzednią, changed_at = teraz); zmniejszenie postępu względem świeżej wartości
   przez operację bezwzględną: komunikat
-> list_store: JEDEN zapis atomowy pliku lists.json (kolejka + receipt), dopiero potem odpowiedź do panelu
-> snapshot z nową rewizją (wiersz ze znacznikiem „wysyłam”)
-> wysyłka w sesji interaktywnej: MAL (PATCH/DELETE), AniList (SaveMediaListEntry/DeleteMediaListEntry),
   niezależnie; usunięcie czeka do zamknięcia sesji, w której powstało (W-27)
-> sukces: k_X = wartości z ODPOWIEDZI serwisu (PATCH zwraca my_list_status, SaveMediaListEntry zwraca MediaList),
   po tym samym przeliczeniu co odczyt; przyjęte usunięcie usuwa k_X; pozycja usunięta, zapis, snapshot
-> błąd chwilowy: ponowienie z odstępem w sesji interaktywnej; 401: serwis wstrzymany „zaloguj ponownie” bez znaku
   „w trakcie”, kolejka zostaje; błąd trwały: pozycja odrzucona z komunikatem
```

```text
odświeżenie (wejście na Listę, gdy kopia ma ponad 5 min, albo klawisz; w sesji interaktywnej)
-> niedokończony tryb lustra w lists.json: wznowienie trybu lustra, nie trybu bieżącego
-> odczyt każdego serwisu aktywnego i rodzaju w całości (MAL: strony po paging.next, nsfw=true, pola wiersza;
   AniList: Viewer, MediaListCollection po 500 do hasNextChunk == false, deduplikacja po id wpisu);
   błąd jednej strony = odczyt tego serwisu i rodzaju odrzucony
-> odpowiedniki dla nowych identyfikatorów (AniList idMal_in, partie po 50)
-> lists.plan_sync(stan, odczyty, kolejka) -> pozycje do wysłania, rozbieżności, nowy stan znany
-> zapis, wysyłka jak wyżej, snapshot
```

Wolumen AniList: każde odświeżenie czyta pełne listy anime i mangi (po jednym zapytaniu na 500 wpisów i rodzaj),
plus `idMal_in` dla nowych tytułów, plus odczyt jednego wpisu przed zmianą przy starym odczycie, plus jeden zapis na
zmianę. Przy kilkuset wpisach to 2–4 zapytania na odświeżenie i 1–2 na zmianę.

### Docelowe drzewo

```text
.gitignore                                 # MODIFY: config/lists/
anishift/
├── paths.py                               # MODIFY: lists_dir(), nazwa okładki MAL obok cover_name
├── bootstrap.py                           # MODIFY: klienci list na wspólnym transporcie
├── platform/
│   └── dpapi.py                           # CREATE (T-1)
├── services/
│   ├── http_requests.py                   # MODIFY: hosty MAL, budżet minutowy z priorytetem, przerwa po 403 MAL
│   ├── catalog/covers.py                  # MODIFY: zapis i sprzątanie okładek MAL
│   ├── catalog/
│   │   ├── anilist.py                     # MODIFY: sezon, szczegóły, idMal_in
│   │   ├── types.py                       # MODIFY: typy sezonu i szczegółów
│   │   └── AGENTS.md                      # MODIFY
│   └── lists/                             # CREATE
│       ├── AGENTS.md
│       ├── __init__.py
│       ├── types.py                       # surowe wpisy serwisów, tokeny, statystyki konta
│       ├── errors.py                      # ListServiceError (Transient/Fatal), ListAuthError
│       ├── oauth.py                       # PKCE plain, jednorazowy odbiór na 127.0.0.1, odczyt exp z JWT
│       ├── mal.py                         # MalLists
│       └── anilist.py                     # AniListLists
├── application/
│   ├── lists.py                           # CREATE: czysty model i reguły
│   ├── list_store.py                      # CREATE: config/lists/
│   ├── list_owner.py                      # CREATE: ListOwner
│   ├── automation.py                      # MODIFY: _LIST_KINDS, przekazanie, _drained, zbiór okładek Listy
│   ├── service.py / __init__.py           # MODIFY: publiczne typy dla CLI
│   └── AGENTS.md                          # MODIFY
├── config/
│   ├── settings.py                        # MODIFY: mal_client_id, anilist_client_id
│   ├── user_settings.py, field_catalog.py # MODIFY: wyłącznik AniList, tryb oznaczania
│   └── AGENTS.md                          # MODIFY
└── cli/
    ├── watch.py                           # MODIFY: budowa i zamknięcie ListOwner
    ├── resident.py                        # MODIFY: list_* w ResidentSession
    └── interactive/
        ├── state.py                       # MODIFY: zakładka Lista
        ├── state_list.py                  # CREATE: treść zakładki
        ├── state_texts.py                 # MODIFY: stany Listy
        ├── actions.py                     # MODIFY: klawisze Listy
        ├── state_library.py               # MODIFY: znacznik i klawisz „obejrzane”
        ├── covers.py                      # MODIFY: CoverImages z kluczem okładki (AniList albo MAL)
        ├── settings.py                    # MODIFY: sekcja kont
        ├── anime.py, anime_state.py,
        │   anime_view.py, anime_rows.py   # MODIFY: tryby Szukaj/Sezon, szczegóły, dodaj do listy
        └── AGENTS.md (cli)                # MODIFY
config/README.md                           # MODIFY: config/lists/
tests/services/lists/                      # CREATE
tests/application/test_lists*.py           # CREATE
tests/cli/test_list_*.py                   # CREATE
```

Ścieżki modyfikowanych plików potwierdzono w repozytorium @ `70e90d31`; `service.py`/`__init__.py` to miejsce
publicznej fasady, dokładny plik wybiera etap 1 według istniejących eksportów.

### Model danych i pliki

```text
ManagedValues (application/lists.py, frozen):
  status (5 wartości), repeating (bool), repeat_count, score (0–10), progress, progress_volumes
inwarianty: progress >= 0; progress <= liczba odcinków, gdy znana; score w 0..10

ListEntry (frozen):
  key: "mal:<id>" albo "al:<id>" (stały; połączenie al: z mal: to jawne zdarzenie)
  kind, mal_id | None, anilist_id | None (co najmniej jeden)
  known: {service: KnownValue(values: ManagedValues, updated_at, list_entry_id dla AniList)} — osobno MAL i AniList
```

```text
config/lists/                (private_dir; wpis config/lists/ w .gitignore)
  lists.json   {schema_version, accounts: {mal_user_id, anilist_user_id},
                kinds: {anime|manga: {refreshed_at: {service: czas}, entries: {key: ListEntry}}},
                queue: [{service, kind, key, values | delete, changed_at, command_ids, attempts, next_at,
                         last_error, state, held_by_session}],
                receipts: [{command_id, kind, outcome}] (ograniczona liczba, najstarsze wypadają),
                mirror: {kind, started_at, pending_keys} | None (niedokończony tryb lustra),
                links: {manual: [...], only_in: [...]}, discrepancies: [...]}
               — jeden plik, jeden zapis: kolejka, receipt, tryb lustra i stan znany nigdy się nie rozjeżdżają
  rows.json    dane wiersza z MAL (tytuły, typ, liczby, daty, sezon, gatunki, mean, adres okładki) — do odtworzenia
               następnym odczytem, więc osobny plik
  tokens.bin   DPAPI({mal: {access, refresh, expires_at}, anilist: {token, expires_at}}) — zapis niezależny
serializacja: JSON UTF-8, zapis .tmp + safe_replace; zły JSON albo inna wersja = ConfigError z poleceniem
skryptu w scripts/tmp/; brak pliku = stan pusty
migracja: LISTS_SCHEMA_VERSION = 1; kolejne zmiany tylko jednorazowym skryptem
```

Stan zawiera tylko wpisy właściciela i dane potrzebne do wiersza; spis sezonu i szczegóły tytułów żyją w pamięci
procesu (Z-4).

Okładki Listy to `main_picture` z MAL; wpisy `al:` mają okładkę AniList z odczytu listy AniList. Dziś cały łańcuch
okładek zna tylko liczbowe ID AniList: `paths.cover_name(anilist_id)`, `prune_covers(kept: frozenset[int])`, nazwy
ładunków SIXEL `<id>-…`, snapshot `covers`, `CoverImages`, a `AniListCatalog.cover` pobiera wyłącznie z
`https://s4.anilist.co`. Etap 2 zmienia klucz okładki na ogólny (`al-<id>` albo `mal-<rodzaj>-<id>`) w całym
łańcuchu naraz, bez starej nazwy (cache odtwarza się sam), i dodaje pobieranie z hosta CDN MAL (host potwierdza etap
0) z tymi samymi zabezpieczeniami (bez przekierowań, limit rozmiaru). Okładki MAL pobiera owner w puli I/O jak
okładki AniList (`_request_covers`), a `ListOwner` podaje zbiór kluczy wpisów listy do pobrania i ochrony przed
sprzątaniem. Ochrona jpg chroni też jego ładunki SIXEL (69–188 KB każdy, research-covers §4): przy kilkuset wpisach
to kilkadziesiąt MB; etap 2 mierzy i może ograniczyć ochronę SIXEL do wpisów pokazanych w sesji.

### Publiczne kontrakty (IPC)

```text
list_snapshot(kind, after_revision?) -> strony {revision, entries, filters, counts, sync_state, discrepancies}
  stronicowanie jak workspace_page, gdy snapshot przekracza połowę ramki
list_change(command_id, kind, key, operation) -> {accepted, values, revision}
  operation: progress_step(+1|−1) | progress_at_least(N) | set(values bezwzględne)
list_add(command_id, kind, mal_id | anilist_id, status) -> {accepted, key, revision}
  dodanie tytułu z czekającym usunięciem anuluje to usunięcie
list_remove(command_id, kind, key) -> {accepted, revision}          (usunięcie czeka do zamknięcia sesji)
list_undo_remove(command_id, kind, key) -> {accepted, revision}     (anuluje czekające usunięcie)
list_refresh(kind) -> {started} ; wynik przez snapshot
list_resolve(command_id, kind, key, action) -> akcje rozbieżności: link, keep_only, take_mal, take_anilist,
  delete_other, restore
list_mirror_plan() / list_mirror_start(command_id)   (W-9, W-11a: pierwsza synchronizacja i ponowne włączenie)
list_watched(command_id, anilist_id, episode) -> {progress, status, changed}   (W-38, W-39)
accounts_status() / mal_sign_in() / anilist_token(command_id, token) / sign_out(service)
idempotencja: każde polecenie zmieniające stan ma receipt w lists.json zapisany razem ze skutkiem; powtórzenie
  command_id zwraca zapisany wynik i niczego nie stosuje ponownie (reguła cli/AGENTS.md o odzyskiwaniu odpowiedzi)
błędy: ControlError z kodem REFUSED i powodem (not_signed_in, wrong_account, unknown_entry, no_mal_counterpart,
  no_episode_number)
efekty uboczne: zapis config/lists/, zapytania do serwisów w wątku anishift-lists, tylko w sesji interaktywnej
  (polecenia accounts_* i list_* same otwierają sesję interaktywną swojego połączenia)
sekrety: token z anilist_token nie trafia do receipt (receipt zapisuje tylko wynik), odpowiedzi, logu ani zdarzeń
```

Logowanie MAL (`mal_sign_in`) uruchamia rezydent, bo tylko on żyje dość długo, by odebrać kod: otwiera przeglądarkę,
słucha na adresie pętli zwrotnej z zarejestrowanego redirectu (etap 0 rozstrzyga `127.0.0.1` albo `localhost` z
`::1`) jedno żądanie, wymienia kod na tokeny i zapisuje je.

### Algorytm synchronizacji

Oznaczenia dla jednego wpisu i jednego serwisu `X` (MAL albo AniList): `r_X` = wartości z pełnego, świeżego odczytu
(ocena przeliczona do 0–10), `k_X` = stan znany w `X`, `q_X` = pozycja kolejki dla `X` (może jej nie być). Serwis
nieaktywny albo bez pełnego odczytu w tym odświeżeniu nie ma `r_X` i nigdy nie jest źródłem zmian.

Zasada stanu znanego (obowiązuje w obu trybach): `k_X` zmienia się tylko z pełnego odczytu `X`, z odczytu jednego
wpisu w `X` albo z odpowiedzi `X` na zapis (wartości zwrócone przez serwis po tym samym przeliczeniu co odczyt, nie
wartości wysłane); przyjęte usunięcie usuwa `k_X`; nigdy z odczytu drugiego serwisu.

Tryb lustra (pierwsza synchronizacja, włączenie AniList po wyłączeniu, nowe konto AniList; W-10, W-11a). Nie
uruchamia go wstrzymanie serwisu (sieć, limit, wygasły token):

1. Brak wpisu na AniList, jest odpowiednik: dodanie na AniList wartościami z MAL.
2. Różne wartości i `updated_at` MAL nowsze albo równe: zapis na AniList wartościami z MAL.
3. Różne wartości i AniList nowszy: rozbieżność „nowsze na AniList” (akcje `take_mal`, `take_anilist`, zbiorczo).
4. Wpis tylko na AniList: rozbieżność „tylko na AniList”, poza wpisami `al:`, które AniShift zna jako dodane bez
   odpowiednika MAL. Na MAL nic się nie zapisuje.
5. Zatwierdzony plan zapisuje się w `lists.json` (`mirror.pending_keys`) przed pierwszym zapisem; każdy przyjęty zapis
   usuwa swój klucz i ustawia `k_AniList` z odpowiedzi. Przerwany plan (zamknięcie sesji, awaria) wznawia się przy
   następnym odświeżeniu jako tryb lustra dla pozostałych kluczy, nigdy jako tryb bieżący. Pusty `pending_keys`
   kończy tryb lustra.

Tryb bieżący (każde kolejne odświeżenie), po pełnych odczytach, dla każdego wpisu osobno:

1. Kandydaci wpisu: każda pozycja kolejki `q_X` (czas `q_X.changed_at`) i każdy serwis z `changed_X = (r_X != k_X)`
   (czas `updated_at` z `r_X`). Brak kandydatów: nic.
2. Wszyscy kandydaci mają tę samą wartość: ona wygrywa. Różne wartości: reguła D-04 dla całego wpisu (A: najnowszy
   czas, remis: MAL).
3. Wygrana wartość idzie do każdego serwisu aktywnego, którego wartość (`r_X`, a bez odczytu `k_X`) jest inna: jedna
   pozycja kolejki na serwis z `changed_at` = czas wygranego kandydata (nie czas planu, N9). Pozycje przegrane znikają
   z kolejki wszystkich serwisów. Komunikat z liczbą wpisów rozstrzygniętych regułą D-04.
4. Wygrana wartość zmniejsza postęp względem wartości pokazywanej dotąd w Liście: zostaje wysłana (nie wstrzymana) i
   trafia do filtra rozbieżności z komunikatem do końca sesji (W-32b).
5. `k_X = r_X` dla każdego serwisu z odczytem.
6. Wpis nowy w jednym serwisie (nie ma go w stanie): dodanie w drugim, gdy jest odpowiednik; inaczej rozbieżność
   „bez odpowiednika” (W-35).
7. Wpis był w stanie, ma `k_X`, a pełny odczyt serwisu `X` go nie zawiera: usunięty poza AniShift, rozbieżność D-05
   (A: bez automatycznego usunięcia w drugim serwisie). Wpis z czekającym usunięciem z AniShift (W-27) pozostaje
   ukryty po odświeżeniu i nie jest rozbieżnością.
8. Odpowiednik niejednoznaczny (kilka wpisów AniList z tym samym `idMal`): rozbieżność do ręcznego przypisania.
9. Nowe `idMal` dla wpisu `al:`: połączenie z wpisem `mal:` (albo jego utworzenie), w jednym zapisie razem z
   przeniesieniem pozycji kolejki, receipt i powiązań na nowy klucz; komunikat.

Kolejka: jedna pozycja na `(service, kind, key)`; nowa zmiana nadpisuje wartości i `changed_at`; pozycja w trakcie
wysyłki, zmieniona w tym czasie, zostaje w kolejce z nowymi wartościami (wzorzec Taigi). Pozycja, która przeczekała
odświeżenie albo restart, wychodzi dopiero po kroku 2 trybu bieżącego. Odstęp ponowień rośnie do 30 minut i biegnie
tylko w sesji interaktywnej; 401 wstrzymuje cały serwis bez znaku „w trakcie” (Taiga #1278), a kolejka czeka do
ponownego zalogowania na to samo konto, po którym wychodzi przez tryb bieżący. Wylogowanie albo wyłączenie serwisu
pyta o potwierdzenie z liczbą pozycji jego kolejki, które przepadną (W-5). Pozycje różnych wpisów nie blokują się
nawzajem. Usunięcie ma `held_by_session` i wychodzi po zamknięciu tej sesji (W-27).

### Zachowanie UI

- Lista, stan początkowy: filtr „Oglądam” (decyzja do checkpointu 2), kursor na pierwszym wierszu, okładka w slocie.
- Ładowanie: przy pustej kopii „Wczytuję listę <serwis>…” ze spinnerem `anime_view.spinner_frame`.
- Puste: „Brak wpisów” albo „Zaloguj się do MAL w Ustawieniach (U)”; teksty z `StateController._empty_text`.
- Błąd: linia stanu synchronizacji (W-19) i komunikat z `refusal_text`.
- Edycja: wiersz zmienia się od razu, znacznik „wysyłam” do potwierdzenia obu serwisów.
- Usunięcie: pytanie jak `_library_confirm` z informacją, co przepadnie po wysłaniu; wiersz znika, usunięcie czeka
  w kolejce do końca sesji panelu, Ctrl+Z je anuluje.
- Mysz: klik w „+” zmienia postęp, klik w filtr zmienia filtr, hover przesuwa okładkę.
- Anime, tryb Sezon: nagłówek „‹ Jesień 2026 ›”, lista kart (wiersze) z okładką w slocie, Enter otwiera szczegóły,
  istniejące klawisze odcinków, subskrypcji i pobrania działają na zaznaczonym tytule.
- Wygląd ocenia właściciel na checkpointach 2 i 6.

### Edge cases i failures

- Brak sieci przy edycji: zmiana w kolejce, Lista mówi „bez sieci · N zmian czeka”; dowód: test kolejki + K-4.
- Wygasły token w trakcie kolejki: serwis wstrzymany, reszta działa; dowód: test.
- Inne konto po zalogowaniu: odmowa synchronizacji do potwierdzenia (W-7); dowód: test.
- MAL DELETE 404: sukces; dowód: test.
- Postęp ponad liczbę odcinków przy nieznanej liczbie (MAL `num_episodes = 0`): dozwolony; dowód: test.
- Ocena ułamkowa z AniList przy skali innej niż `POINT_10`: zaokrąglenie połówkami w górę, porównanie w 0–10, brak
  pętli zapisów; dowód: test.
- Powtórka: MAL `completed` + `is_rewatching` ↔ AniList `REPEATING`; dowód: test w obie strony.
- Wpis AniList ukryty na listach statusów (`hiddenFromStatusLists`): czytany z list własnych, pola niezarządzane bez
  zmian; dowód: test na kształcie z etapu 0.
- Wpis `al:` (tylko na AniList, bez odpowiednika MAL): dane wiersza i okładka z odczytu listy AniList; dowód: test
  renderu.
- Zamknięcie rezydenta z kolejką: kolejka na dysku, wysyłka przy następnym podłączeniu panelu po kroku 2 trybu
  bieżącego; dowód: test.
- Szybkie „+” wielokrotnie: jedna scalona pozycja kolejki z ostatnią wartością; dowód: test.
- AniList nieosiągalny przez kilka dni, potem wraca: pozycje AniList czekają, MAL nie bierze starych wartości z
  AniList (krok 9); dowód: test.
- Synchronizacja AniList wyłączona i włączona po tygodniu: tryb lustra z planem, bez zapisu na MAL; dowód: test.
- Urwany odczyt (błąd drugiej strony MAL albo drugiego kawałka AniList): stan bez zmian, brak rozbieżności; dowód:
  test.
- Zmiana na telefonie po zmianie offline w AniShift (kolejka 5, MAL 6): krok 2, D-04, komunikat; postęp nie spada po
  cichu; dowód: test.
- Powtórzone polecenie po utracie połączenia (ten sam `command_id`, także po wysłaniu pozycji): wynik z receipt, nic
  nie stosuje się drugi raz; dowód: test.
- Awaria między zapisem stanu a odpowiedzią: jeden plik stanu, więc kolejka i receipt są razem albo wcale; dowód:
  test z przerwanym zapisem.
- Nowe `idMal` dla wpisu `al:`: jawne połączenie, brak fałszywego „usunięto”; dowód: test.
- Zmiana konta: odmowa, potwierdzenie z liczbą traconych pozycji kolejki, potem tryb lustra; dowód: test.

### Reuse i zależności

- użyj: elementy z sekcji „Istniejące rozwiązania do reuse”;
- nie duplikuj: drugiego klienta katalogu AniList, drugiego slotu okładki, drugiej palety, drugiego pola tekstowego;
- nowa zależność: żadna (stdlib: `ctypes`, `http.server`, `webbrowser`, `secrets`, `base64`, `hashlib` niepotrzebny
  przy `plain`);
- kompatybilność: brak poprzedniego formatu list; `config/watch/state.json` bez zmian.

## Zależność od decyzji

| Decyzja | Odpowiedź inna niż rekomendowana zmienia |
|---|---|
| D-01 B (własna baza) | etapy 1, 3, 4: kopia staje się źródłem prawdy; przegląd ryzyka regulaminowego od nowa |
| D-02 B (bez AniList) | etap 4 znika razem z D-06; klient list AniList w etapie 1 nie powstaje; etap 6 bez zmian |
| D-03 B/C | etap 3: brak skryptu korekty; przy C reguła „+” i W-23 liczą licznik jako następny odcinek, szkic subskrypcji w etapie 5 startuje od postępu, nie od postępu + 1 |
| D-04 B/C | kroki 2–4 trybu bieżącego |
| D-05 B | krok 6 trybu bieżącego |
| D-06 B | etap 4: plan pierwszej synchronizacji ostrzega o liczbie wpisów aktywności albo o zaokrąglanych ocenach |
| D-07 półautomatyczny | etap 5 dostaje pytanie po odtworzeniu |
| D-09 B | etap 5: import tworzy subskrypcje (wymaga osobnego przeglądu) |
| T-1 bez DPAPI | `platform/dpapi.py` nie powstaje |
| T-3 bez `anime_statistics` | etap 2: statystyki anime liczone z listy |

## Plan wykonania

Każdy etap to osobna gałąź od świeżego `main` i osobny pull request po przyjęciu przez właściciela na jego
rezydencie (U-11). Gałęzie: `docs/…` dla etapu 0, `feat/lists-<etap>` dla reszty. Przed zmianą plików, które czyta
działający rezydent właściciela, wykonawca prosi o jego zamknięcie.

### Etap 0 — decyzje i próba na prawdziwych serwisach

**Cel:** rozstrzygnąć decyzje D-01–D-09 i niewiadome z research §9, zanim powstanie kod produktu.

**Działania:**

1. Właściciel odpowiada na D-01–D-09 (rozmowa w małych porcjach, zaczynając od D-01, D-02, D-03); T-1–T-4 zostają,
   chyba że zechce je zmienić.
2. Właściciel rejestruje aplikację MAL typu „Other” i klienta AniList z redirectem
   `https://anilist.co/api/v2/oauth/pin`; Client ID wpisuje do `.env` (instrukcja krok po kroku w rozmowie, nie w
   repozytorium). Redirect MAL: najpierw próba `http://127.0.0.1:<port>/mal`, gdy MAL go nie przyjmie,
   `http://localhost:<port>/mal` z nasłuchem na `127.0.0.1` i `::1`.
3. Przy D-02 A: właściciel ustawia na AniList D-06 (aktywność list wyłączona, skala `10 Point`) przed jakimkolwiek
   zapisem, także próbnym.
4. Jednorazowy skrypt `scripts/tmp/lists_probe.py` (nie trafia do commita) na koncie właściciela, za jego zgodą:
   logowanie obu serwisów, odczyt listy anime i mangi z polami wiersza, `anime_statistics`, `Viewer.mediaListOptions`
   i `options.disabledListActivity`, pokrycie `idMal` partiami po 50, nagłówki limitów, rozmiar okładki MAL. Zapis
   tylko na jednym tytule SPOZA listy właściciela, wskazanym przez niego (dodanie, zmiany, usunięcie), na AniList
   wyłącznie przy D-02 A i po działaniu 3; czytać wartości z odpowiedzi zapisu (research §9.16): PATCH z
   postępem równym liczbie odcinków, `start_date`, `SaveMediaListEntry` z częścią pól (czy `notes`/`private` zostają),
   `scoreRaw`, `updated_at` obu serwisów, czy MAL pokazuje zmianę w „ostatnich aktualizacjach” profilu, kilka
   mutacji z aliasami w jednym żądaniu i ich koszt w limicie (tylko pomiar; plan na tym nie polega).
5. Sprawdzenie istnienia eksportu listy MAL (XML), eksportu listy AniList i importu XML na AniList (strony ustawień,
   bez użycia).
6. Wynik zapisuje się w `research/probe-results.md`: liczby, kształty odpowiedzi (nazwy pól i typy), kody, czasy
   tokenów; bez nazw kont, tytułów z listy i tokenów.
7. Z kształtów powstają syntetyczne fixture'y testów (publiczne tytuły katalogu, zmyślone wartości listy).
8. Aktualizacja specyfikacji i planu według decyzji; podział #160 na issue etapów.
9. Bramki jakości na baseline: wynik zapisany jako znane failures.

**Kontrola:** odczyt `probe-results.md` i porównanie z research §9; skrypt usunięty (`git status` czysty poza
dokumentami).

**Human checkpoint:**

```text
Uruchom: skrypt próby razem z agentem (logujesz się sam w przeglądarce)
Zrób: wskaż jeden tytuł spoza swojej listy do próby zapisu; wyłącz aktywność list na AniList przed próbą
Oczekiwany rezultat: liczby wpisów obu kont zgodne z tym, co widzisz na stronach; tytuł próby po próbie nie jest na żadnej liście
Zwróć uwagę na: czy MAL sam zmienił status po ustawieniu ostatniego odcinka; czy na profilach pojawiła się aktywność
Przekaż wynik jako: „próba OK” albo co się nie zgadza
```

**Gate:** wszystkie D- rozstrzygnięte; research §9 punkty 1–6, 9 i 10 potwierdzone albo obalone z nowym planem.

### Etap 1 — konta, kopia robocza i odczyt

**Cel:** AniShift loguje się do obu serwisów, czyta listy anime i mangi do kopii roboczej i ustala odpowiedniki.

**Działania:**

1. `config/lists/` w `.gitignore`; `paths.lists_dir()`; `list_store.py` z `LISTS_SCHEMA_VERSION = 1`, jednym plikiem
   stanu i plikiem danych wiersza; katalog przez `private_dir`.
2. `platform/dpapi.py` (T-1) i zapis `tokens.bin`.
3. `RequestControl`: hosty MAL, rozstaw MAL 1/s, przerwa po 403 MAL, budżet minutowy AniList z priorytetem katalogu
   przed listami (lista nigdy nie zużywa ostatnich punktów limitu, więc nie wywołuje przerwy całego dostawcy).
4. `services/lists/`: `oauth.py`, `mal.py` (odczyt list do końca stron, pola wiersza, statystyki, odświeżenie
   tokenu), `anilist.py` (Viewer, `MediaListCollection` po 500 do końca, deduplikacja); jawna redakcja S-6.
5. `catalog/anilist.py`: zapytanie `idMal_in` (anime i manga) partiami po 50.
6. `application/lists.py`: model, klucze, mapowanie statusów i ocen, budowa stanu znanego z pełnych odczytów,
   odpowiedniki.
7. `ListOwner` z poleceniami `accounts_status`, `mal_sign_in`, `anilist_token`, `sign_out`, `list_refresh`,
   `list_snapshot`, receipt w stanie; przekazanie z `AutomationOwner._dispatch`, udział w `_drained`, budowa w
   `cli/watch.py` i `bootstrap.py`.
8. Ustawienia: Client ID obu serwisów, logowanie, wylogowanie, stan konta z liczbą wpisów i odpowiedników.

**Pliki:** drzewo wyżej, części oznaczone dla etapu 1.

**Inwarianty:** I-1, I-2, I-6; S-1–S-6; `config/watch/state.json` bez zmian; brak zapisów do serwisów.

**Automatyczna kontrola:**

```text
uv run ruff check anishift/ tests/
uv run ruff format --check anishift/ tests/
uv run mypy anishift/ tests/
uv run pytest -n 6
git check-ignore config/lists/lists.json config/lists/rows.json config/lists/tokens.bin   (każdy plik ignorowany)
testy: mapowanie statusów i ocen (tabele ze specyfikacji), store (zły JSON, inna wersja, brak pliku, przerwany
zapis), oauth (state, jedno żądanie, timeout, PKCE 43–128 znaków), klienci na fixture'ach z etapu 0
(httpx.MockTransport), odczyt urwany na drugiej stronie, budżet AniList (seria zapytań list nie wywołuje przerwy, a
wyszukiwanie przechodzi), przerwa po 403 MAL, redakcja tokenu, Client ID, kodu i weryfikatora w logach i receipt,
ListOwner nie blokuje wątku owner, drain czeka na ListOwner
```

**Human checkpoint:**

```text
Uruchom: anishift, U (Ustawienia), sekcja kont
Zrób: zaloguj MAL (przeglądarka), zaloguj AniList (wklej token), wróć do sekcji
Oczekiwany rezultat: „MAL: zalogowano · N anime, M manga”, „AniList: zalogowano · wygasa <data> · N anime”, liczba wpisów bez odpowiednika
Zwróć uwagę na: czy logowanie MAL wróciło samo do AniShift; czy liczby zgadzają się ze stronami
Przekaż wynik jako: OK albo opis różnicy
```

**Gate:** checkpoint OK, bramki zielone, niezależny przegląd kodu (inny model), PR scalony na słowo właściciela.

### Etap 2 — zakładka Lista (odczyt)

**Cel:** właściciel przegląda listy anime i mangi w zakładce Lista.

**Działania:**

1. Zakładka „Lista” na pozycji z D-08; `_Tab`, nagłówek, klik, `actions.py`, pomoc `?`.
2. `state_list.py`: filtry statusów z liczbami, `/`, kolumny W-15 z chowaniem W-16, sortowanie W-20, przełącznik
   anime ↔ manga, podsumowanie W-18 (T-3), stan synchronizacji W-19.
3. Okładki: okładki MAL (`main_picture`) pobierane przy pierwszym pokazaniu wiersza, zapisywane pod nazwą MAL obok
   okładek AniList; sprzątanie zostawia zbiór okładek Listy podany przez `ListOwner`; slot jak w Bibliotece.
4. Stany Listy w `state_texts.STATES`.
5. Odświeżenie przy wejściu (W-21).

**Automatyczna kontrola:** bramki jakości; `test_panel_keys.py`, `test_panel_frame.py`, testy myszy i hovera; nowe
testy: filtry i liczby, `/`, chowanie kolumn na szerokościach 80/120/200, pusta lista, stan „bez sieci”.

**Human checkpoint:**

```text
Uruchom: anishift, Panel, zakładka Lista
Zrób: przełącz filtry, wyszukaj tytuł przez /, przełącz na mangę, zmniejsz okno terminala, najedź myszą na wiersze
Oczekiwany rezultat: wiersze jak na twojej liście MAL (numer, ikona, tytuł, średnia, ocena, postęp, daty, sezon, typ, gatunki), okładka obok
Zwróć uwagę na: czytelność kolumn, kolory statusów, etykiety (D-08), szybkość otwarcia
Przekaż wynik jako: OK albo lista poprawek wyglądu
```

**Gate:** przyjęty wygląd, bramki zielone, przegląd, PR.

### Etap 3 — edycja i kolejka (MAL)

**Cel:** zmiany w Liście trafiają na MAL, także po przerwie w sieci.

**Działania:**

1. Warunek wejścia: D-03 rozstrzygnięta; właściciel zrobił eksport listy MAL (funkcja strony MAL, jeśli etap 0 ją
   potwierdził) jako kopię przed pierwszym zapisem z AniShift.
2. Przy D-03 A, przed pierwszym zapisem z AniShift: jednorazowy skrypt `scripts/tmp/` pokazuje wpisy „oglądam”,
   „wstrzymane” i „porzucone” z korektą N → N−1 (N = 0 zostaje 0), zapisuje na MAL po zatwierdzeniu właściciela,
   sprawdza wynik odczytem i zostaje usunięty. Odczyt po korekcie staje się stanem znanym MAL.
3. `lists.py`: reguły edycji W-22–W-26 według D-03, scalanie kolejki, krok 2 trybu bieżącego dla pozycji, które
   przeczekały odświeżenie.
4. `ListOwner`: `list_change`, `list_add`, `list_remove` (z wstrzymaniem do końca sesji), `list_undo_remove`; kolejka
   MAL z ponowieniami w sesji interaktywnej i wstrzymaniem przy 401; operacje względne i odczyt jednego wpisu przed
   zmianą przy starym odczycie.
5. Panel: klawisze wiersza, „+” myszą, formularz edycji, pytanie przy usunięciu, Ctrl+Z, znacznik „wysyłam”.
6. Dodawanie do listy: wyszukiwarka MAL w Liście dla anime, mangi i manhwy (W-28, W-51) oraz wyniki wyszukiwania
   zakładki Anime.

**Automatyczna kontrola:** bramki; testy: wartości bezwzględne i powtórzenie polecenia z receipt (także po wysłaniu
pozycji), scalanie „+” wielokrotnego, kolejka po restarcie, pozycja z kolejki kontra zmiana w serwisie (krok 2),
401, 404 przy usunięciu, anulowane usunięcie nie wysyła nic, błąd walidacji nie blokuje innych, W-23.

**Human checkpoint:**

```text
Uruchom: Lista
Zrób: „+” na trzech tytułach, zmień ocenę i status jednego, usuń i przywróć (Ctrl+Z) jeden, odłącz sieć, zmień jeden wpis, zamknij AniShift, włącz sieć, uruchom ponownie
Oczekiwany rezultat: wszystkie zmiany widać na stronie MAL; zmiana zrobiona bez sieci doszła po restarcie
Zwróć uwagę na: czy znacznik „wysyłam” znika; czy MAL nie zmienił niczego innego (notatki, tagi)
Przekaż wynik jako: OK albo co się nie zgadza
```

**Gate:** checkpoint OK, przegląd z pytaniem „którą drogą przejdzie rzecz niesprawdzona”, PR.

### Etap 4 — synchronizacja AniList

**Cel:** AniList ma tę samą listę co MAL i zostaje zgodny po zmianach z AniShift i spoza niego.

**Działania:**

1. Warunek wejścia: D-02 A i D-06 ustawione na koncie AniList (odczyt `options.disabledListActivity` i
   `scoreFormat` przy planie; plan ostrzega, gdy się nie zgadzają); właściciel zrobił eksport listy AniList (jeśli
   etap 0 go potwierdził), bo tryb lustra nadpisuje wartości na AniList. Bez eksportu: decyzja właściciela przed
   pierwszym trybem lustra.
2. `lists.plan_sync`: tryb lustra (W-10, W-11a) i tryb bieżący z regułami D-04 i D-05; rozbieżności i ich akcje
   (`list_resolve`, także zbiorczo `take_mal`/`take_anilist`).
3. Pierwsza synchronizacja: plan W-9 (zapisy na AniList, nowsze na AniList, tylko na AniList, bez odpowiednika, zero
   zapisów na MAL), zatwierdzenie, wysyłka z budżetem AniList i postępem (T-2).
4. Kolejka AniList obok MAL; wyłącznik W-37 i powrót przez tryb lustra; odświeżenie dwustronne.
5. Panel: filtr „Rozbieżności”, akcje wskaż odpowiednik (wyszukiwarka tytułów drugiego serwisu), zostaw, weź MAL, weź
   AniList, usuń, przywróć.

**Automatyczna kontrola:** bramki; testy obu trybów na każdym kroku, w tym ścieżki z recenzji: AniList wstrzymany
przy udanym zapisie na MAL, wyłączenie i ponowne włączenie AniList, wpis usunięty z MAL a obecny na AniList przy
pierwszej synchronizacji, pozycja offline dla obu serwisów kontra zmiana na telefonie w jednym (oba kończą z wartością
z telefonu, W-32c), zmiana w MAL przy czekającej pozycji tylko dla AniList, wygasły token MAL i ponowne zalogowanie
bez trybu lustra, tryb lustra przerwany w połowie i wznowiony, serwis zapisujący inną wartość niż wysłana (stan znany
z odpowiedzi, brak przepisywania), własne usunięcie po odświeżeniu, połączenie `al:` → `mal:` z przeniesieniem
kolejki i receipt; brak przepisywania tam i z powrotem przy
ocenach (W-33), pola niezarządzane bez zmian (I-7), budżet AniList (wyszukiwanie przechodzi w trakcie pierwszej
synchronizacji, brak przerwy dostawcy), wyłącznik.

**Human checkpoint:**

```text
Uruchom: Lista, pierwsza synchronizacja AniList
Zrób: przeczytaj plan (ile doda, zmieni, rozbieżności), zatwierdź; potem zmień jeden wpis w aplikacji AniList na telefonie i odśwież Listę
Oczekiwany rezultat: AniList zgodny z MAL na wybranej przez ciebie próbce; zmiana z telefonu widoczna w Liście i na MAL
Zwróć uwagę na: rozbieżności, które wyglądają na błąd odpowiednika; czas pierwszej synchronizacji
Przekaż wynik jako: OK albo wpisy, które się nie zgadzają
```

**Gate:** checkpoint OK, przegląd, druga runda przeglądu na poprawkach po poważnym znalezisku, PR.

### Etap 5 — obejrzane z Biblioteki i subskrypcje z Listy

**Cel:** jeden klawisz w Bibliotece zmienia postęp; subskrypcja z Listy zaczyna od następnego odcinka.

**Działania:**

1. Ustalić w `application/library.py` źródło numeru odcinka w obrębie wpisu AniList (klucz odcinka z
   `EpisodeAssignment`), nie numer z nazwy pliku ani z mapowania TVDB; zestaw bez takiego numeru nie dostaje akcji
   (W-38).
2. `list_watched` (W-38, W-39) i klawisz w poziomie odcinków Biblioteki; znacznik „obejrzany” (W-40).
3. Tryb półautomatyczny, jeśli D-07 go obejmuje: pytanie po odtworzeniu z Biblioteki.
4. „Subskrybuj” w Liście: `StateController` przełącza na zakładkę Anime i otwiera szkic subskrypcji wpisu
   (`AnimeController._open_draft`) z parametrem pierwszego odcinka do zaznaczenia (dziś zaznacza wszystkie
   wyemitowane); bez odcinków z Biblioteki (W-42). Ekran „subskrybuj oglądane” (W-43, D-09).
5. Znacznik subskrypcji przy wpisie (W-44), jeśli mieści się w etapie.

**Automatyczna kontrola:** bramki; testy W-38–W-40 (także zestaw z numerem z nazwy pliku i sezon ciągłej numeracji),
I-1–I-4 (pobranie i usunięcie nie zmieniają listy; zmiana listy nie zmienia subskrypcji), zaznaczenie w szkicu od
następnego do obejrzenia, przejście z Listy do szkicu.

**Human checkpoint:**

```text
Uruchom: Biblioteka, tytuł z odcinkami; potem Lista
Zrób: oznacz obejrzany odcinek; subskrybuj emitowany tytuł z Listy
Oczekiwany rezultat: postęp na obu stronach równy numerowi odcinka; szkic subskrypcji zaznacza odcinki od następnego do obejrzenia
Zwróć uwagę na: czy usunięcie odcinka z Biblioteki niczego nie zmieniło na liście
Przekaż wynik jako: OK albo opis
```

**Gate:** checkpoint OK, przegląd, PR.

### Etap 6 — zakładka Anime: sezon i szczegóły

**Cel:** przeglądanie sezonów i szczegółów tytułu z dodawaniem do listy (W-45–W-50, #161).

**Działania:**

1. `catalog/anilist.py`: zapytanie sezonu (`Page.media` po `season`, `seasonYear`, stronicowanie po `hasNextPage`),
   filtry i wyszukiwanie po roku i gatunku W-47–W-48, zapytanie szczegółów (obsada z aktorami japońskimi, staff,
   studio, powiązania, trailer); statystyki tytułu (średnia, ranking, popularność, rozkład statusów) z MAL
   `GET /anime/{id}` z `fields`; pamięć tylko w procesie.
2. Przełącznik „Szukaj · Sezon” na górze zakładki, ekran szczegółów, przejście do powiązanych tytułów, trailer w
   przeglądarce, dodaj/edytuj wpis listy, istniejące akcje odcinków i subskrypcji.
3. Stan na liście przy każdym tytule z kopii roboczej.

**Automatyczna kontrola:** bramki; testy zapytań na fixture'ach z prawdziwego odczytu katalogu (anonimowego), budżet
zapytań, render trybów i szczegółów, `test_anime_view.py`.

**Human checkpoint:**

```text
Uruchom: Panel, Anime, tryb Sezon
Zrób: przejrzyj bieżący i poprzedni sezon, otwórz szczegóły dwóch tytułów, puść trailer, przejdź do sequela, dodaj tytuł do listy, zasubskrybuj z karty
Oczekiwany rezultat: wszystkie tytuły sezonu z okładką, tytułem i dniem emisji; szczegóły z obsadą i powiązaniami
Zwróć uwagę na: wygląd zgodny z resztą panelu; szybkość zmiany sezonu
Przekaż wynik jako: OK albo lista poprawek
```

**Gate:** przyjęty wygląd, przegląd, PR; #160 i #161 zamknięte.

## Strategia dowodu

- Reguły statusów, ocen, kolejki i synchronizacji: testy jednostkowe czystego `application/lists.py`; wystarcza, bo
  reguły nie mają I/O.
- Klienci serwisów: testy na `httpx.MockTransport` z kształtem potwierdzonym w etapie 0 (globalna reguła: atrapa
  tylko z potwierdzonym kształtem).
- Owner i IPC: testy integracyjne `ListOwner` z atrapami klientów, wzorem testów ownera subskrypcji.
- Panel: testy renderu i klawiszy, potem ocena właściciela na checkpointach.
- Zachowanie prawdziwych serwisów: etap 0 i checkpointy 1, 3, 4.

### Targeted automated checks

```text
uv run ruff check anishift/ tests/        lint i typy adnotacji
uv run ruff format --check anishift/ tests/
uv run mypy anishift/ tests/              typy, także --platform linux w CI
uv run pytest -n 6                        cały zestaw, w tym testpaths utils
```

### Regression obligations

- `test_panel_keys.py`, `test_panel_frame.py`, `test_interactive_mouse.py`, `test_interactive_hover.py`;
- `test_library_titles.py`, `test_library_actions.py`, `test_library_series.py`;
- testy subskrypcji (`test_subscription_owner.py`, `test_subscription_scenarios.py`, `test_subscriptions_panel.py`,
  `test_subscription_draft.py`) bez zmian w asercjach;
- `test_watch_state.py` bez zmian (schemat 7 nietknięty).

### Human acceptance

- co testy nie potwierdzają: wygląd, czytelność, zgodność z listą MAL właściciela, zachowanie prawdziwych serwisów;
- scenariusze: checkpointy etapów 0–6;
- warunek PASS: słowo właściciela po każdym checkpoincie.

## Ryzyka i reakcje

- AniList odbiera dostęp klientowi, blokuje konto albo IP (pkt 5): rozpoznanie 403 z komunikatem albo odrzucony
  token; reakcja: wyłącznik W-37, Lista działa na danych MAL; blokada IP zatrzymuje też katalog (wyszukiwanie,
  subskrypcje, rozpoznanie, okładki), na co pomaga tylko plan 12; eskalacja: decyzja właściciela o D-02.
- AniList pada (jak 2026-10-21): rozpoznanie błędy transportu i 5xx; reakcja: kolejka AniList czeka, Lista działa;
  katalog według planu 12, jeśli zostanie wykonany.
- MAL zmienia API: rozpoznanie nowe kody, brak pól; reakcja: odczyt defensywny, komunikat, test na nowym kształcie.
- Pierwsza synchronizacja za wolna: rozpoznanie szacowany czas ponad 40 minut; reakcja: awaryjna droga T-2 (import
  XML z MAL na stronie AniList, jeśli etap 0 go potwierdził), potem zwykły tryb lustra.
- Snapshot Listy za duży na ramkę IPC: rozpoznanie `request_too_large`; reakcja: stronicowanie jak `workspace_page`.
- Okładki zwiększają `config/covers/`: rozpoznanie rozmiar katalogu; reakcja: okładki MAL (mniejsze niż `extraLarge`
  z AniList) tylko dla wpisów listy, sprzątanie zostawia wyłącznie zbiór podany przez `ListOwner`.
- `automation.py` rośnie: rozpoznanie więcej niż przekazanie poleceń i start/drain; reakcja: logika zostaje w
  `list_owner.py`.

## Lokalna adaptacja

Nazwy prywatne, podział funkcji, litery klawiszy (z testem), budżet AniList w przedziale, kolejność chowania kolumn.

## Materialna zmiana

Zmiana źródła prawdy, formatu `config/lists/`, kontraktu IPC, reguły konfliktu lub usunięć, dodanie zależności,
zmiana `WatchState` albo logiki subskrypcji: zatrzymanie i decyzja właściciela.

## Definition of Done

- [ ] wymagany rezultat działa na rezydencie właściciela;
- [ ] bramki jakości przeszły;
- [ ] zakres i zakazy zachowane;
- [ ] dowody mają konkretne wyniki (liczby testów, scenariusze checkpointów);
- [ ] checkpointy właściciela wykonane;
- [ ] brak ukrytej zmiany materialnej;
- [ ] `AGENTS.md` obszarów, `config/README.md` i `docs/README.md` zaktualizowane.

## Kontrakt wyniku

Każdy etap kończy się raportem:

```text
status
rezultat etapu
zmienione elementy
dowody (komendy i wyniki)
feedback właściciela z checkpointu
odchylenia od planu
odkrycia materialne
znane ograniczenia
gałąź, commit, PR
następny krok
```
