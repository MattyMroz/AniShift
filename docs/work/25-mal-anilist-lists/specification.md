# Lista MyAnimeList w AniShift

Stan: w toku

Zgłoszenia: [#160](https://github.com/MattyMroz/AniShift/issues/160) (lista),
[#161](https://github.com/MattyMroz/AniShift/issues/161) (sezony). Fakty o API i źródła:
[research/api-and-sync.md](research/api-and-sync.md).

## Cel

Właściciel prowadzi swoją listę MyAnimeList (MAL) w AniShift zamiast na stronie. Zmiana w AniShift jest widoczna na MAL,
a zmiana na MAL w AniShift. Uda się, gdy przez tydzień codziennego oglądania nie musi otwierać strony MAL, żeby coś
zaznaczyć, ocenić albo dodać.

Najważniejsze: lista anime ze statusem, oceną i liczbą obejrzanych odcinków, którą zmienia się jednym klawiszem.

## Powód

Strona MAL zacina przeglądarkę, a śledzenie obejrzanych odcinków jest osobną ręczną pracą obok AniShift, który i tak wie,
co pobrał. Wynik jest dla jednej osoby, na jej komputerze.

## Nazwy

- **Lista**: nowa zakładka panelu z wpisami z MAL.
- **Wpis**: jeden tytuł na liście: status, ocena, postęp.
- **Postęp**: liczba obejrzanych odcinków (przeczytanych rozdziałów i tomów), tak jak rozumie ją MAL. Następny odcinek do
  obejrzenia to postęp + 1.
- **Status**: Oglądam, Obejrzane, Odłożone (`on_hold`), Porzucone, Planowane; dla mangi Czytam i Przeczytane.
- **Kolejka**: zmiany zrobione w AniShift, których MAL jeszcze nie przyjął.

## Ustalenia

### Zakres

- Jedynym połączonym kontem jest MAL, bo właściciel prowadzi listę tylko tam, a regulamin AniList zakazuje użycia ich API
  w programach z listami.
- Lista bierze wszystkie swoje dane, także okładki, z API MAL, bo wtedy nie zależy od AniList.
- Lista obejmuje anime, mangę, manhwę, manhuę i nowelki. Anime jest pierwsze, reszta dochodzi w tej samej zakładce.
- MAL jest źródłem prawdy. AniShift trzyma kopię roboczą, żeby lista kilku tysięcy wpisów otwierała się bez czekania na
  sieć.

### Lista

- Tabela z jedną dużą okładką obok, która zmienia się z kursorem i myszą, jak w Bibliotece, bo terminal pokazuje jeden
  obraz naraz.
- Kolumny: tytuł, ocena właściciela, postęp „2 / 13”. Średnia MAL, sezon, typ i gatunki stoją w jednej linii pod tabelą
  dla wybranego wiersza, bo jako kolumny zaśmiecały tabelę. Ocena jest samą liczbą, bo gwiazdka nachodziła na cyfrę.
- Okładka z MAL wypełnia ramkę przez przycięcie, bez dorobionych pasków po bokach.
- Filtry statusów z liczbą wpisów i filtr Wszystko. Wyszukiwarka `/` zna wszystkie formy tytułu, bo właściciel nie
  pamięta, czy widział tytuł po angielsku, czy po japońsku.
- Tytuł, którego AniShift pobrał więcej odcinków, niż jest zaznaczonych, stoi na samej górze i pokazuje obie liczby, bo
  skończona subskrypcja znika, pliki bywają usunięte, a osobny filtr byłby kolejną rzeczą do pamiętania.
- Sortowanie zmienia jeden klawisz: domyślne (najpierw tytuły z subskrypcją, potem ostatnio zmienione), tytuł, ocena, data
  emisji, sezon, ile odcinków zostało.
- Tytuł nadawany przez dwa sezony należy do sezonu, w którym wystartował, bo tak zapisuje go MAL.
- Panel jest po polsku, a gatunki i typy zostają w zapisie MAL.

### Zmiana wpisu

- `+` i `−` zmieniają postęp o jeden; ocenę ustawia cyfra (1–9, `0` to 10); `C` ustawia Obejrzane z pełną liczbą odcinków
  i pyta o ocenę; `Enter` otwiera formularz ze statusem, oceną i dowolną liczbą odcinków; `Spacja` zaznacza kilka wpisów do
  wspólnej zmiany; `Ctrl+Z` cofa ostatnią zmianę.
- Postęp równy liczbie odcinków zmienia status na Obejrzane i mówi o tym.
- Formularz podpisuje oceny słowami właściciela: 10 arcydzieło, 9 ma fajny pomysł, 8 coś ją wyróżnia, 7 normalna,
  6 przeciętniak, 5 i niżej szkoda czasu.
- Tytuł dodaje się do listy z wyszukiwarki i z sezonu. Usunięcie wpisu pyta o potwierdzenie.
- Obejrzane zaznacza się ręcznie: na Liście, w Bibliotece i przy subskrypcji, bo AniShift nie wie, czy odcinek obejrzano
  do końca. Pobranie i usunięcie pliku nigdy nie zmienia listy.
- Numer odcinka zaznaczony w Bibliotece to numer w obrębie wpisu, nie numer z nazwy pliku.

### Subskrypcje i pobieranie

- Import listy niczego nie subskrybuje i nie pobiera; robi to tylko właściciel.
- Pobieranie z Listy otwiera istniejący ekran wyboru odcinków z zaznaczonymi trzema następnymi do obejrzenia, a `A`
  zaznacza wszystkie, bo długa seria zapełniłaby dysk.

### Zgodność z MAL

- Zmiana jest widoczna od razu i czeka w kolejce, aż MAL ją przyjmie; kolejka przeżywa brak sieci i restart.
- Gdy ten sam wpis zmieniono na MAL i w AniShift, wygrywa nowsza zmiana, a panel o tym mówi.
- Wpis usunięty na MAL znika z Listy. Niepełny odczyt listy niczego nie zmienia, bo brak strony wyglądałby jak usunięcie.
- AniShift zapisuje tylko status, ocenę i postęp; powtórek, notatek, tagów i dat nie zmienia.
- Listę czyta tylko otwarty panel albo komenda. Czekające zmiany wysyłają się zawsze, gdy działa AniShift. Zapytania idą pojedynczo, najwyżej jedno na sekundę, a odmowa MAL wstrzymuje
  je z widocznym odliczaniem.
- Każda odrzucona zmiana ma komunikat w panelu i wpis w logu.

### Próba API MAL (2026-12-22, prawdziwe konto)

- Pełna lista z wszystkimi kolumnami przychodzi stronami po 1000 wpisów, około 2 sekund na stronę. Średniej, sezonu, dat,
  okładki albo liczby odcinków brakuje w pojedynczych wpisach, więc każde z tych pól może być puste.
- Aplikacja typu `other` działa bez sekretu, z PKCE `plain`. Dostęp jest ważny 31 dni i odświeża się bez udziału
  właściciela.
- Pełna liczba odcinków nie zmienia statusu na `completed`, więc AniShift wysyła oba pola. `completed` samo ustawia pełną
  liczbę odcinków, nawet gdy zapytanie podaje mniejszą.
- Postęp większy niż liczba odcinków MAL po cichu przycina, a ocenę spoza 0–10 odrzuca kodem 400.
- Usunięcie wpisu, którego nie ma, zwraca 200, więc można je bezpiecznie powtórzyć.
- Wyszukiwarka mang zwraca też nowelki (`light_novel`).
- Kod AniShift na prawdziwym koncie (2026-12-23): wyszukiwarka oddaje stan z listy taki sam jak pełny odczyt, `score=0`
  i postęp 0 są zapisywane, a obniżenie liczby odcinków razem ze statusem Oglądam działa. Jedna zmiana trwa około 3 sekund.

### Jednorazowy porządek

Zrobiony 2026-12-23: każda zmiana została potwierdzona ponownym odczytem listy.

- Liczniki tytułów Oglądam, Odłożone i Porzucone zmniejszają się o jeden, bo właściciel wpisywał numer następnego odcinka.
  Zero zostaje zerem.
- Wpisy Porzucone przechodzą do Odłożone, bo właściciel ich nie porzucił.
- Obie zmiany robi skrypt w `scripts/tmp/`: pokazuje pełną listę, zapisuje kopię obecnych wartości i wysyła dopiero po
  zgodzie właściciela, przed pierwszą zmianą z panelu.

### Sezony

- Druga część pracy, po Liście. Zakładka Anime dostaje widok sezonu: lista tytułów z jedną dużą okładką, datą, gatunkami i
  studiem, przełączanie sezonów, dodanie do listy i subskrypcja.
- Klawisz otwiera zwiastun w przeglądarce, bo po nim właściciel wybiera anime.
- Dane sezonu i link do zwiastuna daje AniList bez konta, tak jak dzisiejszej wyszukiwarce, i nie są zapisywane na dysku.

### Bezpieczeństwo

- Logowanie otwiera stronę MAL w przeglądarce i wraca samo do AniShift. Odbiór działa tylko na adresie tego komputera i
  tylko w czasie logowania.
- Token leży w `config/`, zaszyfrowany kluczem konta Windows, poza gitem. Identyfikator aplikacji MAL wpisuje właściciel.
- Token, identyfikator, nazwa konta i tytuły z listy nie trafiają do logów ani do repozytorium, bo jest publiczne.

### Obsługa przez agenta

- Lista dostaje komendy AniShift z wynikiem w JSON, żeby agent mógł ją czytać i zmieniać na polecenie właściciela.

## Odrzucone

- Konto i lista AniList oraz zgodność dwóch serwisów, bo właściciel z tej listy nie korzysta, a regulamin tego zabrania i
  grozi blokadą adresu, od którego zależy wyszukiwarka.
- Osobny filtr „Do zaznaczenia” i podział Oglądam na dwie części, bo wystarcza kolejność na liście.
- Automatyczne zaznaczanie po otwarciu odcinka, bo zaliczyłoby też odcinek przerwany po minucie.
- Pozostanie przy liczniku „następny odcinek”, bo tytuł kończyłby się o odcinek za wcześnie, a statystyki by się nie
  zgadzały.
- Kafelki sezonu z okładkami w trzech kolumnach, bo terminal pokazuje jeden obraz naraz; mogą wrócić na stronie
  internetowej.
- Opisy tytułów, bo właściciel ich nie czyta, a po angielsku ich nie chce.
- Osobny serwer MCP, bo wystarczają komendy.

## Otwarte

- Ostateczny wygląd Listy: ocenia właściciel na działającej wersji w swoim terminalu.
- Obsada, opisy i materiał na podsumowania sezonów: [#192](https://github.com/MattyMroz/AniShift/issues/192), dopiero gdy
  będzie funkcja, która ich użyje.
- Pobieranie mangi i manhwy: [#193](https://github.com/MattyMroz/AniShift/issues/193), po zbadaniu źródeł.
