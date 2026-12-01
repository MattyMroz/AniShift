---
kind: specification
status: draft
updated: 2026-12-01
---

# Specyfikacja: listy MyAnimeList i AniList w AniShift

Zgłoszenie: [#160](https://github.com/MattyMroz/AniShift/issues/160), spis sezonu:
[#161](https://github.com/MattyMroz/AniShift/issues/161). Fakty o API i źródła: [research/api-and-sync.md](research/api-and-sync.md)
(dalej „research”). Kolejność wykonania: [plan.md](plan.md).

## Cel

Właściciel prowadzi listy anime, mangi i manhwy w AniShift zamiast ręcznie na dwóch stronach. Jedna zmiana w AniShift
(dodanie, status, ocena, postęp, usunięcie) trafia na MyAnimeList i na AniList, a AniShift pokazuje listę w stylu,
w jakim właściciel prowadzi ją na MAL. Zakładka Anime staje się przeglądarką katalogu: sezony, lata, gatunki,
szczegóły tytułu.

## Użytkownik i intencja

- Jeden użytkownik: właściciel, na swoim PC z Windows, z kontem MAL i kontem AniList.
- Ręczne śledzenie postępu na dwóch serwisach to dziś jego największa strata czasu; MAL „strasznie trudno się
  używa”, a najtrudniejsze jest śledzenie.
- Chce wersji kompletnej: import wszystkiego z MAL, AniList aktualizowany sam, listy mang i manhw, oba konta w
  Ustawieniach.
- Najważniejsze czynności: dodać tytuł do listy, usunąć go, zmienić status, ocenę i postęp.
- Nie chce portalu społecznościowego.

## Stan wyjściowy

- AniShift nie zna kont MAL ani AniList i nie ma kodu list. Katalog AniList działa anonimowo
  (`anishift/services/catalog/anilist.py`): wyszukiwanie, franczyza, harmonogram, okładki.
- Panel ma cztery zakładki: Anime, Subskrypcje, Przetwarzanie, Biblioteka (`cli/interactive/state.py`, `_TABS`).
  Biblioteka grupuje zestawy po wpisie AniList i pokazuje dużą okładkę w slocie, który idzie za kursorem i myszą.
- Subskrypcja zaczyna od odcinków wyemitowanych po jej dodaniu; odcinki już wyemitowane zamawia szkic subskrypcji
  (`subscription_texts.subscription_draft`), w którym właściciel zaznacza, od którego odcinka pobrać.
- Właściciel prowadzi licznik MAL tak, że wartość N oznacza „odcinek N oglądam następny”. Subskrypcje zakładane z
  jego listy zaczynały od N, nie od N+1.
- Limit AniList wynosi 30 zapytań na minutę i jest wspólny dla katalogu i list (research §2.4).
- Publiczne API Jikan nie działa od 2026-10-01; MAL API v2 nie ma obsady ani trailera (research §1.3, §3).
- Regulamin AniList od 2026-08-18 zakazuje użycia API w konkurencyjnych serwisach list i trackerów, także dla danych
  mediów (research §2.5).
- Każda zmiana listy na AniList tworzy wpis aktywności na profilu właściciela, chyba że wyłączył ją w ustawieniach
  konta (`UserOptions.disabledListActivity`); mutacja zapisu nie ma argumentu, który by ją pomijał (introspekcja
  schematu 2026-12-01).
- Numer odcinka w Bibliotece nie zawsze jest numerem w obrębie wpisu AniList: bywa z mapowania ani.zip/TVDB albo z
  nazwy pliku (`application/library.py`).

## Ustalenia

Decyzje właściciela z 2026-11-30 i obowiązujące reguły repozytorium.

- U-1. Zakres obejmuje anime, mangę i manhwę (w tym manhua), oba serwisy i logowanie w Ustawieniach.
- U-2. Postęp nie wynika z pobrania ani z usunięcia pliku. Pobrany odcinek nie jest obejrzany, a usunięty nie znaczy
  „obejrzany” ani „porzucony”. Postęp zmienia tylko jawne działanie właściciela (albo tryb automatyczny, jeśli
  właściciel go włączy, D-07).
- U-3. Panel dostaje nową zakładkę „Lista”.
- U-4. Wygląd panelu zostaje: niebieski akcent, układ góra/dół, paleta z `interactive/palette.py`.
- U-5. Spis sezonu (#161) jest częścią tego przedsięwzięcia.
- U-6. Subskrypcja założona z listy zaczyna od następnego odcinka do obejrzenia według listy (I-4).
- U-7. Repozytorium jest publiczne: w kodzie, dokumentach, testach i fixture'ach nie ma nazw kont właściciela,
  tokenów, Client ID ani jego listy.
- U-8. AniShift działa tylko na Windows; Python 3.15; zależności tylko przez `uv add`.
- U-9. Zero legacy: zmiana jest ostateczna, bez starych nazw i podwójnych ścieżek. Dane właściciela przenosi
  jednorazowy skrypt w `scripts/tmp/`, nie kod produktu.
- U-10. Bez zaśmiecania systemu: nic poza folderem AniShift i profilem przeglądarki, bez usług i procesów po
  zamknięciu AniShift.
- U-11. Jedna gałąź na problem; każdy etap właściciel sprawdza na swoim rezydencie przed wysyłką.

## Model danych

Pojęcia, które obowiązują w całym przedsięwzięciu. Nazwy techniczne są w planie.

- **Wpis listy**: jeden tytuł na liście właściciela w jednym rodzaju (anime albo manga). Ma: identyfikator MAL,
  identyfikator AniList (każdy może być pusty, nie oba), status, ocenę, postęp, dla mangi także postęp tomów, znacznik
  powtórki i liczbę powtórek.
- **Klucz wpisu**: stały identyfikator wpisu w AniShift: `mal:<id>`, gdy tytuł ma identyfikator MAL, inaczej
  `al:<id>`. Odpowiednik MAL znaleziony później łączy wpis `al:` z `mal:` jawnym zdarzeniem, nigdy cichą zmianą klucza.
- **Pola zarządzane**: status, znacznik i liczba powtórek, ocena, postęp, tomy. Tylko je AniShift zmienia w serwisach.
- **Dane wiersza**: tytuł, typ, liczba odcinków lub rozdziałów, daty emisji lub wydania, sezon, gatunki, średnia,
  okładka. Pochodzą z listy MAL (to samo zapytanie co wpisy), więc Lista nie zależy od katalogu AniList.
- **Status**: jeden z pięciu: oglądam/czytam, obejrzane/przeczytane, wstrzymane, porzucone, planowane. Powtórka to
  znacznik przy statusie, nie szósty status.

  | Status | MAL anime | MAL manga | AniList |
  |---|---|---|---|
  | oglądam / czytam | `watching` | `reading` | `CURRENT` |
  | obejrzane / przeczytane | `completed` | `completed` | `COMPLETED` |
  | wstrzymane | `on_hold` | `on_hold` | `PAUSED` |
  | porzucone | `dropped` | `dropped` | `DROPPED` |
  | planowane | `plan_to_watch` | `plan_to_read` | `PLANNING` |
  | znacznik powtórki | `completed` + `is_rewatching` | `completed` + `is_rereading` | `REPEATING` |

- **Ocena**: liczba całkowita 0–10, gdzie 0 znaczy „bez oceny”. Na AniList zapis przez `scoreRaw` = ocena × 10,
  odczyt przez `score(format: POINT_100)` zaokrąglone połówkami w górę do dziesiątek. Porównanie zawsze w skali 0–10.
- **Postęp**: liczba obejrzanych odcinków (anime) albo przeczytanych rozdziałów i tomów (manga), znaczenie zgodne z
  serwisami. Zmiana tego znaczenia względem obecnego zwyczaju właściciela to D-03.
- **Następny odcinek do obejrzenia**: postęp + 1.
- **Lista główna**: lista serwisu, który jest odniesieniem przy pierwszej synchronizacji (D-01: MAL).
- **Lustro**: lista drugiego serwisu, którą AniShift utrzymuje zgodną z główną (D-01: AniList).
- **Stan znany w serwisie**: dla każdego wpisu i każdego serwisu osobno ostatnie wartości pól zarządzanych, które
  AniShift odczytał z tego serwisu albo które serwis przyjął od AniShift. Zmiana w serwisie to różnica między świeżym
  odczytem a stanem znanym w tym samym serwisie.
- **Kopia robocza**: lokalny zapis stanu znanego w obu serwisach, danych wiersza i kolejki. Służy do pracy bez sieci i
  do wykrywania zmian. Nie jest źródłem prawdy (D-01).
- **Kolejka zmian**: zmiany czekające na wysłanie, osobno dla każdego serwisu; zmiany jednego wpisu scalają się w
  jedną pozycję z czasem ostatniej zmiany. Wszystkie czekające pozycje jednego wpisu mają tę samą wartość: każda zmiana
  wpisu nadpisuje je wszystkie.
- **Wartość wpisu**: to, co pokazuje Lista i od czego liczy się zmiana właściciela: wartość czekających pozycji
  kolejki wpisu, a bez nich stan znany w MAL, a bez niego stan znany w AniList.
- **Serwis aktywny**: włączony, zalogowany na to samo konto co kopia robocza. Brak sieci, przerwa po limicie i wygasły
  token tylko go wstrzymują: zmiany dalej trafiają do jego kolejki. Serwis wyłączony, wylogowany albo z innym kontem
  nie dostaje zmian; po powrocie przechodzi przez plan z W-11a. Źródłem zmian bywa tylko serwis aktywny odczytany w
  tym odświeżeniu w całości albo odczytem jednego wpisu przed zmianą (W-22a).
- **Serwisy wpisu**: serwisy aktywne, w których wpis ma identyfikator i których właściciel nie wykluczył akcją
  „zostaw tylko w <serwis>” (W-35). Tylko one dostają zmiany wpisu.
- **Odpowiednik**: para identyfikatorów MAL i AniList jednego tytułu. Źródło: pole `idMal` w AniList; ręczne
  przypisanie właściciela ma pierwszeństwo.
- **Brak wpisu w serwisie** nie jest wartością: nie wygrywa i nie przegrywa w regule D-04 i nigdy nie powoduje
  ponownego dodania wpisu, który serwis znał (D-05).
- **Rozbieżność**: wpis, którego AniShift nie wyrównuje sam: usunięty w serwisie poza AniShift (D-05), bez
  odpowiednika (W-35), nowszy na AniList albo tylko na AniList w planie z W-10, odrzucony przez serwis (W-36), z różnymi
  wartościami w serwisach bez czekającej zmiany (W-32c). Wpis w rozbieżności nie dostaje automatycznych zapisów, a
  zmiana właściciela nie dodaje go do serwisu, w którym go nie ma.
  Wychodzi z niej akcją właściciela w filtrze rozbieżności albo gdy serwisy znów mają tę samą wartość; rozbieżność
  wartości (nowsze na AniList, odrzucenie, różne wartości) zamyka też zmiana właściciela w AniShift, która idzie do
  serwisów wpisu. Zmiana właściciela na wpisie usuniętym poza AniShift czeka w rozbieżności na „przywróć” albo „usuń
  też z <drugi>” i nie odtwarza wpisu sama. Filtr rozbieżności pokazuje też do końca sesji zmniejszenia postępu
  (W-32b); one nie wstrzymują zapisu.

## Wymagania funkcjonalne

Priorytet: **M** musi być, **P** powinno być, **K** może być.

### Konta

- W-1 (M). W Ustawieniach jest sekcja kont z MAL i AniList; każde konto ma stan („zalogowano”, „nie zalogowano”,
  „wygasa <data>”, „zaloguj ponownie”), akcję logowania i wylogowania.
- W-2 (M). Logowanie MAL otwiera stronę autoryzacji MAL w przeglądarce i kończy się w AniShift bez przepisywania
  kodów przez właściciela.
- W-3 (M). Logowanie AniList otwiera stronę autoryzacji AniList; właściciel wkleja pokazany token do pola w
  Ustawieniach (raz na rok). Pole maskuje wartość.
- W-4 (M). Client ID obu serwisów wpisuje właściciel (własne aplikacje zarejestrowane w MAL i AniList); AniShift mówi,
  gdzie je zarejestrować i jaki redirect podać.
- W-5 (M). Wylogowanie pyta o potwierdzenie z liczbą pozycji kolejki tego serwisu, które przepadną, potem usuwa token
  z dysku i tę kolejkę; kopia robocza zostaje. Ponowne zalogowanie po wylogowaniu przechodzi przez plan z W-11a.
- W-6 (M). Gdy token wygasł albo serwis go odrzucił, AniShift pokazuje „Zaloguj ponownie <serwis>” w Liście i w
  Ustawieniach; kolejka czeka i nie gubi zmian.
- W-7 (M). Gdy zalogowane konto jest inne niż konto z kopii roboczej, AniShift nie synchronizuje tego serwisu, dopóki
  właściciel nie potwierdzi wyczyszczenia kopii; potwierdzenie podaje liczbę zmian w kolejce, które przepadną.

### Pierwsza synchronizacja i import

- W-8 (M). Pierwsze połączenie czyta całą listę anime i mangi z MAL i z AniList oraz ustala odpowiedniki.
- W-9 (M). Przed pierwszym zapisem AniShift pokazuje plan: ile wpisów doda na AniList, ile zmieni na AniList, ile
  wpisów ma na AniList nowsze wartości niż na MAL, ile jest tylko na AniList i ile nie ma odpowiednika. Zapis rusza
  dopiero po potwierdzeniu właściciela.
- W-10 (M). Pierwsza synchronizacja zapisuje tylko na AniList (kierunek MAL → AniList) i niczego nie zapisuje na MAL.
  Wpis z nowszymi wartościami na AniList i wpis obecny tylko na AniList trafiają do rozbieżności z akcjami „weź MAL” i
  „weź AniList”, także zbiorczo.
- W-11 (M). Import nie tworzy subskrypcji, nie pobiera odcinków i nie zmienia Biblioteki (I-3).
- W-11a (M). Ten sam plan i ten sam kierunek obowiązują po włączeniu wyłączonej synchronizacji AniList, po ponownym
  zalogowaniu po wylogowaniu i po zmianie konta, dla każdego z dwóch serwisów. Wstrzymanie (brak sieci, limit, wygasły
  token) go nie uruchamia: po ponownym zalogowaniu na to samo konto kolejka wychodzi zwykłą synchronizacją. Po
  powrocie MAL plan też idzie w kierunku MAL → AniList: zmiany zrobione w czasie jego nieobecności tylko na AniList (w
  AniShift albo poza nim) są tam nowsze i trafiają do rozbieżności „nowsze na AniList”, a na MAL nic się nie zapisuje
  bez akcji właściciela.
- W-11b (M). Przerwany plan wznawia się przy następnym odświeżeniu dla tych samych wpisów, z wartościami policzonymi
  od nowa ze świeżych odczytów. Wpis wychodzi z planu, gdy AniList przyjmie zapis, gdy zapis nie jest już potrzebny,
  gdy wpis staje się rozbieżnością (także po trwałym odrzuceniu zapisu, W-36) i gdy właściciel zmieni go w AniShift
  (dalej zwykła synchronizacja). Plan kończy się, gdy nie zostanie w nim żaden wpis; wyłączenie AniList, wylogowanie
  albo zmiana konta go kasują.

### Zakładka Lista

- W-12 (M). Lista pokazuje wszystkie wpisy jednego rodzaju; przełącznik zmienia rodzaj anime ↔ manga.
- W-13 (M). Filtry statusów: Wszystko, Oglądam, Obejrzane, Wstrzymane, Porzucone, Planowane (dla mangi Czytam,
  Przeczytane). Każdy filtr pokazuje liczbę wpisów. Etykiety: D-08.
- W-14 (M). Pole wyszukiwania `/` zawęża listę po tytule (wszystkie znane formy tytułu wpisu), tak jak w Bibliotece.
- W-15 (M). Wiersz pokazuje dane z listy MAL: numer porządkowy, ikonę statusu w kolorze statusu, tytuł, średnią
  ocenę MAL (`mean`), ocenę właściciela, postęp „3 / 12” z klikalnym „+”, datę początku i końca emisji (albo wydania mangi), sezon
  („Zima 2026”), typ (TV, ONA, Film, Special, Manga, Manhwa…), gatunki.
- W-16 (M). Gdy terminal jest węższy, kolumny znikają w ustalonej kolejności (najpierw gatunki, potem sezon, daty,
  typ, średnia); tytuł skraca się przed zniknięciem okładki, jak w Bibliotece.
- W-17 (M). Wiersz pod kursorem albo pod myszą pokazuje dużą okładkę w slocie z boku tabeli (mechanizm Biblioteki);
  okładka pochodzi z listy MAL (`main_picture`), więc mają ją też wpisy bez odpowiednika AniList.
- W-18 (M). Nad tabelą stoi podsumowanie: liczba wpisów, liczby per status, łączny czas oglądania (dni) albo
  przeczytane rozdziały, średnia ocena. Źródło liczb: T-3.
- W-19 (M). Lista pokazuje stan synchronizacji: zgodne, „N zmian czeka”, „bez sieci”, „zaloguj ponownie”, „N
  rozbieżności”. Rozbieżności mają własny filtr.
- W-20 (P). Kolejność domyślna: ostatnio zmienione na górze; drugi klawisz sortuje po tytule, ocenie albo dacie emisji.
- W-21 (P). Odświeżenie: przy wejściu na zakładkę, gdy kopia ma ponad 5 minut, i na klawisz (I-6).

### Edycja wpisu

- W-22 (M). „+” i „−” zmieniają postęp o 1 według W-22a (mysz: kliknięcie „+” w wierszu). Postęp nie spada poniżej 0
  ani nie rośnie ponad znaną liczbę odcinków.
- W-22a (M). Każda zmiana wpisu w AniShift (W-22–W-26, W-38, W-39) zmienia tylko pola, które właściciel zmienił, i
  liczy się od wartości wpisu, nie od starego widoku: od czekającej zmiany z kolejki, a bez niej od świeżej wartości z
  serwisów wpisu. Gdy dane wpisu w serwisie mają ponad 5 minut, AniShift najpierw czyta ten jeden wpis; zmiana
  odczytana w ten sposób (także z telefonu) przechodzi przez W-32 jak przy odświeżeniu, a brak wpisu w tym odczycie
  jest usunięciem poza AniShift (D-05). Gdy odczyt się nie uda (brak sieci, limit, wygasły token), zmiana liczy się od
  wartości z kopii roboczej, a D-04 rozstrzyga ją przy najbliższym odświeżeniu. Widok zmienia się od razu (W-29); gdy
  świeża wartość różni się od widoku, wiersz pokazuje wynik policzony od niej i komunikat mówi, od jakiej wartości.
- W-23 (M). Postęp równy liczbie odcinków przy statusie „oglądam” zmienia status na „obejrzane” w tej samej zmianie
  i mówi o tym komunikatem.
- W-24 (M). Klawisz statusu ustawia jeden z pięciu statusów; znacznik powtórki ma osobny przełącznik.
- W-25 (M). Cyfry w wierszu ustawiają ocenę: 1–9 to oceny 1–9, 0 to ocena 10; osobny klawisz usuwa ocenę („bez
  oceny”).
- W-26 (M). Formularz edycji (Enter albo klawisz edycji) zmienia naraz status, ocenę, postęp (i tomy dla mangi) oraz
  liczbę powtórek.
- W-27 (M). Usunięcie z listy pyta o potwierdzenie; wiersz znika od razu (także po odświeżeniu), ale usunięcie
  czeka w kolejce do zamknięcia sesji interaktywnej, w której powstało, a potem wychodzi jak każda pozycja kolejki w
  najbliższej sesji interaktywnej (I-6). Ctrl+Z w tej sesji albo ponowne dodanie tego tytułu anuluje je bez żadnego
  zapytania do serwisów; wpis wraca z wartościami sprzed usunięcia. Czekające usunięcie podlega D-04 jak każda zmiana:
  zmiana wpisu w serwisie nowsza niż usunięcie anuluje je, a wiersz wraca z komunikatem. Pytanie mówi wprost, że po
  wysłaniu usunięcia notatki, tagi i daty wpisu w serwisach przepadną.
- W-28 (M). Dodanie do listy jest dostępne z wyszukiwania w Liście (anime, manga i manhwa, wyszukiwarka MAL), z
  wyników wyszukiwania i spisu sezonu w zakładce Anime oraz ze szczegółów tytułu; domyślny status: planowane. Tytułu
  bez odpowiednika MAL (świeżo ogłoszonego) nie da się dodać na MAL: AniShift mówi to wprost i, przy aktywnym AniList,
  dodaje go tylko tam jako wpis `al:`.
- W-29 (M). Zmiana jest widoczna w Liście od razu, zanim serwis ją potwierdzi; wiersz z niepotwierdzoną zmianą ma
  znacznik „wysyłam”.

### Synchronizacja

- W-30 (M). Każda zmiana właściciela idzie do każdego serwisu wpisu; nieudana wysyłka do jednego nie zatrzymuje
  drugiego.
- W-31 (M). Zmiany w kolejce przetrwają zamknięcie panelu, zamknięcie AniShift i restart komputera.
- W-32 (M). Przy odświeżeniu AniShift najpierw czyta w całości każdy serwis aktywny, potem rozstrzyga każdy wpis
  osobno, dla całego wpisu naraz (W-32c):
  - wpis, który serwis znał, a którego pełny odczyt nie zawiera: usunięty poza AniShift, reguła D-05 dla całego wpisu;
    czekające zmiany tego wpisu (z obu kolejek) czekają w rozbieżności i nie odtwarzają go; czekające usunięcie z
    AniShift jest w tym serwisie spełnione;
  - zmiany wpisu to czekające pozycje kolejki (także usunięcie, W-27) i zmiana w każdym serwisie od jego stanu znanego,
    także wpis nowy w serwisie;
  - jedna zmiana albo kilka o tej samej wartości: ta wartość wygrywa; kilka różnych: reguła D-04;
  - wygrana wartość idzie do każdego serwisu wpisu, w którym wpis ma inną wartość albo którego w nim nie ma i ten
    serwis nigdy go nie znał (dodanie); przegrane zmiany znikają z kolejek z komunikatem;
  - wpis w rozbieżności nie dostaje automatycznych zapisów.
- W-32a (M). Odczyt serwisu liczy się tylko w całości: wszystkie strony listy do końca, każdy rodzaj osobno. Odczyt z
  błędem którejkolwiek strony nie zmienia kopii i nie tworzy rozbieżności. Wpis AniList obecny na kilku listach
  własnych liczy się raz.
- W-32b (M). Synchronizacja nigdy po cichu nie zmniejsza postępu: każde zmniejszenie, które nie pochodzi z działania
  właściciela w AniShift, zostaje wysłane, ale ma komunikat z liczbą wpisów i jest widoczne w filtrze rozbieżności do
  końca sesji.
- W-32c (M). Konflikt rozstrzyga się dla całego wpisu, nie dla każdego serwisu osobno: wygrana wartość trafia do
  serwisów wpisu, a przegrane zmiany znikają z kolejek obu serwisów; po synchronizacji oba serwisy mają tę samą wartość
  wpisu albo wpis jest w rozbieżnościach. Każde odświeżenie sprawdza to wprost: wpis obecny w obu pełnych odczytach,
  bez czekających zmian, z różnymi wartościami w serwisach (serwis zapisał inną wartość niż wysłana, sam zmienił
  status, odrzucił zmianę) trafia do rozbieżności „różne wartości” z akcjami „weź MAL” i „weź AniList”, bez ponownego
  zapisu.
- W-33 (M). Zmiana wprowadzona przez AniShift nie wraca jako zmiana z serwisu (brak przepisywania tam i z powrotem).
- W-34 (M). AniShift zmienia w serwisie tylko pola, które zarządza: status, ocenę, postęp, tomy, znacznik i liczbę
  powtórek. Notatki, tagi, priorytet, prywatność i listy własne AniList zostają nietknięte.
- W-35 (M). Wpis bez odpowiednika zostaje w jednym serwisie i trafia do rozbieżności z akcją „wskaż odpowiednik”
  (wyszukiwarka tytułów drugiego serwisu) albo „zostaw tylko w <serwis>”. Odpowiednik znaleziony później (nowe `idMal`)
  łączy wpisy jawnie, z komunikatem.
- W-36 (M). Pozycja kolejki odrzucona przez serwis na stałe (błąd walidacji) opuszcza kolejkę, a wpis trafia do
  rozbieżności „<serwis> odrzucił zmianę” z komunikatem błędu; nie blokuje następnych. Usunięcie wpisu, którego już
  nie ma (MAL 404), jest sukcesem.
- W-37 (M). Synchronizację AniList można wyłączyć w Ustawieniach; wtedy AniShift pracuje z samym MAL, niczego nie
  wysyła do AniList i nie traktuje AniList jako źródła zmian. Wyłączenie pyta o potwierdzenie z liczbą pozycji
  kolejki AniList, które przepadną, potem usuwa tę kolejkę i niedokończony plan z W-10. Ponowne włączenie: W-11a.

### Obejrzane odcinki

- W-38 (M). W Bibliotece na odcinku jednego tytułu klawisz „obejrzane” ustawia postęp wpisu tego tytułu na numer
  odcinka w obrębie wpisu AniList (numer klucza odcinka, nie numer z nazwy pliku ani z mapowania TVDB), gdy jest
  większy od obecnego; przy mniejszym albo równym tylko mówi „już obejrzany”. Zestaw bez takiego numeru nie ma tej
  akcji, a stopka mówi dlaczego.
- W-39 (M). Gdy tytułu z Biblioteki nie ma na liście, ten sam klawisz dodaje go jako „oglądam” z tym postępem.
- W-40 (M). Odcinek obejrzany według listy ma w Bibliotece znacznik „obejrzany”.
- W-41 (P). Tryb oznaczania wybiera się w Ustawieniach (D-07); tryb ręczny jest domyślny.

### Subskrypcje z listy

- W-42 (M). Na wpisie „oglądam” lub „planowane” emitowanego tytułu z odpowiednikiem AniList klawisz „subskrybuj”
  przechodzi do zakładki Anime i otwiera istniejący szkic subskrypcji tego tytułu z zaznaczonymi wyemitowanymi
  odcinkami od następnego do obejrzenia (dziś szkic zaznacza wszystkie wyemitowane); odcinków już w Bibliotece nie
  zaznacza. Wpis bez odpowiednika AniList dostaje komunikat, że subskrypcja wymaga tytułu z katalogu.
- W-43 (P). Jednorazowy ekran „subskrybuj oglądane”: lista emitowanych wpisów „oglądam” bez subskrypcji do
  zaznaczenia i jedno potwierdzenie (D-09).
- W-44 (P). Lista pokazuje przy wpisie, że ma subskrypcję.

### Zakładka Anime: katalog

- W-45 (M). Na górze zakładki przełącznik trybu: „Szukaj” (obecne wyszukiwanie) i „Sezon”.
- W-46 (M). „Sezon” pokazuje wszystkie anime wybranego sezonu i roku z okładką w slocie, tytułem, typem, dniem i
  godziną emisji, gatunkami, średnią oceną i stanem na liście właściciela; strzałki z modyfikatorem zmieniają sezon.
- W-47 (M). W trybie „Sezon” filtr po typie i gatunku oraz sortowanie po popularności, ocenie i dacie.
- W-48 (M). Wyszukiwanie po roku i gatunku bez tytułu.
- W-49 (M). Szczegóły tytułu: tytuły (romaji, angielski, natywny), typ, odcinki, czas odcinka, daty, sezon, studio,
  gatunki, powiązania (sequel, prequel, side story i inne) z przejściem do powiązanego tytułu, obsada (postać, rola,
  aktor japoński) i trailer (klawisz otwiera go w przeglądarce) z AniList; średnia, ranking, popularność i rozkład
  statusów z MAL; stan na liście właściciela z akcjami dodaj i edytuj.
- W-50 (M). Z wyniku wyszukiwania, karty sezonu i szczegółów nadal działają obecne akcje: odcinki, pobranie,
  subskrypcja.
- W-51 (M). Wyszukiwanie mangi i manhwy z dodaniem do listy (W-28); szczegóły mangi (K).

## Wymagania jakościowe

- Q-1. Render panelu nie czeka na sieć ani dysk; wszystkie zapytania i zapisy idą w wątkach roboczych (reguła
  `cli/AGENTS.md`).
- Q-2. Lista kilkuset wpisów otwiera się z kopii roboczej bez zapytania do sieci.
- Q-3. Zapytania do AniList z synchronizacji zużywają najwyżej ustalony budżet minutowy poniżej limitu 30/min i
  ustępują katalogowi (wyszukiwanie, subskrypcje, rozpoznanie, okładki); synchronizacja nigdy nie doprowadza do
  przerwy całego dostawcy AniList. Pierwsza synchronizacja pokazuje postęp i szacowany czas (około minuty na każde
  15–20 zapisywanych wpisów).
- Q-4. Do MAL zapytania idą szeregowo, nie częściej niż jedno na sekundę; 403 i 429 wstrzymują serwis z
  odliczaniem.
- Q-5. Każdy pominięty wpis, odrzucona zmiana i wstrzymanie mają komunikat w panelu i wpis w logu; nic nie ginie
  po cichu.
- Q-6. Log zawiera liczby, operacje i kody błędów; nigdy tokenów, Client ID, nazw kont, tytułów z listy ani treści
  odpowiedzi (reguły logowania z root `AGENTS.md`).
- Q-7. Słowa i style stanów pochodzą z jednego słownika panelu (`state_texts.STATES`).

## Bezpieczeństwo i sekrety

- S-1. Tokeny leżą tylko w `config/lists/` w katalogu zawężonym do bieżącego konta Windows; zapis szyfrowany wg T-1.
  Katalog `config/lists/` jest w `.gitignore`.
- S-2. Client ID leżą w `.env` (`ANISHIFT_` prefix), nie w repozytorium.
- S-3. Odbiór kodu MAL nasłuchuje wyłącznie na adresie pętli zwrotnej z zarejestrowanego redirectu (`127.0.0.1`, a
  przy redirect `localhost` także `::1`), tylko w czasie logowania, przyjmuje jedno żądanie z właściwym parametrem
  `state` i zamyka się po nim albo po 5 minutach.
- S-4. Weryfikator PKCE jest losowy (128 znaków) i nowy przy każdym logowaniu.
- S-5. Token AniList przechodzi przez IPC tylko raz, w poleceniu, które go zapisuje (lokalny, uwierzytelniony kanał
  rezydenta); nie trafia do odpowiedzi, snapshotów, receipt, logów, zdarzeń, `decisions.jsonl` ani komunikatów błędów.
- S-6. Client ID, kod autoryzacji, weryfikator PKCE i tokeny są redagowane jawnie, niezależnie od nazw kluczy
  (dzisiejsze `utils/secrets.py` łapie tylko klucze z fragmentem `token`, `password`, `api_key`…).

## Inwarianty

- I-1. Pobranie, przetworzenie i usunięcie pliku nigdy nie zmieniają listy.
- I-2. Zmiana listy nigdy nie zmienia, nie wstrzymuje i nie usuwa subskrypcji ani plików.
- I-3. Import i synchronizacja nie tworzą subskrypcji ani pobrań; robi to tylko jawna akcja właściciela.
- I-4. Subskrypcja z listy zaczyna od następnego odcinka do obejrzenia (postęp + 1 przy znaczeniu z modelu danych).
- I-5. Zmiana zaakceptowana w panelu nie ginie po cichu: czeka w kolejce, dopóki serwisy wpisu jej nie przyjmą.
  Inaczej kończy się tylko z komunikatem: przegrywa z nowszą zmianą według D-04, serwis ją odrzuca (rozbieżność,
  W-36), czeka w rozbieżności po usunięciu wpisu poza AniShift (D-05) albo znika po jawnej akcji właściciela
  (wylogowanie W-5, zmiana konta W-7, wyłączenie AniList W-37, „usuń też z <drugi>”, Ctrl+Z usunięcia).
- I-6. Bez sesji interaktywnej rezydent nie pyta serwisów list. Sesja interaktywna to otwarty Panel połączony z
  rezydentem albo otwarte Ustawienia, które pytają rezydenta o stan kont. Odświeżenie, wysyłka kolejki i jej
  ponowienia biegną tylko w sesji interaktywnej; zmiany czekające w kolejce wychodzą przy następnym otwarciu Panelu
  albo Ustawień.
- I-7. Pola, których AniShift nie zarządza, mają po synchronizacji tę samą wartość co przed nią (W-34).

## Ograniczenia

- O-1. Lista z miniaturą okładki w każdym wierszu nie powstanie: renderer panelu ma jedno miejsce na obraz
  (`cli/AGENTS.md`, workstream 18), wiersz tabeli ma wysokość jednej komórki (około 8–10 × 17–20 px, więc miniatura
  byłaby nieczytelna), a obrazu SIXEL nie da się przyciąć przy przewijaniu. Okrągłą miniaturę z ikoną statusu z listy
  MAL zastępuje kolorowa ikona statusu w wierszu i duża okładka obok tabeli.
- O-2. Terminal nie wyświetla wideo: trailer otwiera się w przeglądarce.
- O-3. Obsada, aktorzy i trailer pochodzą tylko z AniList (MAL v2 ich nie ma, Jikan nie działa).
- O-4. Limit AniList 30/min jest wspólny z katalogiem.
- O-5. MAL nie publikuje limitu zapytań.
- O-6. Token AniList wygasa po roku bez odświeżenia; token MAL wymaga odświeżenia co najmniej raz w okresie ważności
  refresh tokenu.
- O-7. MAL nie przyjmuje w opisanym zapisie dat rozpoczęcia i ukończenia; AniShift ich nie zmienia.

## Zakazane

- Z-1. Scraping stron MAL i AniList oraz Jikan albo inny scraper pośredni.
- Z-2. Client ID, sekret albo token w repozytorium, fixture'ach, logach i wiadomościach commitów.
- Z-3. Windows Credential Manager, rejestr, usługi Windows, zadania harmonogramu i procesy działające po zamknięciu
  AniShift.
- Z-4. Pobieranie danych AniList ponad potrzeby listy właściciela i bieżącego widoku (zakaz „hoarding”); spis sezonu
  i szczegóły tytułów żyją w pamięci procesu.
- Z-5. Nazwa produktu z samym „AniList” albo „MyAnimeList”.
- Z-6. Nowa zależność bez decyzji właściciela; plan zakłada zero nowych zależności.

## Zakres

- Konta, kopia robocza, kolejka i synchronizacja anime i mangi z MAL i AniList.
- Zakładka Lista z filtrami, wyszukiwaniem, edycją, podsumowaniem i rozbieżnościami.
- Oznaczanie obejrzanych z Biblioteki i subskrypcja z Listy.
- Spis sezonu i szczegóły tytułu w zakładce Anime.

## Poza zakresem

- Funkcje społecznościowe: znajomi, forum, recenzje, aktywność, ulubione.
- Pobieranie i czytanie mangi, połączenie z MangaShift.
- Inne serwisy list (Kitsu, Simkl, Shikimori).
- Import pliku XML z MAL do AniShift (API daje pełną listę).
- Notatki, tagi, priorytet, daty rozpoczęcia i ukończenia wpisu.
- Strona WWW, API dla innych programów, telefon.

## Odłożone

- Tryb automatyczny oznaczania obejrzanych na podstawie odtwarzacza: wymaga odtwarzacza, który zna pozycję oglądania
  (workstream 21 PlayShift).
- Powiadomienia o nowych sezonach kontynuacji z listy (agregator z `docs/ideas.md` §3).
- Szczegóły mangi (W-51, priorytet K), jeśli nie wejdą do ostatniego etapu.

## Odrzucone

- Jikan jako źródło obsady i statystyk: publiczne API wyłączone 2026-10-01, własna instancja to scraper MAL (Z-1).
- Wspólny Client ID w publicznym repozytorium: regulamin MAL §2(a) zakazuje udostępniania Client ID.
- Authorization Code AniList z `client_secret`: sekret nie może leżeć w publicznym kodzie, a własny serwer jest
  sprzeczny z U-10.
- Miniatura okładki w każdym wierszu: O-1.

## Warunki sukcesu

Ocenia właściciel na swoim rezydencie, scenariusze w planie.

- K-1. Właściciel loguje się do MAL i AniList z Ustawień bez przepisywania kodów (poza wklejeniem tokenu AniList)
  i widzi liczby wpisów obu kont.
- K-2. Po pierwszej synchronizacji AniList ma te same wpisy, statusy, oceny i postępy co MAL, poza zgłoszonymi
  rozbieżnościami; sprawdza to na stronach obu serwisów na próbce wybranej przez siebie.
- K-3. Zmiana postępu, statusu, oceny, dodanie i usunięcie w Liście są widoczne na obu stronach po odświeżeniu.
- K-4. Zmiana zrobiona bez sieci trafia na oba serwisy po powrocie sieci, także po restarcie AniShift; wychodzi przy
  najbliższej sesji interaktywnej (Panel albo Ustawienia).
- K-5. Zmiana zrobiona w aplikacji AniList na telefonie pojawia się w Liście i na MAL po odświeżeniu (przy D-04 w
  wariancie dwustronnym).
- K-6. Oznaczenie odcinka w Bibliotece zmienia postęp na obu listach.
- K-7. Subskrypcja założona z Listy zaczyna od następnego odcinka do obejrzenia.
- K-8. Spis bieżącego sezonu pokazuje wszystkie wpisy AniList tego sezonu z okładką, tytułem i dniem emisji; z karty
  działa subskrypcja, pobranie i dodanie do listy.
- K-9. Wygląd Listy i zakładki Anime właściciel przyjmuje na swoim terminalu.
- K-10. Testy jednostkowe reguł statusów, ocen, porównania i kolejki przechodzą na danych o kształcie potwierdzonym
  odczytem z prawdziwych serwisów; bramki jakości z root `AGENTS.md` przechodzą.

## Odpowiedź na pytanie „czy AniShift zapewni listę jak na MAL”

Tak, poza jednym elementem:

| Element z listy właściciela | W AniShift |
|---|---|
| zakładki EVERYTHING, CURRENT, COMPLETED, PAUSED, DROPPED, PLANNED | filtry statusów z liczbami (W-13) |
| wyszukiwarka | `/` (W-14) |
| numer, tytuł, średnia, ocena właściciela | kolumny (W-15) |
| postęp „3 / 12” z „+” | kolumna z klikalnym „+” i klawisze (W-22) |
| data startu i końca emisji, sezon, typ, gatunki | kolumny, chowane na wąskim terminalu (W-15, W-16) |
| duży podgląd okładki po najechaniu | slot okładki za kursorem i myszą (W-17) |
| ikony edycji przy wierszu | klawisze wiersza i formularz (W-24–W-27); klikalne „+” |
| mała okrągła okładka z ikoną statusu | **nie**: kolorowa ikona statusu w wierszu, okładka w slocie (O-1) |

## Nierozstrzygnięte

Decyzje właściciela D-01–D-09. Każda zmienia zakres albo zachowanie; przy każdej jest rekomendacja. Pod nimi
ustalenia techniczne T-1–T-4, przyjęte domyślnie; właściciel może je zmienić, ale nie musi o nich decydować.

- **D-01. Gdzie żyje lista.**
  - A: serwisy są źródłem prawdy, MAL główny, AniList lustro, AniShift ma kopię roboczą i kolejkę.
  - B: własna baza AniShift jest źródłem prawdy, oba serwisy to kopie.
  - C: AniList główny, MAL lustro.
  - Rekomendacja: **A**. Twoja lista żyje na MAL, regulamin MAL pozwala trzymać dane tylko „przez okres rozsądnie
    potrzebny” do działania aplikacji, a regulamin AniList zakazuje „backup or data storage service” i konkurencyjnych
    trackerów. Przy A AniShift jest klientem obu serwisów, a zmiany z telefonu nie wymagają osobnego scalania z trzecią
    bazą. Koszt: bez sieci Lista pokazuje stan z ostatniego odświeżenia (zmiany i tak czekają w kolejce).
- **D-02. AniList a punkt 5 regulaminu.** AniList od 2026-08-18 zakazuje swojego API w „anime and manga list or tracker
  services”; zakaz obejmuje „all data provided through the API, including both user data and media data”. Prośby o
  wyjątek autor regulaminu odrzuca („No you can't use the API.”). Granicy między klientem listy a konkurencyjnym
  trackerem regulamin nie wyznacza. Najgorszy skutek nie dotyczy tylko list: AniList może odebrać dostęp klientowi
  zarejestrowanemu na twoje konto, zablokować samo konto albo zablokować IP. Blokada IP wyłącza też katalog, na którym
  dziś stoją wyszukiwanie, subskrypcje, rozpoznanie Biblioteki i okładki.
  - A: synchronizować AniList jako lustro MAL, z wyłącznikiem w Ustawieniach (W-37). Wiersze, okładki i statystyki
    Listy pochodzą z MAL (poza wpisami, które są tylko na AniList), więc wyłączenie AniList nie psuje Listy. AniShift
    czyta jednak twoją listę AniList przy każdym odświeżeniu (przy wejściu na Listę, gdy kopia ma ponad 5 minut, i na
    klawisz; pełna lista anime i mangi, co najmniej 3 zapytania, po jednym więcej na każde kolejne 500 wpisów
    rodzaju), czyta wpis przed zmianą, gdy dane mają ponad 5 minut, i zapisuje każdą zmianę (1–2 zapytania na zmianę).
    Pierwsza synchronizacja to jeden zapis na każdy wpis do dodania albo zmiany, przy kilkuset wpisach kilkaset
    zapisów w kilkanaście do kilkudziesięciu minut (T-2). Ryzyko przyjęte świadomie.
  - B: nie synchronizować AniList; lista tylko na MAL; AniList zostaje w katalogu jak dziś.
  - C: zapytać AniList przed pracą (odpowiedź najpewniej brzmi „nie”, a pytanie ujawnia projekt).
  - Rekomendacja: **A, jeśli akceptujesz najgorszy skutek; inaczej B**. Prawdopodobieństwa sankcji nie da się
    zmierzyć. A ogranicza zasięg: ruch do AniList to kilka zapytań na odświeżenie i na zmianę, bez pobierania
    katalogu na zapas, a Lista działa bez AniList. B usuwa ryzyko dla list, ale zostawia ręczne prowadzenie AniList albo jego porzucenie. Spis sezonu i
    szczegóły tytułu (etap 6) używają katalogu AniList tak samo jak dzisiejsze wyszukiwanie w każdym wariancie.
- **D-03. Znaczenie licznika postępu.** Dziś licznik N na MAL znaczy u ciebie „odcinek N oglądam następny”; serwisy
  traktują go jako „obejrzano N”, z tego liczą statystyki i tak ustawi go klawisz „obejrzane”. Decyzja musi zapaść
  przed pierwszym zapisem AniShift na MAL (etap 3), bo „+” i automatyczne „obejrzane” (W-23) już zależą od znaczenia.
  - A: przejść na znaczenie serwisów: postęp = liczba obejrzanych, następny do obejrzenia = postęp + 1. Jednorazowy
    skrypt pokazuje wpisy „oglądam”, „wstrzymane” i „porzucone” z licznikiem i proponowaną korektą (N → N−1), zapisuje
    na MAL tylko po twoim zatwierdzeniu, przed pierwszym zapisem z AniShift. Koszt: od tej chwili także w aplikacji MAL
    i na stronie ustawiasz licznik jako „obejrzane”; stary zwyczaj na telefonie sprawi, że szkic subskrypcji z Listy
    pominie jeden odcinek.
  - B: przejść na znaczenie serwisów bez korekty: obecne liczniki są o 1 za duże do najbliższego oznaczenia; przy
    tytule, gdzie licznik równa się liczbie odcinków minus 1, pierwsze „+” oznaczy tytuł jako obejrzany za wcześnie.
  - C: zostać przy twoim zwyczaju: „obejrzany odcinek k” ustawia licznik k+1, a ostatni odcinek ustawia status
    „obejrzane”. Koszt: licznik dochodzi do liczby odcinków o jeden odcinek za wcześnie (wtedy serwis może sam uznać
    tytuł za obejrzany), a statystyki odcinków i dni są zawyżone o jeden odcinek na każdy oglądany tytuł.
  - Rekomendacja: **A**. Reguła subskrypcji (I-4) zostaje w każdym wariancie, bo mówi o „następnym odcinku do
    obejrzenia”, nie o liczbie; zmienia się tylko arytmetyka.
- **D-04. Ten sam wpis zmieniony różnie w dwóch miejscach**: w MAL i w AniList poza AniShift albo w serwisie (np. na
  telefonie) i w kolejce AniShift czekającej bez sieci.
  - A: wygrywa nowsza zmiana (pola `updated_at` serwisów i czas zmiany w kolejce), AniShift wyrównuje drugą stronę i
    mówi o tym komunikatem z liczbą wpisów; zmniejszenie postępu zawsze widać w rozbieżnościach (W-32b). Reguła
    obejmuje cały wpis, nie pojedyncze pola: przegrana strona traci wszystkie swoje zmiany tego wpisu. Przykład:
    zmieniasz ocenę na telefonie, potem bez sieci postęp w AniShift; wygrywa wpis z AniShift i ocena z telefonu
    przepada (komunikat ją liczy). Przy działającej sieci AniShift najpierw czyta wpis starszy niż 5 minut i zmienia
    tylko swoje pola (W-22a), więc strata dotyczy zmian bez sieci i zmian z telefonu z ostatnich 5 minut.
  - B: wygrywa zawsze MAL (jeden kierunek, zmiany z aplikacji AniList giną).
  - C: każdy taki wpis czeka na twój wybór w rozbieżnościach.
  - Rekomendacja: **A**. Przypadek jest rzadki (edycja na dwóch serwisach między odświeżeniami), a A nie zatrzymuje
    pracy. C jest bezpieczne, ale przy kilku wpisach staje się ręczną robotą, której chcesz uniknąć.
- **D-05. Wpis usunięty w jednym serwisie poza AniShift.**
  - A: nie usuwać go w drugim; pokazać rozbieżność „usunięto na <serwis>” z akcjami „usuń też z <drugi>” i „przywróć”.
    Twoje czekające zmiany tego wpisu czekają w rozbieżności: „przywróć” odtwarza wpis z nimi (bez nich z wartością
    z drugiego serwisu), „usuń też z <drugi>” je kasuje. Wpis usunięty w obu serwisach bez czekających zmian znika z
    Listy bez pytania.
  - B: usuwać automatycznie w drugim.
  - Rekomendacja: **A**. Usunięcie jest jedyną zmianą, której nie da się odtworzyć z drugiego serwisu po pomyłce;
    żadne z przeczytanych narzędzi nie propaguje usunięć automatycznie.
- **D-06. Ustawienia konta AniList przed pierwszą synchronizacją** (tylko przy D-02 A).
  - Aktywność: każdy zapis listy na AniList tworzy wpis aktywności na twoim profilu i w kanale obserwujących;
    pierwsza synchronizacja to kilkaset wpisów naraz. A: wyłączasz aktywność list w ustawieniach AniList przed
    pierwszą synchronizacją. B: przyjmujesz ją świadomie.
  - Skala ocen: twoje oceny MAL to 0–10. A: ustawiasz na AniList skalę `10 Point` (całkowitą), oceny przechodzą bez
    strat. B: zostaje obecna skala; AniShift przelicza, a oceny z ułamkiem albo w skali 5 i 3 zaokrągla.
  - Rekomendacja: **A i A**. Chcesz listy, nie portalu społecznościowego; obie zmiany to jedno kliknięcie w
    ustawieniach AniList, sprawdzane w etapie 0. Czy MAL pokazuje zmiany listy jako „ostatnie aktualizacje” na
    profilu, sprawdza etap 0.
- **D-07. Tryb oznaczania obejrzanych.**

  | Tryb | Jak działa | Ocena |
  |---|---|---|
  | Ręczny | klawisz „obejrzane” w Bibliotece i „+” w Liście | dokładny, bez zgadywania; jeden klawisz na odcinek |
  | Półautomatyczny | po otwarciu odcinka z AniShift panel przy następnym powrocie pyta jedną linią „Obejrzany <tytuł> E5? Enter tak · Esc nie” | oszczędza szukanie wiersza; pytanie bywa zbędne, gdy przerwiesz oglądanie |
  | Automatyczny | otwarcie odcinka z AniShift oznacza go od razu | bez działania, ale błędny przy przerwanym oglądaniu; dokładny dopiero z odtwarzaczem, który zna pozycję (PlayShift) |

  - Rekomendacja: **ręczny teraz, półautomatyczny jako opcja w Ustawieniach (domyślnie wyłączona)**, automatyczny
    odłożony do PlayShift.
- **D-08. Zakładka i etykiety.**
  - Pozycja: Anime, **Lista**, Subskrypcje, Przetwarzanie, Biblioteka.
  - Etykiety filtrów: polskie (Wszystko, Oglądam, Obejrzane, Wstrzymane, Porzucone, Planowane) czy angielskie z twojej
    listy MAL (EVERYTHING, CURRENT…).
  - Sezon: „Zima 2026” czy „Winter 2026”; gatunki i typy w zapisie serwisu (Action, TV).
  - Rekomendacja: pozycja jak wyżej, **polskie etykiety i sezony**, bo cały panel mówi po polsku; gatunki i typy
    bez tłumaczenia.
- **D-09. Import a subskrypcje.**
  - A: import niczego nie subskrybuje; subskrypcję zakłada klawisz w Liście, plus jednorazowy ekran „subskrybuj
    oglądane” do zaznaczenia (W-43).
  - B: import sam subskrybuje każdy emitowany wpis „oglądam”.
  - Rekomendacja: **A**. Subskrypcja pobiera pliki i zużywa miejsce; B założyłaby ich kilkadziesiąt bez twojego
    przeglądu.

### Ustalenia techniczne przyjęte domyślnie

- **T-1. Ochrona tokenów:** katalog zawężony do konta Windows (`icacls`, jak profil ElevenReadera) i plik zaszyfrowany
  kluczem konta (DPAPI przez `ctypes`, bez nowej zależności). Powód: token AniList daje prawie pełny dostęp do konta
  przez rok, bez zakresów. Koszt: po przeniesieniu folderu na inny komputer albo konto Windows trzeba zalogować się
  ponownie.
- **T-2. Pierwsze wypełnienie AniList:** przez API po zatwierdzeniu planu (W-9), jedną drogą z bieżącą
  synchronizacją. Przy budżecie 15–20 zapytań na minutę 300 wpisów to około 15–20 minut, 600 około 30–40 minut.
  Awaryjnie: import XML z MAL na stronie AniList (możliwość do potwierdzenia w etapie 0), potem AniShift wyrównuje
  resztę.
- **T-3. Statystyki w podsumowaniu Listy:** anime z `anime_statistics` MAL (te same liczby co profil MAL), jeśli etap 0
  potwierdzi, że pole działa; inaczej i dla mangi liczone z listy w AniShift.
- **T-4. Manga i MangaShift:** lista mang i manhw tylko do śledzenia (status, ocena, rozdziały, tomy); połączenie z
  MangaShift osobnym tematem.
