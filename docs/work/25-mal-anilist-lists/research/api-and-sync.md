---
kind: research
status: done
updated: 2026-12-01
baseline: origin/main 70e90d31
---

# Research: API MyAnimeList i AniList, synchronizacja list

## Odpowiedź

Oba serwisy pozwalają aplikacji desktopowej czytać, dodawać, zmieniać i usuwać wpisy listy anime i mangi jednego
użytkownika, a AniShift ma już większość potrzebnego zaplecza (klient AniList, okładki SIXEL, kontrola zapytań,
Ustawienia z logowaniem, rezydent z IPC). Trzy fakty ustawiają projekt bardziej niż reszta:

1. **Regulamin AniList od 2026-08-18** zakazuje użycia API w „competing, non-complementary services … anime and manga
   list or tracker services”, także dla danych mediów. AniShift, który prowadzi własną listę, może zostać uznany za
   taki serwis. Bezpieczniej jest, gdy listy żyją w serwisach, a AniShift jest ich klientem. To decyzja właściciela
   (specyfikacja, D-02).
2. **Jikan nie działa**: publiczne API wyłączono 2026-10-01. Obsada, trailer i statystyki tytułu przychodzą więc
   tylko z AniList; MAL API v2 ich nie ma.
3. **Żadne dojrzałe narzędzie nie synchronizuje dwóch serwisów w obie strony z opisaną regułą konfliktu.** Taiga i
   Trackma prowadzą jedną listę na jednym serwisie z lokalną kolejką; narzędzia MAL↔AniList działają w jednym kierunku
   i nigdy nie usuwają wpisów. Synchronizacja dwustronna wymaga własnej, jawnej reguły.

Rekomendacja (sekcja 7): MAL jako lista główna, AniList jako lustro synchronizowane przez AniShift, lokalna kopia
tylko jako pamięć robocza i kolejka zmian, bez nowej zależności.

## Zakres i stan na dzień

- Stan dokumentacji, regulaminów i kodu z 2026-11-30; każde źródło odczytano tego dnia, chyba że podano inaczej.
- Research wyłącznie na publicznej dokumentacji, schematach, kodzie open source i anonimowych zapytaniach tylko do
  odczytu (7 do AniList, 4 do serwisów mapowań). Bez logowania, tokenów i zapytań o konta.
- Trzy pakiety dowodów zebrali wykonawcy (MAL API, AniList API, istniejące narzędzia i mapowania). Kluczowe
  twierdzenia sprawdzono drugi raz bezpośrednio w źródle: punkt 5 regulaminu AniList i historię jego zmiany,
  ostrzeżenie o limicie 30/min, czasy życia tokenów MAL, metodę PKCE `plain`, cytaty regulaminu MAL i wyłączenie Jikana.
- Statusy: **verified** (źródło pierwotne), **supported** (źródło pośrednie), **conflicted** (źródła się różnią),
  **unknown** (brak dowodu; do próby w etapie 0 planu).

## 1. MyAnimeList API v2

Źródło pierwotne: referencja v2 [M1] (specyfikacja OpenAPI wbudowana w stronę, wersja „2”, „beta ver.”), strona
autoryzacji [M2], regulamin [M3].

### 1.1 Logowanie

| Twierdzenie | Status | Źródło |
|---|---|---|
| Jedyny flow to Authorization Code z PKCE; „Currently, only the `plain` method is supported” | verified | [M2] |
| Access token żyje „One hour”, refresh token „One month”; przykład na tej samej stronie ma `expires_in: 2415600` (około 28 dni) | conflicted | [M2] |
| Odświeżenie: grant `refresh_token`, nowy refresh token ważny miesiąc od wystawienia, stary access token unieważniony | verified | [M2] |
| Typy aplikacji Web, Android, iOS, Other; Other to klient publiczny bez `client_secret`; typu nie da się zmienić po rejestracji | supported | przewodnik moderatora klubu API [M4], forum [M5] |
| `http://localhost` jest poprawnym redirect URI; redirect musi dokładnie pasować do zarejestrowanego | supported (localhost), verified (dokładne dopasowanie) | forum 2023-03-06 [M6], [M2] |
| Nagłówek `X-MAL-CLIENT-ID` wystarcza do publicznych danych (katalog, publiczne listy) bez tokenu użytkownika | verified | [M1], schemat `client_auth` |

### 1.2 Lista i zapis

| Twierdzenie | Status | Źródło |
|---|---|---|
| `GET /users/{user_name\|@me}/animelist`: `status`, `sort` (`list_score`, `list_updated_at`, `anime_title`, `anime_start_date`), `limit` do 1000, `offset`, `fields`, `nsfw` | verified | [M1] |
| `list_status`: `status`, `score` (0–10 całkowite), `num_episodes_watched`, `is_rewatching`, `start_date`, `finish_date`, `priority`, `num_times_rewatched`, `rewatch_value`, `tags`, `comments`, `updated_at` | verified | [M1] |
| Statusy anime: `watching`, `completed`, `on_hold`, `dropped`, `plan_to_watch`; mangi: `reading`, `completed`, `on_hold`, `dropped`, `plan_to_read` | verified | [M1] |
| `PATCH /anime/{id}/my_list_status` dodaje wpis albo zmienia istniejący i „updates only values specified by the parameter”; pola: `status`, `is_rewatching`, `score`, `num_watched_episodes`, `priority`, `num_times_rewatched`, `rewatch_value`, `tags`, `comments` | verified | [M1] |
| Opis zapisu nie wymienia `start_date` ani `finish_date`; czy serwer je przyjmuje | unknown | [M1] |
| Przykład w dokumentacji używa `-X PUT`, definicja mówi `patch` | conflicted | [M1] |
| `DELETE /anime/{id}/my_list_status` przy braku wpisu „does nothing and returns 404 Not Found. So be careful when retrying.” | verified | [M1] |
| Manga: `/users/@me/mangalist`, `PATCH/DELETE /manga/{id}/my_list_status`, pola `num_volumes_read`, `num_chapters_read`, `is_rereading`, `num_times_reread` | verified | [M1] |
| `media_type` mangi rozróżnia `manga`, `manhwa`, `manhua`, `novel`, `one_shot`, `doujinshi`, `oel` | verified | [M1] |
| Parametr `fields` wybiera pola węzła tytułu („Choosing fields”); czy lista zwraca w jednym zapytaniu `mean`, `genres`, `start_season`, `start_date`, `end_date`, `media_type`, `num_episodes`, `main_picture` | supported, do potwierdzenia | [M1] sekcja „Choosing fields”; przykład listy pokazuje tylko `list_status` |
| Lista bez `nsfw=true` może pomijać część tytułów | supported | [M1] opis parametru `nsfw` |

### 1.3 Katalog i statystyki

| Twierdzenie | Status | Źródło |
|---|---|---|
| `GET /anime/season/{year}/{season}` (sort `anime_score` albo `anime_num_list_users`, limit do 500), `GET /anime?q=` (limit do 100), `GET /anime/ranking` | verified | [M1] |
| Szczegóły tytułu: `mean`, `rank`, `popularity`, `genres`, `media_type`, `start_season`, `broadcast`, `studios`, `related_anime`, `related_manga`, `recommendations`, `statistics` (rozkład statusów) | verified | [M1] |
| Obsady, aktorów głosowych, staffu i trailera v2 nie ma w schemacie | verified (dokumentacja) | [M1] |
| `GET /users/@me?fields=anime_statistics`: liczby per status, `num_days_watched`, `num_days`, `num_episodes`, `num_times_rewatched`, `mean_score`; odpowiednika dla mangi nie ma | verified (dokumentacja); działanie conflicted | [M1]; klient Go pisze, że pole „doesn't seem to be” wysyłane [M7] |
| Limit zapytań nie jest opublikowany; tabela kodów: „403 Forbidden - DoS detected etc.”; regulamin zastrzega limity bez liczb | verified (brak liczby) | [M1], [M3] §6 |

### 1.4 Regulamin MAL („API License and Developer Agreement”, ostatnia zmiana 2019-08-08)

- §2(a): „You may not share your Client ID with any third party, must keep your Client ID and all log-in information
  secure” [M3, verified]. Skutek: Client ID nie trafia do publicznego repozytorium; właściciel rejestruje własną
  aplikację i wpisuje jej ID lokalnie.
- §3(c): danych użytkowników nie wolno trzymać po stronie serwera aplikacji, ale wolno „only for the period of time
  reasonably necessary for the proper functioning of Your Applications … store such information and content on the
  client-side of Your Applications” [M3, verified]. Lokalna kopia listy do pracy offline mieści się w tym zdaniu przy
  rozsądnej interpretacji; trwałe archiwum ponad potrzebę działania nie. To interpretacja, nie opinia prawna.
- §4(i): zakaz „data scraping, web scraping, web harvesting” [M3, verified]. Danych, których API nie daje, nie wolno
  brać ze strony MAL, także przez scraper pośredni.
- §1(i): aplikacje „personal, educational, open source” są niekomercyjne [M3, verified].

## 2. AniList GraphQL

Źródło pierwotne: repozytorium dokumentacji `AniList/docs` (źródło stron docs.anilist.co, HEAD `03281c0`
z 2026-08-18) [A1–A3], schemat sprawdzony introspekcją na żywo [A4]. Strony docs.anilist.co zwróciły 403 przy
pobraniu automatycznym, dlatego czytano ich źródło.

### 2.1 Logowanie

| Twierdzenie | Status | Źródło |
|---|---|---|
| Authorization Code i Implicit Grant; Implicit nie wymaga `client_secret`, token wraca we fragmencie URL | verified | [A1] |
| „Access tokens provide (almost) full access to a user's data”; zakresów brak | verified | [A1] |
| Token ważny „1 year”; „Refresh tokens are not currently supported” | verified | [A1] |
| Redirect może być „any valid URI, including custom URI schemes”; istnieje redirect `https://anilist.co/api/v2/oauth/pin`, który pokazuje token do skopiowania, dla obu grantów | verified | [A1] |
| `http://localhost` jako redirect nie jest nazwany wprost | supported | [A1] |
| Token to JWT; z pola `sub` można odczytać ID użytkownika, z `exp` termin ważności | verified (`sub`), wniosek (`exp`, standard JWT) | [A1] |

### 2.2 Lista i zapis

| Twierdzenie | Status | Źródło |
|---|---|---|
| `MediaListCollection(userId, type: ANIME\|MANGA, chunk, perChunk ≤ 500)` z `hasNextChunk`; zwraca najwyżej 11 000 ostatnio zmienionych wpisów | verified | [A2], [A4] |
| Zalogowanie nie wskazuje użytkownika: trzeba podać `userId` z `Viewer` | verified | [A2] |
| Wpisy z `hiddenFromStatusLists` są tylko na listach własnych (`customLists`) i nie wolno ich pominąć | verified | [A2] |
| Pola `MediaList`: `id`, `mediaId`, `status`, `score(format)`, `progress`, `progressVolumes`, `repeat`, `priority`, `private`, `notes`, `hiddenFromStatusLists`, `customLists`, `startedAt`, `completedAt`, `updatedAt`, `createdAt` | verified | [A4] |
| `SaveMediaListEntry` tworzy wpis bez `id` albo zmienia wpis z `id`; `scoreRaw` ma stałą skalę 0–100 | verified | [A2], [A4] |
| Czy pominięte argumenty `SaveMediaListEntry` zostają bez zmian (`notes`, `private`, `customLists`) | unknown | brak zdania w dokumentacji |
| `DeleteMediaListEntry(id)`; `UpdateMediaListEntries` zmienia wiele wpisów na te same wartości | verified | [A4] |
| `MediaListStatus`: `CURRENT`, `PLANNING`, `COMPLETED`, `DROPPED`, `PAUSED`, `REPEATING`; `ScoreFormat`: `POINT_100`, `POINT_10_DECIMAL`, `POINT_10`, `POINT_5`, `POINT_3` | verified | [A4] |
| Brak filtra po `updatedAt`; jest sortowanie `UPDATED_TIME_DESC` | verified (brak w argumentach) | [A4] |
| Błędy walidacji przychodzą w `errors` także przy HTTP 200 | verified | [A2] |

### 2.3 Katalog i statystyki

| Twierdzenie | Status | Źródło |
|---|---|---|
| `Media` ma `idMal`, `season`, `seasonYear`, `format`, `countryOfOrigin`, `genres`, `tags`, `meanScore`, `weightedScore`, `trailer { id site thumbnail }`, `relations`, `characters { edges { role voiceActors(language) } }`, `staff`, `studios`, `recommendations`, `stats { scoreDistribution statusDistribution }`, `nextAiringEpisode` | verified | [A4] |
| `averageScore` jest oznaczone jako przestarzałe („Use weightedScore”) | verified | [A4] |
| `Page.media` filtruje po `season`, `seasonYear`, `format_in`, `genre_in`, `tag_in`, `countryOfOrigin`, `idMal_in`, `search`; zapytanie sezonu na żywo zwróciło trailery i `nextAiringEpisode` | verified | [A4], zapytanie 2026-11-30 |
| `pageInfo.total` i `lastPage` są niedokładne; stronicować wolno tylko po `hasNextPage` | verified | [A2], na żywo `total: 5000` |
| Manhwa to `format: MANGA` z `countryOfOrigin: KR` | verified | zapytanie na żywo |
| `voiceActors` zwróciło `null` dla pierwszej postaci jednego tytułu | supported (1 próba) | zapytanie na żywo |
| `User.statistics.anime/manga`: `count`, `meanScore`, `minutesWatched`, `episodesWatched`, `chaptersRead`, `volumesRead`, `statuses`, `scores`, `genres`, `formats` | verified (schemat) | [A4] |

### 2.4 Limity

- Dokumentacja: „The API is currently in a degraded state and is limited to **30 requests per minute**. This is a
  temporary measure until the API is fully restored.” [A3, verified]. Stan obowiązuje co najmniej od 2024-09-01.
- Nagłówek `X-RateLimit-Limit: 30` w każdej odpowiedzi 2026-11-30 [na żywo, verified]. Po przekroczeniu minuta
  blokady, `429`, `Retry-After`, `X-RateLimit-Reset`; jest też limiter serii bez podanych liczb [A3].
- AniShift już liczy ten limit: `SEARCH_BUDGET` w `anishift/services/catalog/anilist.py` i `RequestControl` w
  `anishift/services/http_requests.py` (dostawca `anilist`). Lista i katalog dzielą ten sam limit 30/min.

### 2.5 Regulamin AniList

Tekst z `docs/guide/terms-of-use.md`, commit `03281c0` z 2026-08-18 [A5, verified]:

1. „Free for non-commercial usage.”
2. „Using the AniList API as a backup or data storage service is strictly prohibited.”
3. „**Hoarding** or mass collection of data from the AniList API is strictly prohibited.”
4. Nazwa aplikacji z „AniList” wymaga dopisku „UNOFFICIAL” albo „for AniList”.
5. „Use of the AniList API within competing, non-complementary services of the same nature is prohibited. This
   includes, but is not limited to, anime and manga list or tracker services. The restriction applies to all data
   provided through the API, including both user data and media data.”

Poprzednia wersja punktu 5 pozwalała na zgodę „on request if they provide significant sustained integration/syncing
with the AniList API and AniList user accounts”. Commit `03281c0` ją usunął; jego wiadomość brzmi „Please stop emailing
me. No you can't use the API.” [A5, verified]. Granicy między klientem listy AniList a konkurencyjnym trackerem
regulamin nie definiuje (unknown). Wcześniejszą interpretację punktów 2–3 dla lokalnej kopii zapisano w
`docs/work/12-catalog-fallback/specification.md`, D1.

## 3. Jikan

- Publiczne API wyłączono: „Jikan public API was discontinued as of October 1, 2026” (issue `jikan-me/jikan-rest#613`,
  2026-10-10) [J1, verified]. `api.jikan.moe/v4/anime/1` nie odpowiedziało 2026-11-30 [na żywo].
- Jikan od 2022-05-01 nie miał też list użytkowników [J2, verified]. Pozostaje tylko własna instancja, czyli scraper
  MAL, sprzeczny z §4(i) regulaminu MAL. Wniosek: Jikan odpada, co potwierdza też
  `docs/work/12-catalog-fallback/research.md` §4.2.

## 4. Mapowanie identyfikatorów

| Twierdzenie | Status | Źródło |
|---|---|---|
| AniList `Media.idMal` istnieje dla anime i mangi; `Page(media(idMal_in: [...]))` zwraca odpowiedniki partiami po 50 | verified (pole i argument) | [A4], zapytanie na żywo |
| Pokrycie `idMal` dla mangi (liczba) | unknown | `total` jest niedokładne |
| ani.zip `mappings?anilist_id=154587` zwraca `mal_id: 52991`; ARM `ids?source=anilist&id=154587` zwraca `myanimelist: 52991` i działa w obie strony | verified | zapytania na żywo |
| ARM, ani.zip, Fribb i manami obejmują tylko anime; narzędzia do mangi używają innych źródeł (Hato, MangaBaka) | verified (README, kod) | [S4], [S6] |

Wniosek: do listy właściciela wystarczy `idMal` z AniList, partiami po 50, dla anime i mangi. Wpis bez odpowiednika
albo z kilkoma odpowiednikami wymaga ręcznego przypisania. ani.zip i ARM AniShift już używa do odcinków; do list nie
są potrzebne.

## 5. Jak robią to istniejące narzędzia

| Narzędzie | Model | Konflikty | Usuwanie | Tokeny | Źródło |
|---|---|---|---|---|---|
| Taiga (Windows) | lokalna kopia jednego serwisu + kolejka zmian; v2 w SQLite: jeden wiersz kolejki na tytuł, `retry_count`, `last_error` | najpierw wysyła kolejkę, potem lista z serwera nadpisuje lokalną | tombstone `pending_delete`, usunięcie po potwierdzeniu serwera | jawny plik ustawień; MAL przez PKCE bez sekretu | [S1] |
| Trackma | pliki kolejki i cache per konto; scalanie zmian jednego wpisu | „process the queue first before overwriting the list” | kolejka `delete` | plik `pickle` 0600; sekret AniList w publicznym kodzie | [S2] |
| MAL-Sync | jeden aktywny serwis jako źródło prawdy | brak (unknown dla ListSync) | — | ustawienia rozszerzenia | [S3] |
| anilist-mal-sync | wsadowo, jeden kierunek na uruchomienie, `--dry-run` | „the source service always wins” | nigdy | plik JSON; własne aplikacje OAuth użytkownika, redirect `localhost:18080` | [S4] |
| ani-sync | jawne `--source`/`--target`, opcja `no_downgrade` | kierunek | „never deletes entries” | systemowy keyring | [S5] |

Pułapki z ich zgłoszeń, istotne dla projektu:

- Taiga #1278 (2026-11-07): nieudane odświeżenie tokenu zostawia kolejkę „w trakcie” do restartu, a odrzucony
  najstarszy element blokuje wszystkie następne [S1, verified opis zgłoszenia].
- anilist-mal-sync: `REPEATING` mapowane na `watching` z `TODO`, więc powtórka ginie [S4, verified].
- Oceny są stratne między skalami: MAL 0–10 całkowite, AniList 0–100. Wpis 73 na AniList po drodze do MAL (7) i z
  powrotem (70) zmienia się bez działania użytkownika (wniosek z kodu [S3], [S4]).

## 6. Co AniShift już ma

| Element | Gdzie | Użycie dla list |
|---|---|---|
| Klient AniList z budżetem, zapytaniami partiami po 50 i okładkami `extraLarge` | `anishift/services/catalog/anilist.py` | katalog sezonu, szczegóły tytułu, mapowanie `idMal_in`, okładki wpisów listy |
| Kontrola zapytań z dostawcami, cooldownem i `Retry-After` | `anishift/services/http_requests.py` (`RequestControl`, `_PROVIDERS`) | dopisać MAL jako dostawcę; lista AniList dzieli limit z katalogiem |
| Okładki: cache `config/covers/`, kodowanie SIXEL w tle, slot obok tabeli, który idzie za kursorem albo myszą | `services/catalog/covers.py`, `cli/interactive/covers.py`, `anime_view._layout` | podgląd okładki w Liście bez nowego mechanizmu |
| Biblioteka per wpis AniList (`LibrarySet.anilist_id`, poziom tytułów i odcinków) | `application/library.py`, `cli/interactive/state_library.py` | oznaczanie obejrzanych z odcinka |
| Szkic subskrypcji z listą wyemitowanych odcinków do zaznaczenia | `cli/interactive/subscription_texts.subscription_draft` | „subskrybuj z Listy” od następnego odcinka do obejrzenia |
| Logowanie z Ustawień w osobnym wątku z komunikatem wyniku (ElevenReader) | `cli/interactive/settings.py` (`_start_sign_in`) | logowanie MAL i AniList |
| Pole tekstowe maskujące sekrety, atomowy zapis `.env` | `cli/interactive/text_input.py`, `config/env_file.py` | Client ID i wklejany token AniList |
| Katalog prywatny zawężony do bieżącego konta (`icacls`) | `anishift/platform/private_dir.py` | katalog tokenów |
| Rezydent jako jedyny autor stanu, IPC z `command_id` i receipt | `application/automation.py`, `cli/resident.py` | wzorzec dla właściciela list |
| Wersjonowany stan z jednorazowymi skryptami migracji | `application/control.py` (`WATCH_STATE_SCHEMA_VERSION = 7`), `watch_state.py` | ten sam wzorzec dla `config/lists/` |

Ograniczenie z workstreamu 18: miniaturę okładki w każdym wierszu tabeli odrzucono, bo obrazu SIXEL nie da się
przyciąć przy przewijaniu, a kodowanie jednej okładki trwa 166–655 ms
(`docs/work/18-library-titles-covers/research-covers.md` §4 i §7).

## 7. Warianty architektury

| Wariant | Opis | Mocne strony | Słabe strony |
|---|---|---|---|
| A. Własna baza jako źródło prawdy | AniShift trzyma pełną listę, MAL i AniList to kopie | jedna prawda w AniShift, proste statystyki, praca offline | wprost w zakazie AniList pkt 2 i 5; MAL §3(c) zezwala tylko na kopię „reasonably necessary”; trzy miejsca do uzgadniania; edycje z telefonu na MAL lub AniList trzeba i tak scalać |
| B. MAL główny, AniList lustro, lokalna kopia robocza (rekomendowany) | listy żyją w serwisach; AniShift ma kopię do pracy offline i kolejkę; każdą zmianę wysyła do obu; przy odświeżeniu wyrównuje różnice | zgodny z modelem Taigi i Trackmy; mieści się w MAL §3(c); AniShift jest klientem obu serwisów; po wyłączeniu AniList działa dalej z samym MAL | potrzebna reguła konfliktu i usunięć; limit AniList 30/min dzielony z katalogiem; ryzyko pkt 5 AniList maleje, ale nie znika |
| C. Tylko MAL; AniList ręcznie | AniShift edytuje MAL, AniList właściciel aktualizuje importem XML na stronie AniList | najmniej kodu i ryzyka regulaminowego | nie spełnia życzenia „AniList aktualizuje się sam” |
| D. Jednokierunkowe lustro MAL → AniList | jak B, ale zmiany z AniList nie wracają do MAL | prosta reguła „źródło wygrywa” | edycja w aplikacji AniList na telefonie zostanie nadpisana |

Wariant B różni się od D tylko regułą przy odświeżeniu; wybór między nimi to decyzja D-04 specyfikacji.

Przeciwwskazania wspólne dla wszystkich wariantów: limit AniList, brak opublikowanego limitu MAL, stratne oceny i
regulamin AniList. Najpierw trzeba rozstrzygnąć decyzje D-01–D-03 i potwierdzić próbą niewiadome z sekcji 9; bez tego
kod oparłby się na założeniach.

## 8. Ryzyka

| Ryzyko | Rozpoznanie | Reakcja |
|---|---|---|
| AniList uzna AniShift za konkurencyjny tracker i odbierze dostęp klientowi, zablokuje konto albo IP | 403, komunikat o wyłączeniu, odrzucony token | wyłącznik synchronizacji AniList, Lista oparta na danych MAL; blokada IP wyłącza też anonimowy katalog (wyszukiwanie, subskrypcje, rozpoznanie Biblioteki, okładki), więc zostaje tylko tryb awaryjny z planu 12, jeśli powstanie |
| Każdy zapis listy AniList tworzy aktywność na profilu | `UserOptions.disabledListActivity` w schemacie; brak argumentu w `SaveMediaListEntry` (introspekcja 2026-12-01) | właściciel wyłącza aktywność list przed pierwszą synchronizacją (specyfikacja D-06) |
| MAL zmieni API bez zapowiedzi (w 2018 wyłączył API nagle, [S7]) | nowe kody błędów, brak pól | opcjonalne pola czytane defensywnie, błąd zgłaszany zamiast cichego pominięcia |
| Brak opublikowanego limitu MAL | 403 „DoS detected”, 429 | zapytania szeregowo, najwyżej 1 na sekundę, cooldown jak dla innych dostawców |
| Wspólny limit AniList 30/min | wyszukiwanie zwalnia w czasie pierwszej synchronizacji | lista dostaje osobny budżet niższy niż limit i ustępuje katalogowi |
| Stratne oceny między skalami | zmiany ocen bez działania właściciela | porównanie w jednej skali; AniList ustawiony na `POINT_10` (D-06) |
| Wygasły token w trakcie kolejki | 401 | kolejka staje z komunikatem „zaloguj ponownie”, nie wisi w stanie „w trakcie” |
| Pomylone konto (inny login niż przy poprzedniej synchronizacji) | inne ID użytkownika w tokenie | odmowa synchronizacji do potwierdzenia przez właściciela |

## 9. Niewiadome do rozstrzygnięcia próbą (etap 0 planu)

1. Czy lista MAL zwraca w jednym zapytaniu pola tytułu potrzebne w wierszu Listy (`mean`, `genres`, `start_season`,
   `start_date`, `end_date`, `media_type`, `num_episodes`, `main_picture`).
2. Czy `anime_statistics` działa na serwerze.
3. Prawdziwy czas życia tokenów MAL (godzina i miesiąc czy około 28 dni).
4. Czy MAL przyjmuje redirect `http://127.0.0.1:<port>`, a jeśli nie, czy działa `http://localhost:<port>` z
   zarejestrowanym portem (i na który adres pętli zwrotnej idzie przeglądarka).
5. Czy `SaveMediaListEntry` bez części argumentów zostawia `notes`, `private` i `customLists` bez zmian.
6. Zapis `scoreRaw` przy formacie właściciela na AniList.
7. Czy MAL przy `num_watched_episodes` równym liczbie odcinków sam zmienia status na `completed`.
8. Pokrycie `idMal` dla listy właściciela (anime i manga), liczbowo, bez nazw tytułów.
9. Czy MAL przyjmuje `start_date` i `finish_date` w zapisie.
10. Jak MAL i AniList zapisują `updated_at` (strefa, rozdzielczość) i czy zapis przez API go zmienia.
11. Czy AniList przyjmuje kilka mutacji `SaveMediaListEntry` z aliasami w jednym żądaniu i jak liczy je limit.
12. Czy wyłączenie aktywności list na AniList (`options.disabledListActivity`) rzeczywiście pomija wpis aktywności przy
    zapisie przez API.
13. Czy zmiana listy przez API MAL pojawia się w „ostatnich aktualizacjach” profilu MAL.
14. Host CDN i typowy rozmiar okładki `main_picture` MAL.
15. Czy istnieją eksport listy MAL (XML), eksport listy AniList i import XML z MAL na AniList.
16. Czy odpowiedzi zapisu (`PATCH` MAL zwraca `my_list_status`, `SaveMediaListEntry` zwraca `MediaList`) niosą
    wartości faktycznie zapisane, łącznie z automatyczną zmianą statusu i zaokrągleniem oceny.
17. Odczyt jednego wpisu listy przed zmianą: kształt odpowiedzi MAL `GET /anime|manga/{id}?fields=my_list_status` i
    AniList `MediaList(userId, mediaId)` dla tytułu na liście i dla tytułu spoza listy (brak pola `my_list_status`,
    `null` albo błąd „Not Found” w `errors`, kod HTTP), czy niosą `updated_at` w tej samej postaci co odczyt listy, i
    koszt zapytania AniList w limicie.

## Źródła

- [M1] MyAnimeList API v2 reference, https://myanimelist.net/apiconfig/references/api/v2 (specyfikacja OpenAPI w
  stronie, wersja „2”), odczyt 2026-11-30.
- [M2] MyAnimeList authorization, https://myanimelist.net/apiconfig/references/authorization, odczyt 2026-11-30.
- [M3] MyAnimeList API License and Developer Agreement, „Last Modified: August 8, 2019”,
  https://myanimelist.net/static/apiagreement.html, odczyt 2026-11-30.
- [M4] Przewodnik moderatora klubu API MAL, https://myanimelist.net/blog/ZeroCrystal, odczyt 2026-11-30.
- [M5] Forum MAL, https://myanimelist.net/forum/message/60163774?goto=topic (2020-07-07), odczyt 2026-11-30.
- [M6] Forum MAL, https://myanimelist.net/forum/message/69394414?goto=topic (2023-03-06), odczyt 2026-11-30.
- [M7] nstratos/go-myanimelist, https://pkg.go.dev/github.com/nstratos/go-myanimelist/mal, odczyt 2026-11-30.
- [A1] AniList docs, `docs/guide/auth/` w https://github.com/AniList/docs (HEAD `03281c0`), odczyt 2026-11-30.
- [A2] AniList docs, przewodniki list, błędów i stronicowania w tym samym repozytorium, odczyt 2026-11-30.
- [A3] AniList docs, `docs/guide/rate-limiting.md`, odczyt 2026-11-30; historia: commit `0651876` z 2025-08-16.
- [A4] Introspekcja schematu https://graphql.anilist.co oraz zapytania publiczne bez tokenu, 2026-11-30.
- [A5] AniList docs, `docs/guide/terms-of-use.md`, commit `03281c0` z 2026-08-18, odczyt 2026-11-30.
- [J1] jikan-me/jikan-rest#613, „Public API Discontinuation [1st Oct, 26]”,
  https://github.com/jikan-me/jikan-rest/issues/613, odczyt 2026-11-30.
- [J2] Jikan v4 OpenAPI, https://raw.githubusercontent.com/jikan-me/jikan-rest/master/storage/api-docs/api-docs.json
  (endpointy list oznaczone `deprecated`, „discontinued since May 1st, 2022”), odczyt 2026-11-30.
- [S1] erengy/taiga, master `520d10f` (`src/media/library/queue.cpp`, `src/sync/sync.cpp`), develop `6d94369`
  (`src/sync/queue.cpp`, `src/resources/sql/`), issue #1278, odczyt 2026-11-30.
- [S2] z411/trackma `5e552d6` (`trackma/data.py`, `libanilist.py`, `libmal.py`, `accounts.py`), odczyt 2026-11-30.
- [S3] MALSync/MALSync `9a7c333` (`src/_provider/*`), odczyt 2026-11-30.
- [S4] bigspawn/anilist-mal-sync `c3a9c82` (README, `score.go`, `anime.go`, `mapping_sources.go`), odczyt 2026-11-30.
- [S5] Gilfaro/ani-sync `98301b9` (README, `src/sync.rs`, `src/storage.rs`), odczyt 2026-11-30.
- [S6] Mapowania: https://api.ani.zip/mappings, https://arm.haglund.dev/api/v2/ids, https://github.com/Fribb/anime-lists,
  https://github.com/manami-project/anime-offline-database, odczyt 2026-11-30.
- [S7] ryukinix/mal#100 (wyłączenie API MAL w maju 2018), https://github.com/ryukinix/mal/issues/100, odczyt 2026-11-30.
- Repozytorium AniShift @ `70e90d31`: pliki wskazane w sekcji 6.
