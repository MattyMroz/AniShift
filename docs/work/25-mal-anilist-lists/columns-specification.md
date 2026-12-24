# Wybór kolumn na Liście i w Sezonach

Stan: w toku. Pomysł właściciela z 2026-12-24 („wybór tego, co ma być wyświetlane w tych listach, na przykład studio”), szkic
przyjął tego samego dnia. Szkic miał klawisz `K`, ale ten chowa okładki w całym panelu, więc wybór kolumn ma `W`.

## Cel

Właściciel widzi w tabeli to, co go interesuje, w swojej kolejności, i ustawia to raz.

Najważniejsze: wybór jest prosty jak lista z krzyżykami, a tabela po zmianie nadal wygląda jak dziś.

## Ustalenia

- **K1. Klawisz `W`** (widok) otwiera okno `KOLUMNY: LISTA`, `KOLUMNY: MANGI` albo `KOLUMNY: SEZON`, zależnie od tabeli. Stoi w
  stopce `?`, a w zwykłej stopce tylko wtedy, gdy się zmieści. W polu szukania i w formularzu `w` to zwykła litera. `K` dalej
  pokazuje i chowa okładki.
- **K2. Okno** wygląda jak okno sortowania: ścieżka `Lista › Kolumny` na środku, wiersze `[x] Nazwa`, stopka z klawiszami. `↑↓` wybiera, `Space`
  albo kliknięcie pokazuje i ukrywa, `←→` przesuwa kolumnę wcześniej albo później, `R` przywraca układ początkowy,
  `Esc` i `Enter` zapisują i wracają do tabeli na ten sam tytuł.
- **K3. Tytuł jest zawsze** pierwszy i nie ma go na liście wyboru. W sezonie przed nim może stać tylko `Start`.
- **K4. Kolumny Listy:** MAL, Ocena, Odcinki, Sezon, Typ, Studio, Gatunki, Emisja, Zmieniono. Mangi mają Rozdziały i Tomy
  zamiast Odcinków, Start zamiast Sezonu i nie mają Studia. **Sezon:** Start, Ocena, Odcinki, Studio, Typ, Gatunki.
- **K5. Układ początkowy** to dzisiejsze kolumny w dzisiejszej kolejności. Kto nic nie zmieni, nie zobaczy różnicy.
- **K6. Osobny wybór** dla listy anime, listy mang i sezonu. Wyniki szukania w MAL używają wyboru swojej listy. Wybór
  przeżywa zamknięcie programu i drugie otwarte okno go nie kasuje.
- **K7. Za wąskie okno:** kolumny znikają od końca, a Ocena i Odcinki na samym końcu; potem działa W4. Układ początkowy
  zachowuje swoją dotychczasową kolejność znikania, żeby nikt nie zobaczył różnicy (K5): Lista Typ, Sezon, MAL, Ocena;
  Mangi Typ, Start, MAL, Tomy, Ocena; Sezon Studio, Odcinki, Ocena, Typ. Wraca ona też po `R`. Odcinki i Rozdziały na
  listach oraz Start w sezonie nie znikają nigdy, chyba że właściciel sam je wyłączył. Wartości ukryte z braku miejsca
  stoją w opisie pod tabelą. Kolumna wyłączona przez właściciela nie wraca w opisie, chyba że stoi tam dziś.
- **K8. Szerokość:** Studio najwyżej 18 znaków, Gatunki najwyżej 30, bez ikonek, bo ikonki stoją w opisie. Kolumny mają jedną
  szerokość dla całej tabeli i nie skaczą przy przewijaniu.
- **K9. Studio na Liście** pochodzi z MAL w tym samym zapytaniu co reszta listy. Tytuł bez studia ma `–`. Do pierwszego
  odczytu listy po zmianie kolumna mówi `–`, a nie pokazuje błędu.
- **K10. Nieznana albo uszkodzona** zapisana kolumna jest pomijana, a reszta wyboru zostaje.

## Poza zakresem

- Wybór kolumn w wynikach wyszukiwarki Anime, w Subskrypcjach, Przetwarzaniu i Bibliotece, własne szerokości, sortowanie po
  dowolnej kolumnie, opisy i obsada.

## Przyjęcie

- [ ] Każde ustalenie ma test; zrzuty przed i po na liście i w sezonie są identyczne przy układzie początkowym.
- [ ] Nagranie na prawdziwym rezydencie: włączenie Studia, przesunięcie, ukrycie, ponowne otwarcie programu.
- [ ] Niezależna recenzja bez poważnych uwag.
