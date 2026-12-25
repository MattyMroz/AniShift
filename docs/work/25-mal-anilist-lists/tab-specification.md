# Zakładka Lista: specyfikacja kompletnej wersji

Stan: w toku, poprawiona po dwóch ocenach recenzenta. Zastępuje pierwszą wersję zakładki, którą właściciel odrzucił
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
- **Z4.** Znak o niepewnej szerokości (★, ▲, emoji) nie stoi w tabeli jako nasz znak. Gdy jest w tytule, dostaje po sobie
  spację, bo terminal rysuje go szerzej, niż liczy, i zasłania następną literę.

## Wymagania: widok

- **W1. Miejsce.** Zakładka „Lista” stoi między Anime a Subskrypcjami.
- **W2. Filtry.** W linii pod zakładkami: `Wszystko · Oglądam · Obejrzane · Odłożone · Porzucone · Planowane`, każdy z
  liczbą wpisów; w wąskim oknie łamią się na dwie linie, a liczby zostają. Pod nimi jedna linia: sortowanie i szukany
  tekst. Otwiera się na „Oglądam”, bo tam właściciel coś zmienia codziennie; „Wszystko” jest o jedno naciśnięcie `F`.
- **W3. Kolumny**, w tej kolejności, z nagłówkami:
  - `Tytuł`: angielski, gdy MAL go zna, inaczej nazwa z MAL, tak jak `entry_title` w całym panelu;
  - `MAL`: średnia z dwoma miejscami, do prawej;
  - `Ocena`: ocena właściciela, sama liczba, do prawej;
  - `Odcinki`: `2/13`, zapis i kolor jak w Subskrypcjach: zielone, gdy obejrzano choć jeden odcinek; nieznana liczba to
    `2/?`. Tak samo wyglądają Rozdziały mang i wyniki wyszukiwarek;
  - `Sezon`: `Lato 2023`; rok stoi w całej tabeli, także w wynikach `N`, w jednej kolumnie niezależnie od nazwy sezonu
    (`Lato   2026` pod `Jesień 2026`), a kolumna nie jest szersza niż najdłuższy sezon listy. W opisie pod tabelą
    zostaje jedna spacja;
  - `Typ`: `TV`, `Movie`, `OVA`, `ONA`, `Special`.
  Liczby pobranych odcinków Lista nie pokazuje, bo widać ją w Subskrypcjach. Brak wartości to `–`, nigdy zielona. Kolumny mają jedną szerokość dla całej listy danego rodzaju, więc ani przewijanie, ani zmiana
  filtra, sortowania czy szukanego tekstu nie rusza tabeli.
- **W4. Szerokość.** Przy 120 kolumnach z okładką widać wszystkie kolumny, a tytuł ma co najmniej 28 znaków. Gdy tytuł
  miałby mniej, znikają kolejno: Typ, Sezon, MAL, Ocena. Potem tytuł skraca się do 12 znaków i dopiero wtedy znika
  okładka. Tytuł i Odcinki zostają zawsze. Ukryte wartości wybranego wiersza stoją w opisie pod tabelą, tak jak dziś
  `gotowe 0` w Subskrypcjach.
- **W5. Pod tabelą** są dwa osobne miejsca. Pierwsza linia należy do komunikatu, pytania o drugie naciśnięcie i stanu
  połączenia; opis wiersza nigdy jej nie zajmuje ani nie obcina. Gdy komunikat i stan nie mieszczą się obok siebie, stan
  zajmuje następną linię, a opis ma o jedną mniej. Następne linie opisują wybrany wiersz: ukryte kolumny, bo ich wartości
  nie ma nigdzie indziej, ucięty tytuł w całości, nazwa z MAL, gdy tabela pokazuje angielską, emisja od–do i gatunki.
  Przy każdym gatunku stoi ikonka ze skórki MAL właściciela (`M-Clari.css` w `MyAnimeListCosplay`); motywy i grupy
  odbiorców, których skórka nie wyróżnia, mają własne ikonki dobrane w AniShift, a nieznany gatunek etykietę 🏷️. Ikonka i
  nazwa to jedna etykieta, której złamanie linii nigdy nie dzieli.
  Oba miejsca mają razem zawsze cztery linie, więc ruch kursora ani komunikat nie przesuwa tabeli; gdy opis się nie
  mieści, ucina się od końca, czyli od gatunków. W niskim oknie najpierw znikają linie opisu, a filtry i co najmniej
  jeden wiersz tabeli zostają.
- **W6. Okładka** jak w Bibliotece: jedna, przy tabeli, idzie za kursorem i myszą. Okładka z MAL wypełnia ramkę przez
  przycięcie, bez pasków po bokach. Ma 13 wierszy, a w niskim albo bardzo wąskim oknie 11 albo 9; w jeszcze mniejszym jej nie
  ma. Kursor nigdy nie zmienia jej rozmiaru ani miejsca. Brak okładki tytułu nie przesuwa tabeli. Okładki całej listy pobierają się w tle z góry:
  najpierw te przy kursorze, potem reszta pokazanego filtra, na końcu cała lista.
- **W7. Kolejność.** `T` albo kliknięcie „Sortowanie” otwiera okno wyboru jak przy kolumnach: domyślna, tytuł, ocena,
  średnia MAL, data emisji, sezon, ile odcinków zostało, ostatnio zmienione. W oknie nazwy zaczynają się wielką literą,
  jak kolumny, a po „Sortowanie:” małą, bo tam stoją w środku zdania. Bieżąca ma `●`, reszta `○`, bo wybiera się
  jedną; `↑↓` wybiera, kliknięcie albo `Space` zaznacza i sortuje od razu, a okno zostaje, `Enter` zaznacza i wraca, `Esc`
  wraca, tak samo jak w kolumnach i Ustawieniach. Nowa kolejność pokazuje listę od góry, a ta sama zostawia miejsce na
  liście. Domyślna to: najpierw wpisy, w których AniShift pobrał dalszy
  odcinek, niż właściciel obejrzał, także po usunięciu pliku, potem wpisy z subskrypcją i te, które właśnie wychodzą, potem ostatnio zmienione. Sortowanie po
  tytule i remisy używają nazwy, którą widać w tabeli. Nieznane wartości stoją na końcu.
- **W8. Szukanie.** `/` jak w Bibliotece, po każdej nazwie tytułu.
- **W9. Stany.** Brak identyfikatora, niezalogowany, pierwsze czytanie, bez sieci, przerwa z odliczaniem, czekające
  zmiany, pusty filtr i brak wyniku mają własne zdanie w miejscu, w którym inne zakładki pokazują komunikat.

## Wymagania: zmiany

Każda zmiana jest widoczna od razu, trafia do kolejki i na MAL sama. Działa na zaznaczonych wpisach, a bez zaznaczenia na
wierszu pod kursorem.

- **W10. `+` i `−`** zmieniają liczbę odcinków o jeden. Ostatni odcinek ustawia Obejrzane. `+` na Planowanym, Odłożonym i
  Porzuconym ustawia Oglądam, bo obejrzany odcinek znaczy, że właściciel wrócił do tytułu. `−` z Obejrzanych wraca do
  Oglądam, także przy nieznanej liczbie odcinków. Każda zmiana statusu jest nazwana w komunikacie.
- **W11. Cyfry `1`–`9`, `0` jako 10** ustawiają ocenę. Komunikat i formularz podają samą liczbę, bez opisu, bo ocena jest
  właściciela.
- **W12. `C`** ustawia Obejrzane z pełną liczbą odcinków i podpowiada ocenę cyfrą, gdy oceny nie ma.
- **W13. `Enter`** otwiera formularz wpisu pod kursorem: status, ocena, odcinki. Pod ścieżką stoją naraz wszystkie
  możliwości, wybrana jest niebieska, a z boku stoi okładka tytułu, żeby było widać, co się ocenia:

  ```text
                                  PANEL
           Anime · Lista · Subskrypcje · Przetwarzanie · Biblioteka
  ┌─────────┐
  │         │        Lista › The Apothecary Diaries Season 3
  │         │
  │ okładka │ ❯ Oglądam · Obejrzane · Odłożone · Porzucone · Planowane
  │         │
  │         │       brak · 1 · 2 · 3 · 4 · 5 · 6 · 7 · 8 · 9 · 10
  └─────────┘
                                −  0/12 +
  ```

  Nazw pól nie ma, bo możliwości mówią same za siebie; podpis mają tylko dwie liczby mangi, rozdziały i tomy. Wszystkie
  wiersze stoją na osi okna, pod `PANEL` i zakładkami, a okładka odsuwa je dopiero w wąskim oknie.

  `↑↓` wybiera pole, `←→` zmienia wartość, a kliknięcie wybiera możliwość albo naciska `−` i `+`. Żadna zmiana wartości
  niczego nie przesuwa, dlatego liczba ma stałe miejsce na wszystkie cyfry. Okładka bierze największy rozmiar z Listy,
  który się mieści, a możliwości łamią się obok niej; znika dopiero, gdy zostaje na nie mniej niż 30 znaków, oraz przy
  kilku zaznaczonych wpisach. Tak samo wygląda formularz otwarty w zakładce Anime (W29). W niskim oknie
  znikają odstępy, potem widać samą wybraną wartość z nazwą pola, a w najniższym tylko tyle pól, ile się mieści, zawsze z
  wybranym. Klawisze całego panelu (`Tab`, `O`, `K`, `L`,
  `M`, `U`) w formularzu nie działają; kliknięcie w zakładkę działa.
  - Zapis jest automatyczny: wyjście z formularza zapisuje to, co widać. Tak działa `Esc` i `Enter`, zmiana zakładki,
    wyjście z panelu i zamknięcie okna przez program. Jeden formularz to jedna zmiana na MAL i jedno `Ctrl+Z`; wartości
    miniętych po drodze MAL nie dostaje, bo samo przejście przez Obejrzane ustawiłoby pełną liczbę i datę końca.
    Komunikat po wyjściu mówi, co zapisano, i podpowiada `Ctrl+Z`.
  - Zapis, który nie może pójść sam, nigdy nie przepada po cichu. Gdy wpis zmieniono na MAL w trakcie edycji albo zmiana
    obejmuje ponad 20 wpisów (W14), każde wyjście, także kliknięcie zakładki i otwarcie panelu z zasobnika, zostawia
    właściciela na Liście z formularzem i pytaniem: `Enter` zapisuje to, co widać, `Esc` wychodzi bez zapisu i mówi to.
    Tak samo, gdy kończy się proces w tle, bo od tej chwili nie przyjmuje zmian: okno z niezapisaną zmianą zamyka się
    dopiero po odpowiedzi, a `Enter` uruchamia proces ponownie. Okno bez niezapisanej zmiany zamyka się od razu.
  - Zmiana konta MAL albo wylogowanie zamyka otwarty formularz bez zapisu, a panel to mówi, bo wpisy należą do
    poprzedniego konta.
  - Wyjście bez żadnej zmiany niczego nie wysyła. Tytuł spoza listy wchodzi na nią po `Enter` albo gdy właściciel coś
    w formularzu zmienił; `Esc` bez zmian go nie dodaje i mówi to.
  - Status: `←→` po pięciu statusach. Wybranie Obejrzane wpisuje pełną liczbę odcinków.
  - Ocena: `←→` od „brak” przez 1 do 10; cyfry jak poza formularzem (`0` to 10). `Backspace` i `Del` wracają do „brak”,
    które kasuje ocenę.
  - Odcinki: `←→` o jeden; pierwsza cyfra zastępuje liczbę, następne dopisują, `Backspace` kasuje ostatnią. Liczba
    większa niż długość serii zatrzymuje się na długości.
  - Zmniejszenie odcinków przy statusie Obejrzane przełącza go w formularzu na Oglądam, a powrót do pełnej liczby
    przywraca Obejrzane, chyba że właściciel sam wybrał Oglądam.
  - Zapis wysyła tylko to, co właściciel zmienił, żeby sama ocena nie cofnęła odcinków zaznaczonych na telefonie, a same
    odcinki statusu. Razem z odcinkami status idzie tylko wtedy, gdy od nich zależy: przy zejściu z Obejrzane i przy
    pełnej liczbie, bo inaczej pełna liczba ze statusem Oglądam zmieniłaby się w Obejrzane, a ma zostać dokładnie taka.
  - Gdy wpis zmieniono na MAL w trakcie edycji, zapis nie wychodzi, a formularz pokazuje nowe wartości i pyta. Ocena
    wpisana w formularzu zostaje, gdy na MAL zmieniły się tylko odcinki, i odwrotnie. Gdy zmiana z MAL zastąpiła
    wszystko, co właściciel wybrał, formularz mówi to raz i następne wyjście go zamyka.
- **W14. `Space` i `A`** zaznaczają wiersze jak w Anime i Bibliotece (`[x]`). Zmiana więcej niż 20 wpisów naraz pyta o
  drugie naciśnięcie i podaje liczbę. Przytrzymany klawisz liczy się jak jedno naciśnięcie: potwierdza dopiero osobne,
  co najmniej 0,7 s po poprzednim. Tak samo działa `Del` i zapis formularza. Zmiana wielu wpisów wchodzi w całości albo
  wcale. Gdy zaznaczony wpis zniknie z widoku bez udziału właściciela, panel mówi to jednym zdaniem, a najbliższy klawisz
  zmiany niczego nie zmienia. Formularz zaznaczonych, z których część zniknęła z listy, zmienia pozostałe i mówi, ile
  wpisów pominięto. `Esc` najpierw odznacza, potem
  czyści szukanie, potem wraca. `Enter` przy zaznaczeniu otwiera formularz, w którym każdy wiersz zaczyna od „bez zmian”,
  a `Backspace` w ocenie do tego wraca. Wyjście z formularza z więcej niż 20 zmienionymi wpisami zadaje to samo pytanie:
  `Enter` zapisuje, a `Esc` wychodzi bez zapisu i mówi to. Zmiana zakładki nie odpowiada na pytanie za właściciela, tylko
  czeka na odpowiedź.
- **W15. `Ctrl+Z`** cofa ostatnią zmianę zrobioną na Liście albo klawiszem `E` w całości, także zbiorową i usunięcie:
  status, ocena i postęp wracają, również bez sieci. Kolejne cofają wcześniejsze, do zamknięcia panelu, wylogowania albo
  zmiany konta MAL. Cofa ostatnią zmianę także wtedy, gdy dotyczy rodzaju, który nie jest pokazany (W23). Przytrzymane
  cofa jedną zmianę, a cofnięcie więcej niż 20 wpisów pyta jak w W14. Wpis, który był w Obejrzane z niepełną liczbą,
  wraca z pełną, bo MAL innej tam nie zapisuje, a panel to mówi. Na innych zakładkach `Ctrl+Z` cofa to, co dziś.
- **W16. `Del`** usuwa wpis z listy MAL po drugim naciśnięciu. Pytanie mówi, że daty i notatki z MAL przepadną, bo ich
  `Ctrl+Z` nie przywróci.
- **W17. `N`** dodaje tytuł: szukanie w MAL, wyniki w tej samej tabeli ze stanem na liście. `Enter` otwiera formularz ze
  statusem Planowane, a tytuł trafia na listę dopiero po zapisie. Tytuł spoza listy, który AniShift pobrał, ma status
  Oglądam jak w W22. Tytuł, który już jest na liście, otwiera swój wpis.

## Wymagania: połączenie z AniShift

- **W18. `E` „obejrzane”** na odcinku w Bibliotece i w odcinkach subskrypcji ustawia na MAL liczbę obejrzanych na numer
  tego odcinka w obrębie wpisu; przy zaznaczeniu kilku liczy się najwyższy. Nigdy jej nie obniża, także gdy na telefonie
  zaznaczono więcej, a AniShift jeszcze o tym nie wie: wtedy odpada cała zmiana, a panel mówi „MAL ma już N · nic nie
  zmieniono”. Status zmienia jak `+`. Gdy wpisu nie ma na liście, dodaje go jako Oglądam i mówi „Dodano”. Komunikat podaje
  tytuł i liczbę. `E` po usunięciu, którego MAL jeszcze nie dostał, dodaje tytuł z powrotem z wartościami, które panel
  pokazał: status, liczba odcinków, bez oceny. Gdy telefon zmienił wpis w tym czasie, zostaje stan z telefonu, a panel to
  mówi. Odcinek 0 nie liczy się na MAL: panel to mówi i niczego nie dodaje. Odcinek bez numeru w obrębie wpisu (plik
  dodany ręcznie) daje jedno zdanie, że trzeba go zaznaczyć na Liście.
- **W19. `D` „pobierz”** otwiera odcinki wpisu w zakładce Anime z zaznaczonymi trzema następnymi po obejrzanych, których
  właściciel jeszcze nie ma: pomija gotowe, zlecone i te przed emisją, a nieudane pobranie zaznacza. Gdy takich nie ma,
  nic nie jest zaznaczone, a komunikat mówi dlaczego. `A` zaznacza wszystkie, `D` pobiera. `Esc` wraca na Listę do tego
  samego wiersza.
- **W20. `S` „subskrybuj”** otwiera ten sam wybór odcinków, co `S` w Anime; `Esc` i zapis wracają na Listę. Gdy
  subskrypcja już jest, mówi to.
- **W21.** Pary numerów MAL i AniList zna rezydent i co 30 dni sprawdza je ponownie; do odpowiedzi obowiązuje stara. Gdy
  pary nie ma, akcja mówi to jednym zdaniem i nic nie zgaduje.
  Pobranie i usunięcie pliku nigdy nie zmienia listy na MAL.
- **W22.** Tytuł, który AniShift pobierał, a którego nie ma na liście MAL, stoi we „Wszystko” i „Oglądam” z oceną i
  odcinkami `–` i liczy się w obu liczbach. W kolejności domyślnej jest na górze, w innych tam, gdzie wypada. `+` dodaje
  go jako Oglądam z jednym odcinkiem (serię jednoodcinkową jako Obejrzaną), `Enter` otwiera formularz ze statusem Oglądam.
  `Del` ukrywa go na Liście, a `Ctrl+Z` przywraca. Gdy telefon właśnie dodał go do listy, `Del` niczego nie usuwa i mówi, że
  tytuł już na niej jest. Ukrycia należą do konta i znikają z jego zmianą. Wpis usunięty z MAL też nie wraca jako tytuł
  spoza listy. `Space` i `A`
  takich tytułów nie zaznaczają, a `C` i cyfry mówią, że najpierw trzeba je dodać. Tytuł, dla którego nie znaleziono pary
  z MAL, nie ma wiersza; stan pod tabelą podaje, ile ich jest, a `anishift list status` wymienia je z nazwy.

## Wymagania: manga, manhwa i nowelki

- **W23. `G`** przełącza Anime i Mangi w tej samej zakładce; wybrany rodzaj widać w linii sortowania. Kolumny: Tytuł, MAL,
  Ocena, `Rozdziały`, `Tomy`, `Start` (rok), Typ (`Manga`, `Manhwa`, `Manhua`, `Light Novel`). Filtry nazywają się Czytam i
  Przeczytane. `+` i `−` zmieniają rozdziały. Formularz ma Rozdziały i Tomy. `D`, `S` i `E` dla mang nie istnieją.
  - Panel otwiera się zawsze na Anime. Kursor, filtr i sortowanie każdego rodzaju zostają do zamknięcia panelu.
  - `N` szuka w wybranym rodzaju, a wyniki mang mają zamiast Tomów kolumnę `Na liście`. W wynikach `G` nie działa.
  - Mangi nie mają sortowania po sezonie. Pusty filtr podpowiada `N`.

## Wymagania: działanie

- **W24.** Przy 2500 wpisach ruch kursora i zmiana wpisu odpowiadają w czasie poniżej 50 ms, filtr i sortowanie poniżej
  150 ms, mierzone bez terminala.
- **W25.** Odrzucona albo przegrana zmiana (`notices` rezydenta) pokazuje komunikat z tytułem także wtedy, gdy przyszła
  przy zamkniętym panelu. Każdy komunikat jest pokazany raz. Dwa otwarte panele mogą pokazać go jednocześnie; pokazany w
  jednym znika z drugiego, który go jeszcze nie pokazał, przy najbliższym odczycie.
- **W26.** Panel bez połączenia z rezydentem, z uszkodzoną albo pustą listą nie traci kursora ani wpisanego tekstu.
- **W27.** Pomoc `?` opisuje każdy klawisz zakładki słowami Listy (`Del usuń z listy`, nie „usuń pliki”), a stopka mieści
  najważniejsze: `+ − odcinek`, `1–0 ocena`, `C obejrzane`, `Enter edytuj`, `Space zaznacz`, `F`, `T`, `/`. Gdy brak
  miejsca, skraca się jak stopki innych zakładek. Stopka formularza mówi, co zrobi wyjście: `Esc zapisz i wróć`, przy
  nietkniętym tytule spoza listy `Enter dodaj na listę` i `Esc wróć bez dodania`, a przy pytaniu `Enter zapisz` i
  `Esc wyjdź bez zapisu`.
- **W28. Wyniki wyszukiwarki** w zakładce Anime mają po tytule kolumny `Ocena` i `Odcinki` z listy MAL właściciela, więc
  jedno wpisanie tytułu pokazuje jego oceny wszystkich sezonów. Tytuł spoza listy ma kreski. Zmiana na liście zmienia
  otwarte wyniki. Bez odczytanej listy, na przykład bez konta MAL, kolumn nie ma, a w wąskim oknie znikają `Odcinki`,
  potem `Ocena`. Nieudany odczyt listy nie zatrzymuje wyszukiwania. To wyjątek od Z2 na prośbę właściciela.
- **W29. `N` w wynikach wyszukiwarki** w zakładce Anime (`N na listę`) otwiera formularz z W13 dla tytułu pod kursorem,
  żeby tytuł wpisywać tylko raz (właściciel, 2026-12-24).
  - Działa też na ekranie odcinków, dla wpisu, którego odcinki widać, bo tytuł z jednym wpisem otwiera go od razu; także
    gdy odcinki otwarto z Subskrypcji albo z Listy. Wraca ten sam ekran z tym samym kursorem i zaznaczeniami.
  - Tytuł z listy otwiera swój wpis. Tytuł spoza niej ma status Planowane jak w W17 i trafia na listę dopiero po zapisie.
    Tytuł spoza listy, który AniShift pobrał, ma status Oglądam jak w W22.
  - Każde wyjście działa jak w W13, także pytania przy zmianie na MAL i przy końcu rezydenta, a potem wracają te same
    wyniki, z tym samym kursorem i wpisanym tekstem. Zapis od razu widać w kolumnach `Ocena` i `Odcinki`.
  - Komunikat o zapisie stoi pod wynikami, a `Ctrl+Z` cofa tę zmianę także stamtąd. Cofa tam tylko zmiany zrobione
    klawiszem `N` i tylko wtedy, gdy taka zmiana jest ostatnia; późniejszą zmianę z Listy cofa się na Liście.
  - `S` subskrybuje jak dotąd i niczego nie zmienia na liście.
  - Bez konta MAL klawisza nie ma w stopce, a naciśnięty mówi, gdzie się zalogować. Tytuł bez numeru MAL mówi to jednym
    zdaniem. W polu wpisywania `n` jest literą.
  - `N` w zakładce Lista zostaje bez zmian, bo mang i nowelek wyszukiwarka Anime nie zna.

## Klawisze zajęte przez cały panel

`↑↓`, `←→`, `Tab`, `Esc`, `?`, `O`, `K`, `L`, `M`, `U`. Zakładka ich nie zmienia. `C` oznacza „kopiuj” tylko tam, gdzie ten
klawisz już tak działa; na Liście kopiowanie zostaje pod zaznaczeniem myszą i `Ctrl+C`.

## Poza zakresem

- Daty początku i końca oglądania, powtórki, notatki i tagi z MAL.
- Numer wiersza ze strony MAL, bo żadna zakładka panelu go nie ma; liczba wpisów stoi przy filtrze.
- Sezony ([seasons-plan.md](https://github.com/MattyMroz/AniShift/pull/199)), opisy, obsada, pobieranie mang.

## Warunki przyjęcia

- [ ] Każde wymaganie W1–W29 ma test albo opisaną próbę na działającym panelu.
- [ ] Zrzuty 120×32, 80×24 i 200×40 zestawione z Subskrypcjami i Biblioteką w tych samych rozmiarach: ten sam układ,
  nagłówki, odstępy i podpowiedzi.
- [ ] Panel przeszedł w prawdziwej konsoli Windows pełną drogę: filtr, szukanie, `+`, `−`, ocena, `C`, formularz,
  zaznaczenie kilku, `Ctrl+Z`, dodanie, usunięcie, `D`, `S`, `E`, manga.
- [ ] Próba na prawdziwym koncie na tytule spoza listy, usuniętym na końcu, przez klawisze panelu.
- [ ] Niezależny recenzent nie znalazł różnicy między tą specyfikacją a działaniem.
