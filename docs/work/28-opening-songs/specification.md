# Polskie napisy do openingów i endingów

Stan: odłożone przez właściciela 2026-12-24 po obejrzeniu efektów, do wspólnego dopracowania. Napisy są za duże i brzydkie,
efektów jest za dużo i nie są dopasowane do obrazu, kolory trzeba dopracować. Same efekty właścicielowi się podobają, a
automat, który robi to sam, nadal jest celem. Bez jego udziału nie przenosisz efektów do programu. Kierunek zlecił właściciel 2026-12-24: przetłumaczone, ładne i kolorowe napisy piosenek, których lektor nie
czyta. Badanie i niezależna ocena (8 na 10) z tego samego dnia; kroki 2 i 3 czekają na przyjęcie kroku 1.

## Cel

Właściciel włącza odcinek i rozumie, o czym jest piosenka: polskie linie pojawiają się razem ze śpiewem, w kolorach
openingu, a lektor milczy.

Najważniejsze: linie są zgodne ze śpiewem i nigdy nie trafiają do lektora.

## Nazwy

- **Piosenka**: opening, ending albo piosenka w scenie, która ma nagranie i tekst z czasami w bazie.
- **Wzorzec**: nagranie wersji telewizyjnej z tej samej bazy, do którego są policzone czasy linii.
- **Miejsce**: przesunięcie, o które linie wzorca wchodzą w odcinek.
- **Plik sezonu**: linie, czasy, przekład, nastrój i kolory piosenek jednej serii, zapisane na komputerze właściciela.
- **Drugi głos**: krótsza z dwóch linii śpiewanych naraz, gdy ponad połowa jej czasu przypada na dłuższą. Długa nuta
  trzymana ponad kilkoma kolejnymi liniami też jest drugim głosem, bo inaczej zjadłaby całą zwrotkę.

## Ustalenia

- **P1. Jedna baza: Karaoke Mugen**, bo ma tekst z czasami i nagranie, do którego te czasy pasują. AnimeThemes i LRCLIB
  odpadły: pierwsze daje inny początek nagrania, drugie czasy pełnej wersji utworu.
- **P2. Miejsce wynika z dźwięku**: odcisk `chromaprint` z naszego ffmpeg dla odcinka i wzorca. Rozdziały pliku mylą się w
  prawie połowie przypadków. Słaba zgodność znaczy brak piosenki, nie domysł.
- **P3. Tłumaczenie raz na piosenkę**, tym samym dostawcą i modelem co odcinki, w dwóch zapytaniach: pierwsze ustala
  dosłowny sens i nastrój i pisze piosenkę, drugie poprawia w niej tylko błędy. Zła liczba albo złe numery linii w
  pierwszym albo ucięta odpowiedź: jedna poprawka, potem stop z wpisem w logu. W drugim, także gdy zapytanie się nie uda:
  zostaje pierwsza wersja, z wpisem w logu.
- **P4. Dopisanie po gotowym odcinku**, bo tekst pojawia się zwykle po kilku dniach, lektor jest już wtedy nagrany, a awaria
  bazy nie zatrzyma odcinka.
- **P5. Dwa pliki**: `.pl.ass` i `.displayed.pl.ass`, bo właściciel z lektorem włącza same napisy ekranowe
  (`.displayed.pl.ass`), a bez lektora pełne (`.pl.ass`). Zestaw, którego głównym wynikiem są same napisy, jest pomijany, bo jego
  zmiana psuje otwieranie z Biblioteki.
- **P6. Własny styl `AniShift Song`**. Jego nazwa pasuje do reguły piosenek klasyfikatora, a podział napisów odrzuca linie
  tego stylu przed wszystkim innym.
- **P7. Zawsze u góry**, bo dół należy do dialogu, a na dole bywa japoński tekst. Linia, która dłużej niż
  150 ms nachodzi na inny napis u góry albo trwa razem z własną linią piosenki zapisaną w pliku, jest pomijana.
- **P8. Wygląd: animowane karaoke jak u fansuberów.** Polskie słowa wchodzą, rozbłyskują i znikają w tempie śpiewanych
  sylab, z blaskiem i cząsteczkami w barwach openingu. Właściciel wybiera efekt z nagrań.
- **P9. Nic nowego do instalacji**: ffmpeg, biblioteka standardowa i to, co aplikacja już ma.
- **P10. Przekład poetycki, kreatywny, z emocją i z pazurem**, bo tak chce właściciel (2026-12-24), ale wierny temu, o
  czym jest piosenka.
- **P11. Jedna linia naraz.** Drugi głos nie wychodzi na ekran, a linia śpiewana dłużej zostaje w całości. Przy mniejszym
  nałożeniu następna linia kończy poprzednią.

## Wymagania

- **W1.** Linia piosenki nigdy nie trafia do tekstu lektora ani do szyldów czytanych przez lektora, także gdy plik napisów
  jest dzielony ponownie; dialog i szyldy wychodzą wtedy takie same jak bez piosenki.
- **W2.** Wszystkie inne linie napisów zostają bez zmian. Drugi przebieg nic nie zmienia, a usunięcie linii stylu przywraca
  poprzedni plik.
- **W3.** Zmiana napisów nie uruchamia tłumaczenia ani nagrania i nie zmienia stanu odcinka.
- **W4.** Odcinek bez piosenki, z inną piosenką, z uciętą piosenką albo ze słabą zgodnością nie dostaje błędnych linii.
  Ucięta dostaje tylko linie z dopasowanych fragmentów.
- **W5.** Opening zmieniony w połowie sezonu i piosenka w innym miejscu rozpoznają się same.
- **W6.** Legenda karaoke, chórki powtórzone pod inną linią i puste linie nie wychodzą na ekran. Refren śpiewany
  samodzielnie zostaje.
- **W7.** Poprawka właściciela w pliku sezonu przechodzi do odcinków przy następnym przebiegu i nie jest nadpisywana, także
  gdy powstała w czasie przygotowania nowej piosenki.
- **W8.** Baza nie odpowiada, plik jest otwarty w odtwarzaczu albo brakuje tekstu: odcinek zostaje gotowy, a powód jest w
  logu. Baza dostaje zapytania rzadko i po kolei.
- **W9.** Teksty, przekłady, nagrania i odpowiedzi bazy nie trafiają do repozytorium. Testy używają zmyślonego tekstu i
  sztucznego dźwięku.

## Kroki

1. **Jeden sezon na kopiach.** Gotowy serwis i jednorazowe uruchomienie na kopiach napisów jednej serii. Właściciel ogląda
   dwa odcinki. Tu praca może się skończyć.
2. **Obecna biblioteka**, z cofnięciem jednym przebiegiem.
3. **Automat w rezydencie**: po gotowym odcinku i raz w tygodniu, najwyżej 4 próby na piosenkę, potem jedno powiadomienie.

## Poza zakresem

- Druga gra tej samej piosenki w jednym odcinku: linie wchodzą raz, a log to odnotowuje.
- Piosenki bez wpisu w bazie, rozpoznawanie śpiewu, wybór stylu w ustawieniach, wypalanie w obraz.

## Otwarte

- Efekt z nagrań: właściciel. Piosenki odłożone 2026-12-25. Jego ocena: opening ma na dole własne, statyczne napisy po
  japońsku, a nasze u góry strzelały fajerwerkami, więc obie warstwy się gryzły. Do sprawdzenia przy powrocie: czy polski
  tekst może przejąć kolor, krój i spokój napisów samego openingu, a efekty dostać tylko tam, gdzie opening też je ma.
