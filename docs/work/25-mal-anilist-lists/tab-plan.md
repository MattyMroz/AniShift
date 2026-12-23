---
kind: plan
status: draft
baseline: 55c17b97
created: 2026-12-23
---

# Plan: kompletna zakładka Lista

Wymagania: [tab-specification.md](tab-specification.md) (W1–W27). Zastępuje fazy 4–7 z [plan.md](plan.md). Jeden rezultat:
zakładka, którą właściciel otwiera raz i w której wszystko działa. Wszystko powstaje na gałęzi `feat/mal-list-tab` i trafia
do właściciela jako całość.

## Stan aktualny

- Gałąź ma działający odczyt, filtry, sortowanie, szukanie, okładki i logowanie: `cli/interactive/mal_list.py`,
  `mal_list_view.py`, podłączenie w `state.py`, `settings.py`, `app.py`. Commit `55c17b97` ukrył kolumny i jest cofany.
- Rezydent ma całą logikę zmian: `application/mal_list/` (`list_change`, `list_add`, `list_remove`, `list_find`), z kolejką
  sprawdzoną na prawdziwym koncie.
- Wspólna tabela to `anime_view.render_anime` ze `_spec` na ekran; Subskrypcje i Biblioteka mają w niej kolumny
  „Odcinki”, „Gotowe” i „Stan”. Zaznaczenie `[x]` rysuje `_Canvas.box`.
- Tytuł w panelu daje `episode_selection.entry_title`: angielski, inaczej romaji. `MalTitle.other_names` miesza dziś
  angielski, japoński i synonimy, więc nie wiadomo, która nazwa jest angielska.
- Pobrane odcinki znają `library.downloaded_episodes` i `DownloadedEpisode.number` (numer w obrębie wpisu AniList), także
  po usunięciu pliku. `LibrarySet` niesie dziś numer serii (`episode_entry`), a nie numer w obrębie wpisu. Parę numerów
  daje ARM (`services/catalog/arm.py`), dziś bez pola `myanimelist` i tylko w jedną stronę. Usługa oddaje jeden obiekt, a
  dla nieznanego numeru `null` z kodem 200, co `ArmCatalog.ids` traktuje dziś jak awarię.
- `rules.edited` sam ustawia Obejrzane przy pełnej liczbie, gdy status nie jest podany; `rules.added` domyślnie daje
  Planowane; nowsza zmiana z AniShift wygrywa z MAL także wtedy, gdy obniża liczbę. `queue.json` przechowuje `MalTitle`.
- Linię pod tabelą składa `_notice_lines` z komunikatem i opisem razem i obcina całość do dwóch linii; `_unshown` zna tylko
  Subskrypcje i wydania.
- `_Fetcher`, `store_cover` i `cover_name` używają samego `mal_id`, a numery anime i mang się powtarzają.
- Zakładkę Anime otwiera z zewnątrz `AnimeController.open_subscription`; wejścia „pokaż odcinki tego wpisu z
  zaznaczonymi” nie ma. Subskrypcję zakłada `ResidentSession.subscription_add`.
- Gałąź `feat/panel-actions` zmienia ten sam `state.py`, zaznaczanie w Przetwarzaniu i `Ctrl+Z`.

## Decyzje

- **D1.** Krok 1 nie zależy od `feat/panel-actions`. Krok 2 zaczyna się po dołączeniu tej gałęzi, gdy przejdzie recenzję,
  bo daje `Ctrl+Z` osobne dla zakładki i wspólne zaznaczanie. Jej zmiany właściciel już przyjął, a oceni je w osobnym pull
  requeście.
- **D2.** Tabela Listy zostaje ekranem `render_anime`. Różnice idą do `_spec`, a nie do osobnego malowania.
- **D3.** `MalTitle` dostaje pole `english: str | None = None`; nazwa zostaje też w `other_names`, więc szukanie jej nie
  gubi. Pole `airing: bool = False` pochodzi z `status` MAL, którego zapytanie dziś nie prosi; bierze je kolejność z W7.
  Kopia `list.json` dostaje nową wersję schematu, a starą rezydent czyta z MAL od nowa, bo kopię zawsze da się
  odtworzyć. Kolejka zostaje w tej samej wersji, bo stare wpisy czytają się z domyślną wartością.
- **D4.** Pary numerów trzyma rezydent w `config/mal/ids.json` (`application/mal_list/ids.py`): dla wpisów, które AniShift
  pobierał albo subskrybuje, i dla wpisu, z którego właściciel właśnie pobiera. `null` z ARM to brak pary, nie awaria;
  brak pary jest pamiętany tydzień. Dwa wpisy AniList z tym samym numerem MAL dają jeden wiersz Listy z wyższym numerem
  pobranym, a `D` i `S` otwierają wpis pobierany ostatnio. Zapytania w tle idą na wątku listy, pojedynczo i po zmianach
  czekających w kolejce. Zapytanie wywołane klawiszem (`D`, `S`, `E`) idzie od razu, z terminem kilku sekund, i nie czeka
  na kolejkę, także wstrzymaną.
- **D5.** `ListRow` dostaje jedno pole `local: LocalFacts | None` z najwyższym pobranym numerem, numerem AniList i
  informacją o subskrypcji. Fakty podaje owner jednym wywołaniem `MalList.follow` przy publikacji swojego stanu, więc
  `show` nigdy nie czeka na wątek ownera. `automation.py` nie dostaje logiki. Zmiana faktów (gotowy odcinek,
  subskrypcja) publikuje to samo `list_changed`.
- **D6.** Tytuły pobierane, a nieobecne na liście, `show` dokłada jako wiersze z `listed=None`, gdy para jest znana. Dane
  tytułu rezydent czyta z MAL raz i trzyma w `ids.json` obok pary; przed odczytem wiersz ma nazwę z AniShift. `list_add`
  bierze te dane bez sieci. Ukryte tytuły pamięta znacznik w `ids.json`; stawia go `list_remove_many` i zniknięcie wpisu
  z MAL, zdejmuje dodanie albo cofnięcie (`list_remove_many` z `hide: false`). Tytuły bez pary liczy `ListPage`, a wymienia `list_status`; brak pary ma wpis w logu.
- **D7.** `list_change_many` i `list_remove_many` sprawdzają wszystkie wpisy, a potem zapisują kolejkę jednym zapisem; jeden
  zły wpis odrzuca całość z jego tytułem. Każdy wpis niesie własną zmianę, więc to samo polecenie służy cofaniu. Oba i
  `list_watched` należą do `_CHANGE_KINDS`, bo powtórzone polecenie nie może policzyć się dwa razy.
- **D8.** Zmiana w kolejce (`Edit`) niesie warunek, a `merge.compared` sprawdza go na świeżym wpisie z MAL przed innymi
  gałęziami, poza rozpoznaniem własnej próby, po której wartości zapisane przez AniShift stają się widzianymi:
  - `at_least` (`+`, `E`): tylko podnosi do tej liczby. MAL z równą albo wyższą liczbą usuwa całą zmianę, równa po cichu,
    wyższa z komunikatem `ahead`. Niższa liczba na MAL oznacza policzenie zmiany od nowa z wpisu, który MAL ma teraz, więc
    dodanie przez `E` nie kasuje oceny z telefonu;
  - `guarded` (`−`, `Ctrl+Z`, dodanie tytułu): działa, dopóki zmieniane pola mają na MAL wartości z `Pending.before`,
    inaczej odpada z komunikatem `changed_on_mal`. Cofnięcie niesie dodatkowo stan po cofanej zmianie (`EntryChange.seen`),
    a rezydent odmawia go od razu, gdy lista ma już inny;
  - `+` po niewysłanej liczbie z formularza albo po `−` dostaje `guarded`, bo jego liczba nie stoi na liczbie z MAL.

  `list_watched` („co najmniej N”) to osobne polecenie dla `E`. Bez przeczytanej listy najpierw odczytuje wpis; bez sieci
  odmawia zdaniem, że trzeba ponowić, gdy listy nigdy nie czytano.
- **D9.** Regułę statusu z W10 trzyma `rules.edited` dla dodatniego kroku i `list_watched`, więc komendy `anishift list`
  zachowują się tak samo jak panel. Dodanie tytułu dodatnim krokiem daje Oglądam, a przy ostatnim odcinku Obejrzane;
  dodanie bez kroku zostaje przy Planowanych.
- **D10.** Cofanie żyje w panelu: wartości wpisów sprzed zmiany, w kolejności. `list_watched` i zmiany zbiorowe oddają stan
  wpisów sprzed zmiany, bo Biblioteka i odcinki go nie znają. Cofnięcie zmiany to `list_change_many`, dodania
  `list_remove_many`, usunięcia `list_add`. Zmiany, która nic nie zmieniła, się nie cofa. Rezydent pamięta tytuły wpisów
  usuniętych od swojego startu, więc dodanie z powrotem nie pyta MAL.
- **D11.** `Notice` dostaje `number: int = 0`, nadawany rosnąco przez kolejkę, która zostaje w tej samej wersji.
  `list_notices_seen` niesie największy pokazany numer; rezydent kasuje komunikaty do tego numeru.
- **D12.** Formularz to ekran wewnątrz zakładki w układzie wierszy Ustawień (`←→` zmienia wartość), bez okna na wierzchu.
  Wysyła tylko zmienione pola; gdy zmienił się status albo odcinki, wysyła oba, bo sama pełna liczba ustawiłaby
  Obejrzane. Przy zaznaczeniu „bez zmian” znaczy obecny status każdego wpisu.

- **D13.** Komunikat i opis wiersza to dwa osobne miejsca renderera, a nagłówek z filtrami może mieć dwie linie; oba tylko
  dla ekranu Listy, inne ekrany zostają bez zmian.
- **D14.** Stan listy jednego rodzaju trzyma `KindView` (`cli/interactive/mal_list_rows.py`), a zmiana niesie swój rodzaj, bo
  numery anime i mang się powtarzają, a `Ctrl+Z` i `E` działają też na rodzaj, który nie jest pokazany.

## Kroki

Kroki idą po kolei, bo dzielą te same pliki. Każdy kończy się testami, zrzutami, recenzją innym modelem i commitem.

1. **Widok (W1–W9, W24, W26).** Cofnięcie `55c17b97` w części kolumn, `english`, nagłówki, zapis `2/13`, kolumna Pobrane
   (puste dane do kroku 3), komunikat i opis wiersza osobno, sortowanie po średniej MAL i po nazwie widocznej, znikanie
   kolumn. Dowód:
   - test renderu 120×32 z okładką: nagłówki dokładnie `Tytuł`, `MAL`, `Ocena`, `Odcinki`, `Pobrane`, `Sezon`, `Typ`, a tytuł
     co najmniej 28 znaków;
   - testy 100 i 80 kolumn: które kolumny zniknęły i że każda ukryta wartość stoi w całości w opisie;
   - test: pytanie o drugie naciśnięcie i stan połączenia widoczne w całości przy 80 kolumnach;
   - test: brak `★` w tabeli, zapis `2/13`, tabela nie przesuwa się przy ruchu kursora ani przy braku okładki;
   - zrzuty zestawione z Subskrypcjami i Biblioteką w tych samych rozmiarach, oglądane przez prowadzącego.
2. **Zmiany (W10–W17, W25, W27).** `list_change_many`, `list_remove_many`, `list_notices_seen`, reguła statusu, pamięć
   usuniętych tytułów. Panel: klawisze, zaznaczanie, formularz, cofanie, dodawanie, usuwanie, komunikaty. Dowód: test
   każdego klawisza na atrapie rezydenta i na prawdziwym `MalList`; `+` naciśnięte szybko 20 razy; cofnięcie zmiany
   zbiorowej i usunięcia bez sieci; odmowa jednego wpisu odrzuca całość; powtórzone polecenie liczy się raz; formularz
   zapisuje 13/13 ze statusem Oglądam i kasuje ocenę.
3. **Połączenie (W18–W22).** `ids.py`, ARM w obie strony, `LocalFacts`, numer w obrębie wpisu w `LibrarySet`, `list_watched`,
   wejście do odcinków wpisu z zaznaczonymi trzema następnymi, których właściciel jeszcze nie ma, wspólny szkic subskrypcji, `E`. Dowód: testy z parą, bez pary
   (`null`), z dwoma wpisami na jeden numer MAL i bez sieci; `E` nie obniża liczby zmienionej na telefonie; tytuł z
   usuniętymi plikami nadal stoi na górze; żadne pobranie ani usunięcie nie zmienia listy.
4. **Mangi (W23).** Przełącznik `G`, rozdziały i tomy w tabeli, formularzu, `C` i cofaniu; okładki mang w osobnym katalogu i
   osobnym `CoverImages`. Dowód: render obu rodzajów w trzech rozmiarach; anime i manga o tym samym numerze mają różne
   okładki; `D`, `S` i `E` na mandze nie robią nic i nie stoją w podpowiedziach.
5. **Odbiór.** Prowadzący przechodzi drogę z warunków przyjęcia w prawdziwej konsoli Windows i na prawdziwym koncie, potem
   niezależna recenzja zgodności ze specyfikacją. Znalezisko wraca do kroku, w którym powstało, i recenzja powtarza się do
   czystego wyniku.

Kroki 1 i 2 robi jeden wykonawca (Opus), bo dzielą stan zakładki. Kroki 3 i 4 dostaje świeży wykonawca z gotowym kodem.

## Mapa plików

```text
anishift/services/mal/types.py, client.py                 MODIFY  english
anishift/services/catalog/arm.py                          MODIFY  myanimelist, obie strony
anishift/application/mal_list/{types,rules,store,service,commands}.py   MODIFY
anishift/application/mal_list/ids.py                      CREATE
anishift/application/automation.py, library.py            MODIFY  samo podanie faktów, numer w obrębie wpisu dla Biblioteki
anishift/cli/interactive/mal_list.py, mal_list_view.py    MODIFY
anishift/cli/interactive/mal_list_edit.py                 CREATE  zmiany, cofanie, formularz
anishift/cli/interactive/mal_list_rows.py                 CREATE  wpisy, filtr, kolejność, zaznaczenia i kursor rodzaju
anishift/cli/interactive/anime_view.py, anime_state.py    MODIFY  _spec ekranu LIST i mang
anishift/cli/interactive/anime.py                         MODIFY  wejście do odcinków wpisu z zaznaczeniem, E
anishift/cli/interactive/state.py, state_library.py, actions.py   MODIFY  podłączenie, E, opisy klawiszy Listy
anishift/paths.py                                         MODIFY  katalog okładek mang
README.md, README.pl.md, config/README.md, AGENTS.md katalogów    MODIFY
docs/work/25-mal-anilist-lists/*.md                       MODIFY  odstępstwa przyjęte w trakcie
```

## Zakazane

- Zmiana wyglądu albo zachowania innych zakładek poza `E`.
- Ukrycie, skrócenie albo dodanie informacji wobec W3 bez słowa właściciela.
- Znak ★, paski przy okładkach Listy, opisy, obsada.
- Nowa zależność, logika listy w `automation.py`, zmiana schematu `state.json`.
- Dane właściciela w kodzie, testach, zrzutach w repozytorium i logach.

## Zatrzymaj się, gdy

- wymagania nie da się spełnić bez zmiany innej zakładki;
- ARM nie zna pary dla większości pobranych tytułów (zmierz na początku kroku 3 na numerach z biblioteki, bez tytułów);
- `render_anime` nie mieści kolumn z W3 przy 120 kolumnach.

## Ryzyka

- **Zła zmiana na prawdziwej liście.** Testy na atrapie serwera MAL; prawdziwe konto dopiero w kroku 5, tytuł spoza listy.
- **Podwójny klawisz.** `C`, `D`, `S`, `F` i `T` znaczą co innego w innych zakładkach; test sprawdza, że każda zakładka
  odpowiada tylko na swoje. `E` w polu szukania i w zakresie odcinków zostaje literą.
- **Zderzenie z PR #200 i poprawką ustawień** w `settings.py`: dołączane przed krokiem 5.
