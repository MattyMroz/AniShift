# Zakładka Lista: specyfikacja kompletnej wersji

Stan: w toku, przed oceną niezależnego recenzenta. Zastępuje pierwszą wersję zakładki, którą właściciel odrzucił
2026-12-23. Dane, zgodność z MAL i bezpieczeństwo opisuje [specification.md](specification.md); tu stoi tylko to, co
właściciel widzi i naciska.

## Cel

Właściciel prowadzi swoją listę MyAnimeList w panelu AniShift zamiast na stronie: widzi wszystko, co pokazuje jego lista
na MAL, i zmienia to klawiszem. Zakładka wygląda i działa jak Subskrypcje, Przetwarzanie, Biblioteka i Anime, które
uznał za zrobione poprawnie.

Najważniejsze: właściciel ogląda zakładkę dopiero wtedy, gdy działa w całości, także zmiany wpisów.

## Dlaczego pierwsza wersja odpadła

- Nie trzymała się istniejących zakładek: pusty nagłówek tytułu, zapis `2 / 13` zamiast `2/13`, dziury między kolumnami,
  romaji zamiast angielskiego tytułu.
- Gwiazdka przy ocenie nachodziła w terminalu właściciela na cyfrę.
- Okładki z MAL miały po bokach rozmyte paski.
- Poprawka ukryła kolumny, o które właściciel prosił. Zadaniem jest ułożenie informacji, nie ich usuwanie.

## Zasady

- **Z1.** Każdy element bierze się z istniejącej zakładki: tabela, nagłówki, odstępy, okładka, kolory, `[x]`, komunikaty,
  podpowiedzi, pomoc `?`. Nowy element powstaje tylko dla rzeczy, której panel nie ma, i jest wymieniony niżej.
- **Z2.** Innych zakładek się nie zmienia, poza klawiszem `E` z W18.
- **Z3.** Żadna informacja z W3 nie znika po to, żeby było luźniej. Kolumna znika wyłącznie z braku miejsca.
- **Z4.** Znak o niepewnej szerokości (★, ▲, emoji) nie stoi w tabeli.

## Wymagania: widok

- **W1. Miejsce.** Zakładka „Lista” stoi między Anime a Subskrypcjami.
- **W2. Filtry.** W linii pod zakładkami: `Wszystko · Oglądam · Obejrzane · Odłożone · Porzucone · Planowane`, każdy z
  liczbą wpisów. Pod nimi jedna linia: sortowanie i szukany tekst. Otwiera się na „Oglądam”.
- **W3. Kolumny**, w tej kolejności, z nagłówkami:
  - `Tytuł`: angielski, gdy MAL go zna, inaczej nazwa z MAL, tak jak `entry_title` w całym panelu;
  - `MAL`: średnia z dwoma miejscami, do prawej;
  - `Ocena`: ocena właściciela, sama liczba, do prawej;
  - `Odcinki`: `2/13`, zapis jak w Subskrypcjach; nieznana liczba to `2/?`;
  - `Gotowe`: ile odcinków tego wpisu leży gotowych w AniShift, jak w Subskrypcjach; puste, gdy żaden;
  - `Sezon`: `Lato 2023`;
  - `Typ`: `TV`, `Movie`, `OVA`, `ONA`, `Special`.
  Brak wartości to `–`. Kolumny mają stałą szerokość dla całego filtra, więc przewijanie niczym nie rusza.
- **W4. Szerokość.** Przy 120 kolumnach z okładką widać wszystkie kolumny, a tytuł ma co najmniej 28 znaków. W węższym
  oknie znikają kolejno: Typ, Sezon, MAL, Gotowe, Ocena. Tytuł i Odcinki zostają zawsze. Ukryte wartości wybranego wiersza
  stoją w linii pod tabelą, tak jak dziś `gotowe 0` w Subskrypcjach.
- **W5. Linia pod tabelą** dla wybranego wiersza: nazwa z MAL, gdy tabela pokazuje angielską, i gatunki. Ucięty tytuł
  powtarza się tam w całości, jak w Bibliotece.
- **W6. Okładka** jak w Bibliotece: jedna, przy tabeli, idzie za kursorem i myszą. Okładka z MAL wypełnia ramkę przez
  przycięcie, bez pasków po bokach. Brak okładki nie przesuwa tabeli.
- **W7. Kolejność.** `T` przełącza: domyślna, tytuł, ocena, średnia MAL, data emisji, sezon, ile odcinków zostało,
  ostatnio zmienione. Domyślna to: najpierw wpisy z większą liczbą gotowych niż obejrzanych odcinków, potem wpisy z
  subskrypcją, potem ostatnio zmienione. Nieznane wartości stoją na końcu.
- **W8. Szukanie.** `/` jak w Bibliotece, po każdej nazwie tytułu.
- **W9. Stany.** Brak identyfikatora, niezalogowany, pierwsze czytanie, bez sieci, przerwa z odliczaniem, czekające
  zmiany, pusty filtr i brak wyniku mają własne zdanie w miejscu, w którym inne zakładki pokazują komunikat.

## Wymagania: zmiany

Każda zmiana jest widoczna od razu, trafia do kolejki i na MAL sama. Działa na zaznaczonych wpisach, a bez zaznaczenia na
wierszu pod kursorem.

- **W10. `+` i `−`** zmieniają liczbę odcinków o jeden. Ostatni odcinek ustawia Obejrzane i mówi o tym. `−` z Obejrzanych
  wraca do Oglądam.
- **W11. Cyfry `1`–`9`, `0` jako 10** ustawiają ocenę. Komunikat podaje ją słowami właściciela: 10 arcydzieło, 9 ma fajny
  pomysł, 8 coś ją wyróżnia, 7 normalna, 6 przeciętniak, 5 i niżej szkoda czasu.
- **W12. `C`** ustawia Obejrzane z pełną liczbą odcinków i podpowiada ocenę cyfrą, gdy oceny nie ma.
- **W13. `Enter`** otwiera formularz wpisu: Status, Ocena, Odcinki. `↑↓` wybiera wiersz, `←→` zmienia wartość, cyfry
  wpisują dowolną liczbę, `Enter` zapisuje, `Esc` wychodzi bez zmian. Formularz pozwala też na pełną liczbę odcinków ze
  statusem innym niż Obejrzane i na skasowanie oceny.
- **W14. `Space` i `A`** zaznaczają wiersze jak w Anime i Bibliotece (`[x]`). Zmiana więcej niż 20 wpisów naraz pyta o
  drugie naciśnięcie i podaje liczbę.
- **W15. `Ctrl+Z`** cofa ostatnią zmianę w całości, także zbiorową i usunięcie. Kolejne cofają wcześniejsze, do zamknięcia
  panelu.
- **W16. `Del`** usuwa wpis z listy MAL po drugim naciśnięciu, bo to jedyne miejsce, w którym ginie ocena.
- **W17. `N`** dodaje tytuł: szukanie w MAL, wyniki w tej samej tabeli ze stanem na liście, `Enter` dodaje jako Planowane i
  otwiera formularz.

## Wymagania: połączenie z AniShift

- **W18. `E` „obejrzane”** na odcinku w Bibliotece i w odcinkach subskrypcji ustawia na MAL liczbę obejrzanych na numer
  tego odcinka w obrębie wpisu. Nigdy jej nie obniża. Gdy wpisu nie ma na liście, dodaje go jako Oglądam. Komunikat podaje
  tytuł i liczbę.
- **W19. `D` „pobierz”** otwiera odcinki wpisu w zakładce Anime z zaznaczonymi trzema następnymi do obejrzenia; `A`
  zaznacza wszystkie, `D` pobiera.
- **W20. `S` „subskrybuj”** zakłada subskrypcję wpisu, jak w Anime.
- **W21.** Pary numerów MAL i AniList zna rezydent. Gdy pary nie ma, akcja mówi to jednym zdaniem i nic nie zgaduje.
  Pobranie i usunięcie pliku nigdy nie zmienia listy na MAL.
- **W22.** Tytuł z gotowymi odcinkami, którego nie ma na liście, stoi na górze „Wszystko” i „Oglądam” z oceną i odcinkami
  `–`; `Enter` i `+` dodają go do listy.

## Wymagania: manga, manhwa i nowelki

- **W23. `G`** przełącza Anime i Mangi w tej samej zakładce; wybrany rodzaj widać w linii sortowania. Kolumny: Tytuł, MAL,
  Ocena, `Rozdziały`, `Tomy`, `Start` (rok), Typ (`Manga`, `Manhwa`, `Manhua`, `Light Novel`). Filtry nazywają się Czytam i
  Przeczytane. Formularz ma Rozdziały i Tomy. `D`, `S` i `E` dla mang nie istnieją.

## Wymagania: działanie

- **W24.** Przy 2500 wpisach ruch kursora i zmiana wpisu odpowiadają w czasie poniżej 50 ms, filtr i sortowanie poniżej
  150 ms, mierzone bez terminala.
- **W25.** Odrzucona albo przegrana zmiana (`notices` rezydenta) pokazuje komunikat z tytułem także wtedy, gdy przyszła
  przy zamkniętym panelu. Każdy komunikat jest pokazany raz.
- **W26.** Panel bez połączenia z rezydentem, z uszkodzoną albo pustą listą nie traci kursora ani wpisanego tekstu.
- **W27.** Pomoc `?` opisuje każdy klawisz zakładki, a stopka mieści najważniejsze: `Enter edytuj`, `+ −`, `C`, `F`, `T`,
  `/`.

## Klawisze zajęte przez cały panel

`↑↓`, `←→`, `Tab`, `Esc`, `?`, `O`, `K`, `L`, `M`, `U`. Zakładka ich nie zmienia. `C` oznacza „kopiuj” tylko tam, gdzie ten
klawisz już tak działa; na Liście kopiowanie zostaje pod zaznaczeniem myszą i `Ctrl+C`.

## Poza zakresem

- Daty początku i końca oglądania, powtórki, notatki i tagi z MAL.
- Sezony ([seasons-plan.md](https://github.com/MattyMroz/AniShift/pull/199)), opisy, obsada, pobieranie mang.

## Warunki przyjęcia

- [ ] Każde wymaganie W1–W27 ma test albo opisaną próbę na działającym panelu.
- [ ] Zrzuty 120×32, 80×24 i 200×40 zestawione z Subskrypcjami i Biblioteką w tych samych rozmiarach: ten sam układ,
  nagłówki, odstępy i podpowiedzi.
- [ ] Panel przeszedł w prawdziwej konsoli Windows pełną drogę: filtr, szukanie, `+`, `−`, ocena, `C`, formularz,
  zaznaczenie kilku, `Ctrl+Z`, dodanie, usunięcie, `D`, `S`, `E`, manga.
- [ ] Próba na prawdziwym koncie na tytule spoza listy, usuniętym na końcu, przez klawisze panelu.
- [ ] Niezależny recenzent nie znalazł różnicy między tą specyfikacją a działaniem.
