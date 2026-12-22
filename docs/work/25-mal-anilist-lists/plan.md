---
kind: plan
status: draft
baseline: bb03252a
created: 2026-12-22
---

# Plan: lista MyAnimeList w AniShift

Wymagania: [specification.md](specification.md). Ten plan obejmuje Listę anime i mangi. Sezony (druga część specyfikacji)
dostaną osobny plan po odbiorze Listy, bo jej wygląd zmieni ich projekt.

## Cel

Właściciel widzi w panelu swoją listę z MAL i zmienia ją klawiszami. Zmiana trafia na MAL sama, także po braku sieci.

## Stan aktualny

- Panel ma cztery zakładki (`_TABS` w `cli/interactive/state.py`) i rozmawia z rezydentem przez IPC. Rezydent rozdziela
  polecenia w `AutomationOwner` (`application/automation.py`, ponad 11 tysięcy linii).
- Biblioteka ma tabelę z dużą okładką obok, która idzie za kursorem i myszą: `cli/interactive/state_library.py`,
  `anime_view.py`, `covers.py`, `services/catalog/covers.py`.
- AniShift zna pobrane odcinki po numerze AniList (`acquisitions[].assignments[]` w stanie), a MAL po własnym. Parę daje
  ARM (`services/catalog/arm.py`) i ani.zip.
- Zapytania sieciowe idą przez `services/http_requests.RequestControl`; katalog tylko dla właściciela zakłada
  `platform/private_dir.restrict_directory`. Szyfrowania kluczem konta Windows w kodzie jeszcze nie ma.
- API MAL sprawdzone na prawdziwym koncie: sekcja „Próba API MAL” specyfikacji.

## Projekt

### Kto za co odpowiada

- `services/mal/`: sama rozmowa z MAL. Logowanie, odczyt listy, zmiana wpisu, usunięcie, wyszukiwanie. Nie zna panelu,
  stanu rezydenta ani plików listy.
- `application/mal_list/`: lista AniShift. Kopia robocza, kolejka zmian, zasady zmiany wpisu, porównanie z MAL i
  połączenie z pobranymi odcinkami. Zasady są czystymi funkcjami, a stan ma jednego autora: `MalList`.
- `AutomationOwner`: tylko przekazuje polecenia `list_*` do `MalList` i podaje pobrane odcinki. Nowej logiki tam nie ma,
  bo ten plik i tak czeka na podział.
- `cli/interactive/mal_list.py` i `mal_list_view.py`: zakładka Lista. `cli/mal_list.py`: komendy `anishift list`.

`MalList` żyje w rezydencie, bo z listy korzystają naraz panel i komendy agenta, a dwa procesy z własną kopią nadpisałyby
sobie kolejkę. Pracuje na jednym własnym wątku, więc wolny MAL nie zatrzymuje pobierania ani przetwarzania.

### Pliki właściciela

Katalog `config/mal/` (poza gitem, prywatny):

- `token.bin`: dostęp MAL zaszyfrowany kluczem konta Windows (DPAPI przez `ctypes`, bez nowej zależności).
- `list.json`: kopia robocza z wersją schematu i czasem odczytu. Uszkodzona albo brakująca jest czytana z MAL od nowa.
- `queue.json`: zmiany, których MAL nie przyjął. Zapis jest atomowy i następuje przed pokazaniem zmiany w panelu, bo to
  jedyne miejsce, w którym zmiana mogłaby zginąć.
- `ids.json`: pary numerów AniList i MAL dla pobranych tytułów.

`state.json` rezydenta się nie zmienia.

### Droga zmiany

```text
klawisz -> polecenie list_change (wpis, zmiana: +1, -1 albo wartość)
-> MalList liczy wynik od aktualnej wartości wpisu, dokłada status przy pełnej liczbie odcinków
-> kolejka na dysku -> kopia robocza -> zdarzenie z numerem rewizji -> panel pobiera zmienione wpisy
-> wątek MAL: odczyt wpisu -> porównanie -> zapis -> odczyt, co MAL zapisał
```

- `+` i `−` idą jako przyrost, bo dwa szybkie naciśnięcia z wartością bezwzględną dałyby jeden odcinek.
- Pozycja kolejki należy do jednego wpisu i ma: numer rewizji, edycje, wpis sprzed zmiany z jego `updated_at` i ostatnią
  próbę wysłania. Rodzaj (zmiana, dodanie, usunięcie) wynika z edycji i z wpisu sprzed zmiany. Usunięcie i ponowne dodanie
  to jedna pozycja „zmiana” z wartościami dodania.
- Edycja to pola ustawione razem i ich czas. Pole stoi tylko w ostatniej edycji, która je ustawiła, więc późniejsza ocena
  nie odmładza wcześniejszej liczby odcinków.
- Próba to wartości i czas zapisane na dysku tuż przed zapytaniem. Dzięki niej zapis, na który odpowiedź nie wróciła, nie
  wygląda jak zmiana z telefonu.
- Każda zmiana czyta wpis tuż przed zapisem, bo kopia może nie znać zmiany z telefonu sprzed chwili. Jedna zmiana to trzy
  zapytania w tle; panel odpowiada z kolejki. Wpis przeczytany przez wyszukiwarkę też trafia do kopii, żeby `+1` liczyło
  od liczby, którą widać.
- Sukces zdejmuje pozycję tylko w wysłanej rewizji. Nowsza zmiana, zrobiona w trakcie wysyłania, zostaje.
- Trwała odmowa (400, 404) przywraca wartości sprzed zmiany i mówi dlaczego. 401, 403, 429, 5xx i brak sieci zostawiają
  pozycję w kolejce.
- Kopia i kolejka mają numer konta MAL. Przy innym koncie nic się nie wysyła, a panel pyta, czy wyczyścić stare dane.
  Wylogowanie z czekającymi zmianami podaje ich liczbę i po potwierdzeniu je porzuca.
- `Ctrl+Z` to zwykła zmiana na poprzednie wartości; panel pamięta je do zamknięcia. Cofnięcie usunięcia dodaje wpis z
  zapamiętanym statusem, oceną i postępem. Daty i notatki usuniętego wpisu przepadają, więc pytanie przed usunięciem to
  mówi.

### Odświeżenie

1. Listę czyta tylko otwarty panel albo komenda: po wejściu na Listę, gdy kopia ma ponad 5 minut, potem co 15 minut na
   otwartej Liście i na klawisz `R`. Sama kolejka wysyła się zawsze, gdy działa rezydent, także po restarcie komputera.
2. Czyta wszystkie strony z `nsfw=true`, w kolejności tytułów, bo kolejność po dacie zmiany przesuwa się w trakcie
   czytania. Błąd którejkolwiek strony kończy odświeżenie bez zmian w kopii.
3. Wpis bez pozycji w kolejce przyjmuje wartości z MAL.
4. Wpis z pozycją (tak samo przed wysłaniem): wartości już zgodne z pozycją zamykają ją; `updated_at` równe zapamiętanemu
   oznacza brak konfliktu. Własny zapis bez odpowiedzi rozpoznają trzy rzeczy naraz: wartości próby, `updated_at`
   najwyżej 180 sekund po niej i brak zmian w innych polach. Reszta to konflikt: czasy edycji, z poprawką zegara z
   nagłówka `Date`, porównuje się z `updated_at`. Starsze edycje odpadają, nowsze idą dalej. Komunikat i wpis w logu
   mówią, czy przepadła całość, część, czy zastąpiona została wartość z MAL. Zmiana innego pola w telefonie, starsza od
   edycji, zostaje i nie ma komunikatu.
5. Wpis, którego nie ma w pełnym odczycie, jest sprawdzany osobnym zapytaniem. Potwierdzony brak usuwa go z kopii, a jego
   czekająca zmiana przepada z komunikatem. Czekające usunięcie nie wraca z odczytu na listę.
6. Jedno zapytanie naraz, najwyżej jedno na sekundę. 403 i 429 wstrzymują zapytania na czas z nagłówka albo 60 sekund, z
   odliczaniem w panelu. 401 odświeża token raz, a potem prosi o ponowne zalogowanie. `http_requests.py` dostaje dla
   `api.myanimelist.net` własny odstęp i to wstrzymanie.
7. Zmiany, które czekają na logowanie albo należą do innego konta, dają jedno powiadomienie, także po restarcie.

### Pobrane, a niezaznaczone

- Pary numerów AniList i MAL daje ARM w obie strony (`source=anilist` i `source=myanimelist`), dla pobranych tytułów,
  subskrypcji i wpisu, z którego właściciel pobiera. Brak pary i para niejednoznaczna są zapamiętane na tydzień i mają
  komunikat przy akcji, która jej wymaga.
- Liczą się tylko odcinki ukończone, z numerem w obrębie wpisu (`DownloadedEpisode.number`), nie numer z nazwy pliku.
  Paczki pobrane starą drogą i pliki wrzucone ręcznie nie mają tego numeru, więc nie dają znacznika.
- Najwyższy taki numer większy od postępu stawia wpis na górze z obiema liczbami. Tytuł pobrany, którego nie ma na liście,
  stoi w tym samym miejscu z podpowiedzią dodania.
- Biblioteka dostaje numer w obrębie wpisu w swoim widoku, bo dziś niesie tylko numerację katalogu.

### Panel

- Kolejność zakładek: Anime, Lista, Subskrypcje, Przetwarzanie, Biblioteka.
- Tabela, wyszukiwarka `/`, zaznaczanie `Spacją` i stopka z klawiszami korzystają z mechanizmów Biblioteki i `actions.py`.
- Lista nie jest częścią zdarzeń ani `status`, bo zdarzenie ponad 1 MiB psuje panel. Panel pobiera ją osobnym poleceniem.
- Okładki MAL mają własny katalog i nazwy, bo numery MAL i AniList się powtarzają, a sprzątanie okładek AniList
  skasowałoby cudze. Pobierana i przygotowywana jest okładka wiersza pod kursorem i kilku sąsiednich, nie całej listy.
- Klawisze poza specyfikacją: `F` następny filtr statusu, `T` sortowanie, `R` odśwież, `N` dodaj z wyszukiwarki, `D` pobierz,
  `S` subskrybuj, `Del` usuń, `E` obejrzane w Bibliotece i przy subskrypcji. Filtry i sortowanie działają też myszą.
- Przy nieznanej liczbie odcinków `C` ustawia sam status, a `+` nie ma górnej granicy.
- Stany: niezalogowany (jak się zalogować), pierwsze czytanie (postęp), bez sieci (data kopii), wstrzymane przez MAL
  (odliczanie), „N zmian czeka”.
- Logowanie jest w Ustawieniach, w Połączeniach. Brak identyfikatora aplikacji pokazuje krótką instrukcję.

### Komendy

`anishift list show`, `set`, `add`, `remove`, `refresh`, wynik w JSON na stdout, kody wyjścia jak w innych komendach.
`remove` wymaga `--yes`.

## Mapa plików

```text
anishift/services/mal/            CREATE  __init__, client, auth, types, errors, AGENTS.md
anishift/application/mal_list/    CREATE  __init__, rules, merge, store, ids, service
anishift/platform/protected.py    CREATE  szyfrowanie kluczem konta Windows
anishift/cli/interactive/mal_list.py, mal_list_view.py   CREATE
anishift/cli/mal_list.py          CREATE
anishift/application/automation.py, cli/resident.py, bootstrap.py, paths.py   MODIFY  samo podłączenie
anishift/cli/interactive/state.py, actions.py, settings.py, state_texts.py    MODIFY  zakładka, klawisze, logowanie
anishift/cli/main.py, cli/interactive/covers.py, anime.py, anime_view.py, anime_state.py    MODIFY
anishift/application/library.py, services/http_requests.py, services/catalog/arm.py         MODIFY
anishift/config/settings.py, .env.example, .gitignore, docs/reference/settings.md   MODIFY
scripts/tmp/correct_mal_list.py   CREATE  jednorazowy, poza gitem
```

## Fazy

Każda faza to osobna gałąź, recenzja innym modelem i pull request. Następna zaczyna się po scaleniu poprzedniej.

1. **Rozmowa z MAL** (Opus): `services/mal/` z logowaniem (PKCE `plain`, odbiór na `127.0.0.1:47821/callback`, zgodnie z
   zarejestrowaną aplikacją), `platform/protected.py`, odstęp i wstrzymanie w `http_requests.py`. Dowód: testy na odpowiedziach o kształcie z
   prawdziwego API, w tym brakujące pola, błąd środkowej strony, 400, 401, 429; test sieciowy domyślnie pomijany.
2. **Lista w rezydencie i komendy** (Opus): `application/mal_list/`, polecenia IPC, `anishift list` z `login` i `logout`.
   Dowód: testy zasad, zmiany w trakcie wysyłania, konfliktu z telefonem przy spieszącym i spóźnionym zegarze, innego konta,
   scalania i kolejki, przerwanie procesu między zapisami, dwie komendy naraz; próba na koncie właściciela tytułem spoza
   jego listy, który na końcu jest usuwany.
3. **Jednorazowy porządek** (prowadzący): skrypt na funkcjach fazy 2. Próba na sucho raz wylicza wartości docelowe i
   zapisuje je do pliku razem z poprzednimi; `--apply` wysyła wartości z tego pliku, więc przerwanie i ponowne
   uruchomienie nie odejmie jedynki drugi raz. MAL ustawi tym wpisom dzisiejszą datę zmiany, co właściciel musi wiedzieć. **Właściciel ogląda listę zmian przed wysłaniem.** Po wysłaniu zmienia
   się reguła w `AGENTS.md` („Napisy i lektor”), która każe zaczynać subskrypcję od samego licznika, a nie od licznika + 1.
4. **Zakładka do oglądania** (Sonnet): tabela, okładka, filtry, sortowanie, wyszukiwarka, stany. **Właściciel ocenia
   wygląd w swoim terminalu, zanim dojdą klawisze zmian.**
5. **Zmiany w zakładce** (Opus): `+`, `−`, oceny, `C`, formularz, zaznaczenie kilku, `Ctrl+Z`, usuwanie, dodawanie z
   wyszukiwarki MAL.
6. **Połączenie z resztą AniShift** (Opus): pobrane a niezaznaczone, „obejrzane” w Bibliotece i przy subskrypcji,
   pobieranie z Listy z trzema następnymi odcinkami.
7. **Manga, manhwa i nowelki** (Sonnet): przełącznik rodzaju, rozdziały i tomy, wyszukiwanie.

## Zakazane

- Konto AniList, pobieranie mang, opisy i obsada, sezony.
- Nowa zależność, zmiana schematu `state.json`, logika listy w `automation.py`.
- Nazwa konta, tytuły z listy, token i identyfikator aplikacji w logach, testach i repozytorium.
- Zmiana w MAL bez działania właściciela, poza zatwierdzonym jednorazowym porządkiem.

## Zatrzymaj się i zapytaj, gdy

- MAL zachowuje się inaczej niż w sekcji „Próba API MAL”;
- klawisz ze specyfikacji jest już zajęty w panelu przez inną czynność;
- lista tej wielkości nie przewija się płynnie bez zmiany mechanizmu Biblioteki.

## Ryzyka

- **Dwa źródła prawdy.** Kopia nigdy nie wygrywa z MAL bez pozycji w kolejce; pilnuje tego test scalania.
- **Zgubiona zmiana.** Kolejka jest na dysku przed pokazaniem zmiany; pilnuje tego test przerwania procesu.
- **Masowa pomyłka.** Zmiana więcej niż 20 wpisów naraz pyta o potwierdzenie z liczbą.
- **Zderzenie z innymi pracami.** Subskrypcje przy awarii AniList zmieniają `acquisition.py` i katalog; faza 6 zaczyna się
  po ich scaleniu.

## Warunki końcowe

- [ ] Każde ustalenie z części Zakres, Lista, Zmiana wpisu, Subskrypcje, Zgodność i Bezpieczeństwo ma test albo krok
  sprawdzony przez właściciela.
- [ ] Zmiana zrobiona bez sieci trafia na MAL po restarcie komputera.
- [ ] Właściciel przez tydzień nie otwiera strony MAL, żeby coś zaznaczyć.
