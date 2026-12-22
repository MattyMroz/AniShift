---
kind: plan
status: accepted
baseline: main @ bb03252a
created: 2026-10-25
updated: 2026-12-22
---

# Plan: zapisane dane AniList zastępują AniList w czasie awarii

## 1. Cel

Wdrożyć `specification.md` (W1–W13) najmniejszą zmianą: plikowa kopia ostatniej udanej odpowiedzi AniList o franczyzie
i harmonogramie każdego wpisu, używana przez klienta AniList tylko wtedy, gdy AniList zawiedzie. Panel i log mówią, że
działa kopia.

## 2. Rezultat użytkownika

Przy kolejnej awarii AniList subskrypcje nadal znajdują i pobierają odcinki, lista odcinków ma terminy, znane wpisy
się otwierają, a panel pokazuje „AniList nie odpowiada · dane z 21.10 17:14”.

## 3. Warunki końcowe

- [ ] W1–W13 mają testy, które przechodzą (§10).
- [ ] Przy działającym AniList istniejące testy przechodzą bez zmiany liczby żądań.
- [ ] Bramki z root `AGENTS.md` przechodzą.
- [ ] Właściciel przeszedł checkpoint w panelu (§9).

## 4. Nie-cel

Brak drugiego dostawcy danych, brak cache z TTL przy działającym AniList, brak zmiany klucza `anilist_id`, schematu
stanu i klasyfikacji H1.

## 5. Authority i baseline

| Źródło | Rola |
|---|---|
| `specification.md` | wymagania, zakazy, decyzje D1–D6 |
| `dependency-map.md` | stan kodu z 2026-10-25, zmiany od tego czasu i dowód awarii |
| `research.md` | uzasadnienie wariantu, odrzucone alternatywy |
| root `AGENTS.md`, `anishift/application/AGENTS.md`, `anishift/services/catalog/AGENTS.md`, `anishift/cli/AGENTS.md`, `tests/AGENTS.md` | reguły repo |
| skille `simple`, `coding` z `references/python.md` | standard kodu |

**Baseline:** `main` @ `bb03252a` (2026-12-22). Pierwszą wersję planu sprawdzono z tym kodem; różnice stoją w
`dependency-map.md`, „Zmiany od 4365a51”.

## 6. Stan aktualny

### 6.1 Zachowanie i luka

- Każda operacja AniList przy awarii kończy się `TitleCatalogError` `TITLE_CATALOG_FAILED`; nie ma żadnej trwałej
  kopii.
- Pamięć `_Remembered` trzyma graf i harmonogram 900 s; po jej wygaśnięciu albo restarcie każda operacja potrzebuje
  AniList.
- Sprawdzenie subskrypcji zawodzi na grafie w `AcquisitionService._episode_request`, choć ani.zip i źródła wydań
  działają.
- Seria i numer sezonu w Bibliotece pochodzą ze zbiorczego `library_graph`, a nazwa pobranego pliku z
  `AcquisitionService.episode_name`; w awarii pierwsza znika, a druga czeka („Czeka na AniList”).
- Log nie zapisuje powodu ani statusu porażki AniList.

### 6.2 Reuse

| Element | Symbol | Co wykorzystać |
|---|---|---|
| Parser i walidator grafu | `parse_franchise_page`, `_merge_page`, `franchise_traversal` | zapis to surowy węzeł z odpowiedzi, a odczyt idzie tą samą pętlą i tym samym parserem co odpowiedź na żywo |
| Parser harmonogramu | `_schedule_page` | zapis to surowe strony odpowiedzi |
| Dekoder kandydata | `candidate_from_node`, `graph_prequels` | W4, W5 |
| Normalizacja tytułów | `normalize_series` | dopasowanie hasła w W4 |
| Zapis atomowy | wzorzec pliku tymczasowego i `replace` | plik tymczasowy w tym samym katalogu |
| Krótka data w panelu | `subscription_texts._when` | format `dd.mm HH:MM` |
| Wiersz statusu Subskrypcji | `subscription_warning`, `_adopt_subscriptions`, `subscriptions_list` | W9 |
| Odmowy subskrypcji | `_SUBSCRIPTION_REFUSALS`, `state_texts._SUBSCRIPTION_PROBLEMS` | powód D2 |

## 7. Zakres

### In scope

- `services/catalog/saved.py` (nowy): pliki kopii jednego rodzaju odpowiedzi.
- `services/catalog/outage.py` (nowy): `SavedAniListCatalog`, czyli `AniListCatalog` z kopią.
- `services/catalog/anilist.py`: pętle odczytu grafu, Biblioteki i harmonogramu jako funkcje nad „podaj stronę”; log
  porażki żądania (W12).
- `services/http_requests.py`: wspólna klasa bazowa dwóch odmów, przy których żądanie nie wyszło.
- Pola `as_of` w `FranchiseGraph`, `Franchise`, `SeasonAiring`, `TitleCandidate` oraz `catalog_as_of` w `EpisodeListing`.
- `application/acquisition.py`: przekazanie `as_of`, kopia harmonogramu przy cooldownie.
- `application/catalog_outage.py` (nowy): które subskrypcje sprawdzono na kopii i jeden raport na rundę.
- `application/automation.py`: tylko wywołania; `subscription_targets.merge_listing`: W13.
- Panel: notki i wiersz statusu D6, odmowa D2.
- `paths.py`, `bootstrap.py`, `config/README.md`, `AGENTS.md` katalogu, aplikacji i korzenia, `docs/ideas.md`,
  `docs/README.md`.

### Forbidden

- Rejestr silników, `engines/` lub wybór dostawcy w `services/catalog`; nowa zależność, edycja `pyproject.toml`.
- Zmiana `WATCH_STATE_SCHEMA_VERSION`, kluczy stanu, golden H1, `episode_identity.py`.
- Odczyt kopii zamiast żądania, gdy AniList odpowiada; pobieranie z wyprzedzeniem.
- Zmiana plików w `config/`, `workspace/` właściciela i jego rezydenta; testy działają w `tmp_path`.
- Logowanie hasła wyszukiwania, ścieżek absolutnych, `ErrorContext.details`, treści odpowiedzi.

### Deferred

- Kalendarz Shikimori (D4), TTL dla oszczędności żądań.

### Zatrzymaj się i wróć po decyzję, gdy

- zmiana wymaga podbicia schematu stanu, zmiany IPC bez wartości domyślnych albo zmiany golden H1;
- istniejący test koduje kontrakt sprzeczny z W2–W7 (nie wolno go osłabiać).

## 8. Target design

### 8.1 Odpowiedzialności

| Element | Odpowiada za | Nie odpowiada za |
|---|---|---|
| `SavedAnswers` | pliki jednego rodzaju: zapis, odczyt, limit, wyszukanie plików wspominających wpis | znaczenie treści |
| `AniListCatalog` | żądania i log porażki z powodem i statusem | kopię |
| `SavedAniListCatalog` | kiedy zapisać, kiedy użyć kopii, `as_of`, log użycia kopii | wyświetlanie |
| `AcquisitionService` | przekazanie `as_of` do listy; kopii nie pamięta jako świeżych danych | format plików |
| `CatalogOutage` | które subskrypcje sprawdzono na kopii, jeden raport na rundę | `WatchState` (bez zmian) |
| panel | teksty W8, W9, D3 | — |

### 8.2 Co zapisujemy

Jeden plik na wpis i rodzaj w `config/watch/catalog/`:

```text
franchise-<id>.json, schedule-<id>.json
{"query": "<skrót zapytania>", "saved_at": "<ISO 8601 UTC>", "answer": ...}
franchise.answer: surowy węzeł wpisu z odpowiedzi AniList (głębokość 3) albo null, gdy AniList go nie zna
schedule.answer:  lista surowych stron harmonogramu
```

- Ten sam węzeł zapisuje odczyt wpisu, rozwinięcie jego łańcucha i zbiorczy odczyt Biblioteki. Jedna kopia obsługuje
  więc subskrypcje, listę odcinków, nazwy plików i nazwy serii (W10).
- Odczyt odtwarza graf tą samą pętlą i tym samym parserem co odpowiedź na żywo, więc kolejność węzłów, krawędzie i
  synonimy (`named_season`, `own_season`) są identyczne. Osobnego formatu grafu i osobnego walidatora nie ma.
- `query` to skrót tekstu zapytania. Gdy zapytanie zmieni pola, stara kopia przestaje się liczyć i sama się odnawia.
- Zapis następuje po udanym parsowaniu; błąd zapisu i nieczytelny plik są logowane i znaczą „brak kopii”.
- `SAVED_ANSWERS = 256` plików na rodzaj; po zapisie znikają najdawniej zapisane.

### 8.3 Kiedy używamy kopii

```text
franchise(id), airing_schedule(id):
  przerwa po porażce trwa i kopia jest -> kopia, bez żądania
  żądanie udane -> zapis, dane na żywo, koniec przerwy
  żądanie nieudane -> przerwa OUTAGE_PAUSE_S = 60 s; kopia albo pierwotny błąd
search, prequel_episodes, library_graph: zawsze najpierw żądanie, po porażce kopia albo pierwotny błąd
```

- Przerwa zastępuje „zapamiętaj kopię na 900 s” z pierwszej wersji planu. Bez niej runda 20 subskrypcji przy
  milczącym AniList czeka 40 razy po 20 s, a kopia w pamięci blokowałaby dodanie subskrypcji długo po powrocie AniList.
- Odpowiedź 404 z `Media: null` znaczy, że AniList działa i nie zna wpisu: kończy przerwę i nie sięga po kopię. Strona
  franczyzy pomija usunięty wpis bez błędu, więc jej brak rozstrzyga jedno pytanie o sam wpis. Każde inne 404 to awaria.
- Odmowa, przy której żądanie nie wyszło (cooldown, wyczerpany budżet), nie zaczyna przerwy; kopia służy wtedy tylko
  temu odczytowi (W2).
- Dobrej kopii nie zastępuje brak danych: `null` powstaje tylko tam, gdzie kopii nie ma, a harmonogram bez odcinków nie
  nadpisuje zapisanych dat.
- Graf wpisu bez własnego pliku: najniższy zapisany wpis, którego drzewo go zawiera i z którego łańcuch rozwija się do
  końca (W3).
- `as_of` to najstarsza chwila zapisu wśród użytych plików.

### 8.4 Aplikacja

- `_franchise_graph` i `_schedule` nie zapamiętują kopii jako świeżej; graf z kopii zostaje w pamięci tylko jako
  nieświeży. `_schedule` w trakcie cooldownu bierze kopię przez `saved_schedule`, bez wołania katalogu.
- `EpisodeListing.catalog_as_of` to starsza z chwil grafu i harmonogramu; `schedule_warning` zostaje tylko bez
  harmonogramu na żywo i w kopii.
- `merge_listing` na kopii dodaje i przesuwa cele, ale niczego nie wycofuje, nie zmienia statusu katalogu i nie kończy
  przeglądu (W13).
- `subscription_add` odmawia `subscription_catalog_saved`, gdy lista albo franczyza ma chwilę zapisu (D2).
- `CatalogOutage` pamięta chwilę zapisu na subskrypcję (tylko w pamięci), oddaje najstarszą wśród niewstrzymanych do
  `subscriptions_list` i raz na rundę loguje „Subscriptions checked on saved AniList data”.
- Subskrypcja sprawdzona na kopii wraca po `RECHECK_AFTER = 15 min`, nie po dobie, bo inaczej wiersz „AniList nie
  odpowiada” stałby do doby po powrocie AniList. Serie Biblioteki z kopii wracają tak samo, aż odpowie AniList.

### 8.5 Panel

- Lista odcinków i widok wpisów: „AniList nie odpowiada · dane z 21.10 17:14”.
- Subskrypcje: „AniList nie odpowiada · subskrypcje działają na danych z 21.10 17:14”; kolejność problem → kopia → tryb
  próbny.
- Wyniki wyszukiwania: „AniList nie odpowiada · wyniki tylko z zapisanych tytułów”.
- Odmowa D2: „AniList nie odpowiada · nową subskrypcję dodasz po powrocie AniList”.

### 8.6 Edge cases i awarie

| Przypadek | Oczekiwane zachowanie |
|---|---|
| AniList działa | bez odczytu kopii, zapis po sukcesie, wyniki bez `as_of` |
| Awaria, brak kopii | błąd i teksty jak dziś |
| Cooldown 429 | harmonogram z kopii, katalog nie wołany |
| Wpis tylko w grafie innego korzenia | graf korzenia, gdy łańcuch wpisu kompletny |
| Plik uszkodzony, inne zapytanie, zła nazwa | brak kopii |
| `replace` rzuca `PermissionError` | brak zapisu, log, wynik operacji bez zmian |
| Dwa wątki zapisują ten sam wpis | plik czytelny, jeden z wyników |
| Ponad 256 plików rodzaju | usunięte najdawniej zapisane |
| Wyszukiwanie w awarii bez trafień | błąd `TITLE_CATALOG_FAILED`, nie „Nie znaleziono tytułu” |
| Nowa subskrypcja na kopii | odmowa `subscription_catalog_saved` |
| Późniejszy sezon w awarii | ta sama nazwa pliku co na żywo |
| Powrót AniList | najpóźniej po 60 s dane na żywo; wiersz Subskrypcji znika po ich ponownym sprawdzeniu |

## 9. Fazy

1. `saved.py`, `outage.py`, log porażki w `anilist.py`, `paths.py`; testy `tests/services/catalog/test_saved.py` i
   `test_outage.py`. Pomiar wyszukiwania przy 256 kopiach największego nagrania.
2. `acquisition.py`, `catalog_outage.py`, `merge_listing`, owner, `bootstrap.py`; test z #64 czerwony przed zmianą i
   zielony po niej.
3. Panel i jego testy.
4. Dokumenty.

**Human checkpoint (po bramkach, przed wejściem):**

```text
Uruchom: zamknij swój AniShift; z brancha uruchom `uv run anishift`, poczekaj na pierwszą rundę subskrypcji
         (zapełnia kopię w config/watch/catalog/).
Zrób:    awarię symuluje wpis `127.0.0.1 graphql.anilist.co` w `C:\Windows\System32\drivers\etc\hosts`
         (wymaga uprawnień administratora, po zmianie `ipconfig /flushdns`; usuń wpis po teście)
         albo poczekaj na rzeczywistą awarię. Otwórz Subskrypcje, potem Anime → wpis subskrypcji → odcinki,
         potem wyszukaj znany tytuł i tytuł, którego nigdy nie otwierałeś.
Oczekiwany rezultat: wiersz statusu Subskrypcji i notki z datą zapisu; lista odcinków z terminami;
         znany tytuł znaleziony z notką „wyniki tylko z zapisanych tytułów”; nieznany → „AniList nie odpowiada”.
```

## 10. Strategia dowodu

| Twierdzenie | Kontrola |
|---|---|
| Kopia odtwarza odpowiedź na żywo | unit: graf z plików równy grafowi z nagrania, z kolejnością węzłów |
| Awaria nie zatrzymuje subskrypcji | owner z prawdziwym `SavedAniListCatalog` i odpowiedzią 403 po restarcie zamawia należny odcinek |
| Przy działającym AniList nic się nie zmienia | istniejące testy bez zmian liczby żądań |
| Panel mówi prawdę | unit tekstów i checkpoint |
| Brak regresji H1 | niezmienione golden |

Komendy: `uv run ruff check`, `uv run ruff format --check` i `uv run mypy` na `anishift/ tests/`, `uv run pytest -n 4`
na `tests/application tests/services/catalog tests/cli tests/integration`; nowe testy współbieżne 200 razy.

## 11. Commity i branch

Branch `fix/anilist-outage`; commity robocze według skilla `commit`, jeden na krok.

## 12. Przegląd krzyżowy

Autor implementacji nie ocenia jej sam. Po fazie 2 i po fazie 3: świeża instancja innego modelu (reguła krzyżowa z
root `AGENTS.md`) sprawdza kod względem tego planu i `specification.md`; panel — autor i jedno review.

## 13. Ryzyka i reakcje

| Ryzyko | Jak rozpoznać | Reakcja | Kiedy eskalować |
|---|---|---|---|
| Kopia pusta przy pierwszej awarii po wdrożeniu | log „Saved catalog used” nie występuje, odmowy jak dziś | kopia zapełnia się w pierwszej rundzie subskrypcji; opisać w PR | — |
| Przesunięcie emisji w trakcie awarii | wyszukiwanie przed emisją, brak wydań | dzisiejsze reguły H1 i ponowienia; notka pokazuje wiek danych | gdy właściciel zgłosi przegapiony odcinek → D4 |
| Limit 256 przy dużej Bibliotece | Biblioteka odczytuje więcej niż 256 wpisów naraz i wypycha starsze kopie | subskrypcje zapisują się ponownie przy każdym sprawdzeniu, więc wypadają wpisy Biblioteki | Biblioteka zbliża się do 256 wpisów |
| Regulamin AniList | decyzja D1 | limit i brak prefetchu | D1 = nie |
| `PermissionError` na Windows przy `replace` | log zapisu | rezygnacja z zapisu, następny zapis nadpisze | powtarzalne logi w realnym użyciu |
| Stan rezydenta właściciela | — | testy w `tmp_path`; właściciel zamyka AniShift przed checkpointem | — |

## 14. Definition of Done

- [ ] W1–W13 działają i mają testy.
- [ ] Bramki przeszły; wynik komend w PR.
- [ ] Zakres i zakazy zachowane; brak zmian schematu stanu i H1.
- [ ] Checkpoint w panelu wykonany.
- [ ] Review krzyżowe zakończone.
- [ ] PR zawiera decyzje D1–D6 i znane ograniczenia.

## 15. Kontrakt wyniku wykonania

```text
status · zmienione pliki · wyniki komend z §10 · wynik checkpointu · odchylenia od planu
· odkrycia · znane ograniczenia · branch i commity · następny krok
```
