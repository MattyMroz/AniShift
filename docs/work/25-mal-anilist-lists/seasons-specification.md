# Widok sezonu w zakładce Anime

Stan: w toku. Układ A i kolejność przyjął właściciel 2026-12-22, wykonanie zlecił 2026-12-24. Dane i pamięć rezydenta
opisuje [seasons-plan.md](seasons-plan.md); ten plik opisuje to, co widać i co robią klawisze.

## Cel

Właściciel wybiera anime na nowy sezon w AniShift, a nie na stronie z kalendarzem: przesuwa sezony, patrzy na okładkę,
otwiera zwiastun, subskrybuje albo dodaje na listę.

Najważniejsze: okładka i zwiastun pod ręką, bo po nich wybiera. Opisów nie czyta.

## Zasady

- **Z1.** Widok wygląda i działa jak wyniki wyszukiwarki i Lista: ta sama tabela, okładka, stopka, komunikaty, mysz i `?`.
  Nowych ozdób, ramek i kolorów nie ma.
- **Z2.** Dotychczasowe ekrany i klawisze Anime nie zmieniają działania. Wyjątkiem jest `↓` w pustym polu szukania.
- **Z3.** Istniejące rzeczy są używane, nie powielane: formularz i kolejka zmian Listy, subskrypcja, okładki, tabela.

## Wymagania

- **S1. Wejście.** Pod pustym polem szukania w zakładce Anime stoi linia `↓ Sezony: Zima 2027` z sezonem, który się otworzy.
  `↓` albo kliknięcie tej linii lub `↓ sezon` w stopce otwiera sezon. Gdy w polu
  jest tekst, `↓` działa jak dotąd. `Esc` wraca do pola, `/` też, żeby od razu szukać.
- **S2. Który sezon.** Pierwszy raz otwiera się sezon trwający, a w ostatnich 3 tygodniach przed następnym ten następny,
  bo wtedy właściciel wybiera nowości. Potem wraca ostatnio oglądany w tym uruchomieniu panelu.
- **S3. Nagłówek** pokazuje poprzedni, wybrany i następny sezon, wybrany na niebiesko jak filtr Listy:
  `Jesień 2026 · Zima 2027 · Wiosna 2027`. `←→` albo kliknięcie zmienia sezon, bez granicy wstecz i do sezonu, który AniList
  już ma; pusty sezon mówi `Brak zapowiedzi`.
- **S4. Tabela:** `Start` (`04.01`, rok dopiero gdy inny niż sezonu; sam miesiąc albo `–`, gdy dnia nie ma), `Tytuł`,
  `Ocena` i `Odcinki` z listy MAL jak w W28, `Studio`, `Typ`. W wąskim oknie znikają kolejno Studio, Odcinki, Ocena, Typ;
  Start i Tytuł zostają zawsze. Kolumny mają jedną szerokość dla całego sezonu.
- **S5. Opis pod tabelą** wybranego tytułu: drugi tytuł, gatunki z ikonkami jak na Liście, a przy trwającym następny
  odcinek z datą. Znacznik `subskrybujesz`, gdy subskrypcja już jest.
- **S6. Okładka** jak na Liście, w tym samym miejscu i rozmiarze, także mniejsza w niskim oknie. Okładki sezonu pobierają się z góry w tle od
  kursora, najpierw widoczne.
- **S7. `T` zwiastun** otwiera w przeglądarce adres YouTube zbudowany ze sprawdzonego identyfikatora. Bez zwiastuna mówi
  `Brak zwiastuna`. Przeglądarka nigdy nie otwiera się bez klawisza albo kliknięcia.
- **S8. `S` subskrybuj** działa jak w wynikach wyszukiwarki i niczego nie dodaje na MAL.
- **S9. `N` na listę** działa jak w W29: ten sam formularz, status Planowane, powrót do tego samego miejsca.
- **S10. `Enter`** otwiera odcinki jak w wynikach, a `Esc` wraca do sezonu z tym samym kursorem.
- **S11. `F` formaty:** na początku TV i krótkie TV, potem wszystkie, potem same filmy. **Sortowanie `G`** albo kliknięcie
  otwiera to samo okno co na Liście, z kropką przy wybranej kolejności; kliknięcie i `Space` zostawiają je otwarte: popularność (na początku), data startu, tytuł. Oba stoją w linii nad tabelą jak na Liście. `T` jest tu zwiastunem.
- **S12. Stany:** `Wczytuję sezon…`, awaria AniList mówi `AniList nie odpowiada · R spróbuj ponownie`, `R` odświeża.
  Przełączanie sezonów podczas wczytywania nie czeka i nie pokazuje danych innego sezonu.
- **S13. Małe okna** 80×24, 60×16 i 80×8: kursor, tytuł i stopka zawsze widoczne, okładka znika jak na Liście.
- **S14. Prywatność i ruch:** panel pyta AniList tylko przez rezydenta, najwyżej raz na sezon na godzinę, chyba że `R`.

## Poza zakresem

- Zaznaczanie kilku tytułów, opisy, obsada, konto AniList, zapis sezonu na dysku, kafelki z wieloma okładkami.

## Przyjęcie

- [ ] Każde wymaganie S1–S14 ma test albo opisaną próbę.
- [ ] Nagranie na prawdziwym rezydencie: wejście, zmiana sezonu, okładki, filtr, `N` bez zapisu, powrót.
- [ ] Niezależna recenzja bez poważnych uwag.
- [ ] Właściciel wybrał z tego widoku coś na zimę 2027.
