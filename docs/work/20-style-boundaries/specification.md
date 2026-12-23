# Style w przetłumaczonym napisie (#34)

Stan: w toku. Rozstrzygnięcia z sekcji 6 obowiązują na tę wersję; właściciel ocenia je na obrazach przed scaleniem.

Sekcje 1 i 2 opisują kod sprzed tej zmiany (`main`, `ea732fe6`, 2026-12-23). Skąd są liczby, mówi [evidence.md](evidence.md).

## Cel

Gdy jedna linia napisu ma części o różnych stylach (dwóch mówców, wyróżnione słowo, tytuł i treść szyldu), każda część zachowuje po tłumaczeniu swój styl, bez względu na długość i szyk polskiego zdania.

Najważniejsze: styl jednego mówcy nie przechodzi na drugiego, a tytuł szyldu nie traci słów na rzecz treści.

## Nazwy

- **Wers**: część linii między znakami `\N`.
- **Styk**: miejsce między dwoma wersami, razem ze wszystkimi tagami, które tam stoją.
- **Granica**: miejsce, w którym zmienia się styl słów.
- **Znacznik**: `<s1>…</s1>` albo `<s2>…</s2>` w tekście dla modelu. Obejmuje fragment o innym stylu; model przenosi go na polskie słowa.
- **Proporcja**: dzisiejsza droga zapasowa. Granica trafia w miejsce wyliczone z liczby znaków i dosunięte do krawędzi słowa.

## 1. Jak jest dziś

Opis w #34 jest już częściowo nieaktualny: od 2026-10-17 (`ecc72229`) część granic idzie do modelu jako znaczniki. Proporcja została tam, gdzie znacznika nie ma.

| Krok | Miejsce | Co się dzieje |
| --- | --- | --- |
| Tekst dla modelu | `anishift/application/translation_handler.py:436`, `anishift/services/subtitles/text.py:132-146` | Wersy łączy spacja, więc model nie widzi `\N`. Znacznik dostaje tylko granica **wewnątrz wersu**. |
| Kiedy znacznika nie ma | `text.py:280-317` | Granica na styku; wyróżnienie otwarte na początku linii i zamknięte w środku; więcej niż 4 granice; granica w środku słowa; fragment bez słów. |
| Model | `anishift/services/translation/engines/llm/prompts/system.md:36` | Dostaje polecenie zwrócić znaczniki wokół słów o tym samym znaczeniu. Google i DeepL dostają tekst bez znaczników (`google/service.py`, `deepl/service.py:139`). |
| Zapis | `linebreak.py:88-94` → `text.py:175-185`, `359-406` | Całe znaczniki ustawiają granice. Bez nich działa proporcja (`text.py:425-473`). Odrzucenie znaczników nie zostawia śladu w logu. |
| Szyldy | `fitting.py:518-558` (`_structure`, `_moved`) | Po ustawieniu tagów układ szyldu może przesunąć zmianę rozmiaru na dwukropek albo myślnik. |

**Odtworzenie** (kod sprzed zmiany, zdania zmyślone):

| Przypadek | Do modelu idzie | Wynik |
| --- | --- | --- |
| dwóch mówców | `-Did you find the key? -Not yet.` | `{żółty}– Udało ci się wreszcie znaleźć ten{biały} klucz? – Nie.` |
| tytuł i treść | `Helpers wanted!! Do you like hard work?` | `{duży}Pomocnicy potrzebni {mały}od zaraz!! Lubisz ciężką pracę?` |
| akcent od początku | `Why are you here?` | `{\i1}Co ty{\i0} tutaj robisz i czemu?` |
| akcent w środku | `I <s1>really</s1> hate this.` | `Nie cierpię tego {\i1}naprawdę{\i0}.` (dobrze) |

## 2. Jak częste są przypadki

Materiał: 235 plików ASS (183 z `workspace/.quality/dataset_ass`, 52 angielskie ścieżki wyjęte z MKV w `workspace/ready`). 44 pliki polskie pominięto. Zostało 67 445 unikalnych linii (styl i surowy tekst): 53 535 kwestii i 13 910 szyldów, w tym rysunki. Zmianę stylu liczono na słowach: kursywa, pogrubienie, podkreślenie, przekreślenie, kolor tekstu, kolor obwódki, rozmiar.

„Dobrze dziś” znaczy: każda granica ma znacznik. „Po zmianie” to wynik gotowego kodu.

| Klasa | Linii | Dobrze dziś | Po zmianie |
| --- | ---: | ---: | ---: |
| **Kwestie** | | | |
| jedno wyróżnione miejsce w wersie | 242 | 231 | 242 |
| kilka wyróżnionych miejsc | 2 | 1 | 1 |
| dwóch mówców (wersy od myślnika) | 12 | 2 | 12 |
| zmiana na styku, bez myślników | 21 | 1 | 20 |
| zmiana na styku i w wersie | 18 | 11 | 18 |
| **Szyldy** | | | |
| tytuł i treść, inny rozmiar | 69 | 4 | 67 |
| wersy w innym kolorze albo kursywie | 17 | 1 | 14 |
| zmiana na styku i w wersie | 20 | 1 | 9 |
| jedno wyróżnione miejsce | 46 | 39 | 41 |
| kilka wyróżnionych miejsc | 13 | 12 | 12 |
| dwóch mówców | 1 | 0 | 1 |
| **Razem do ustawienia** | **461** | **303** | **437** |

Linie, w których nie ma czego ustawiać między słowami:

| Klasa | Kwestie | Szyldy |
| --- | ---: | ---: |
| cała linia w jednym stylu | 608 | 219 |
| tagi tylko na początku linii | 758 | 5 085 |
| tagi bez wpływu na słowa (powtórzenia, komentarze, sama interpunkcja) | 522 | 215 |
| zmiana w środku słowa (gradient, litery) | 7 | 48 |
| zmienia się tylko przezroczystość, krój, skala, obwódka albo rozmycie | 2 | 9 |
| karaoke | 0 | 211 |
| rysunek | 0 | 7 352 |
| same tagi, bez słów | 5 | 0 |
| bez tagów | 51 338 | 605 |

Trzy wnioski:

- W kwestiach problem jest rzadki, około 0,1% linii. Boli dlatego, że zawsze widać go gołym okiem.
- W szyldach najczęstsza jest plakietka „kto \N imię” albo „tytuł \N treść”. W 50 z 69 takich linii zmienia się **wyłącznie rozmiar**.
- Klasa „mówcy w różnych kolorach” z #34 w tym materiale nie wystąpiła. Wszystkie 12 kwestii dwóch mówców (z myślnikami) różni samo wyróżnienie, czyli kursywa albo pogrubienie.

**Gotowe polskie pliki.** W 42 parach źródło i wynik jest 17 unikalnych szyldów ze zmianą stylu na styku (bez dwóch gradientów). W 8 z nich granica stoi dziś w złym miejscu: kategoria rozcięta w połowie, plakietka z odwróconą kolejnością, nagłówek bez ostatniego słowa. Oceniłem je czytaniem. Czasy zapisu tych plików to 10.10–22.12, więc część mogła powstać przed znacznikami, ale na styku znaczników nie ma także dzisiejszy kod.

## 3. Wymagania

- **W1. Akcent od początku linii.** Wyróżnienie otwarte na początku linii i zamknięte w jej środku dostaje znacznik. Wyjątek zostaje jak dziś: gdy wyróżniona jest cała linia, a jedno słowo jest z niej wyjęte, znacznik obejmuje to słowo.
- **W2. Zmiana stylu na styku.** Styk jest granicą, gdy po nim zmienia się kursywa, pogrubienie, podkreślenie, przekreślenie, kolor tekstu, kolor obwódki albo rozmiar. Powtórzony tag, który niczego nie zmienia, granicą nie jest.
- **W3. Kiedy znaczników nie ma.** Zostają dzisiejsze warunki: najwyżej 4 granice i 2 znaczniki, żadna granica w słowie, każdy oznaczony fragment ma słowo. Fragment na całą linię nie dostaje znacznika.
- **W4. Granica stoi na znaczniku.** Przy całych znacznikach tagi granicy stoją dokładnie tam, gdzie znacznik. Tagi bez znacznika nie mogą go przesunąć.
- **W5. Początek linii zostaje na miejscu.** Z bloku na początku linii rusza się tylko polecenie wyróżnienia, które otwiera fragment. Pozycja, wyrównanie, rozmiar, kolor i reszta zostają.
- **W6. Ten sam styl przy odczycie.** Granice liczy się przy zapisie na tym samym stylu źródłowym co przy wysyłce, a nie na kopii „(dialog)”.
- **W7. Żadna linia nie traci znaczników przez nowe granice.** Gdy nowa granica nie mieści się w limicie, linia dostaje znaczniki jak dziś. Gdy drugi mówca ma w swojej kwestii akcent, oba fragmenty stoją obok siebie: `-Who did it? <s1>-It was</s1> <s2>you</s2>!`.
- **W8. Zamieniona kolejność części.** Model dostaje w prompcie jedno zdanie: części z osobnych wersów zostają w kolejności źródła. Gdy mimo to zamieni dwie części, granica staje między nimi, przed myślnikiem drugiej: pierwsza część bierze pierwszy styl, druga drugi. Przy trzech i więcej częściach zamiana to zły znacznik.
- **W9. Szyld nie rusza granicy ze znacznika.** Dwukropek ani myślnik w szyldzie nie przesuwa granicy wierszy, którą ustawił znacznik. Gdy znacznik ma tylko wyróżnienie w środku wiersza, tytuł przechodzi na dwukropek jak dotąd.
- **W13. Znacznik nie pogarsza szyldu.** Szyld ze znacznikiem na styku wersów układa się także z granicą wyliczoną z długości. Ten drugi układ wygrywa, gdy znacznik daje więcej wierszy niż źródło i drugi układ albo wyraźnie mniejsze litery. „Wyraźnie” zaczyna się od straty 1% i jest pełne przy 3%. Log liczy takie szyldy (`markers_crowding`).
- **W10. SRT.** `<i>`, `<b>` i `<u>` podlegają tym samym regułom co `\i`, `\b` i `\u`.
- **W11. Ślad.** Podsumowanie układu pliku w logu liczy linie, w których znaczniki odpadły, z podziałem na powody: brak (`markers_missing`), zły zestaw, kolejność albo znacznik w środku słowa (`markers_misplaced`), pusty fragment (`markers_empty`), cały tekst w znaczniku (`markers_whole_line`). Treści napisu w logu nie ma. Google i DeepL nie oddają znaczników, więc u nich liczba braków mówi, ile linii ustawiła proporcja.
- **W12. Bez znaczników jak dziś.** Gdy przekład nie ma całych znaczników, wynik jest bajtowo taki jak dziś.

### Niezmienne

- Żadne polecenie stylu nie ginie i nie powstaje nowe. Blok początku linii wolno podzielić na dwa (W5).
- Tag nie rozcina słowa ani znaku złożonego (litera ze znakiem łączonym, emoji). Wyjątek to efekty, które stały w środku słowa już w źródle.
- Rysunki, karaoke i kwestie z przekładem równym źródłu zostają bajtowo bez zmian.
- Tekst dla lektora nie zawiera znaczników.
- Model dalej nie dostaje `\N`. O podziale wierszy decyduje tylko AniShift.

### Poza zakresem

- Dopasowanie rozmiaru tekstu i ramki szyldu (#129, punkt pierwszy) oraz nowy układ (#22).
- Więcej niż 2 znaczniki w linii, gradienty, animacje liter, sama przezroczystość, krój, skala, obwódka albo rozmycie.
- Miejsce twardych spacji `\h` w przekładzie.
- `\rNazwa`: liczy się jak zwykłe `\r`.
- Zmiana koloru przez `<font>` w SRT na styku wersów.

## 4. Przypadki brzegowe

Przykłady są zmyślone. `[A]` i `[B]` to tagi dwóch różnych stylów, `|` to podział wiersza przez AniShift. Kolumna „Dziś” mówi, czy obecny kod daje ten wynik.

| # | Źródło | Odpowiedź modelu | Oczekiwany wynik | Dlaczego | Dziś |
| --- | --- | --- | --- | --- | --- |
| 1 | `[A]-Did you find the key?\N[B]-Not yet.` | `– Udało ci się znaleźć ten klucz? <s1>– Nie.</s1>` | `[A]– Udało ci się znaleźć ten klucz? \| [B]– Nie.` | styl idzie za mówcą, nie za liczbą znaków | nie |
| 2 | `{\i1}-Hi.{\i0}\N-Hello.` | `<s1>– Cześć.</s1> – Witaj.` | `{\i1}– Cześć.{\i0} \| – Witaj.` | akcent pierwszego mówcy kończy się na nim | nie |
| 3 | `[A]-Go!\N[B]-Now?\N[C]-Yes!` | `– Ruszaj! <s1>– Teraz?</s1> – Tak!` | każdy mówca w swoim stylu | jeden znacznik zamyka obie granice | nie |
| 4 | `[A]-Who did it?\N[B]-It was {\i1}you{\i0}!` | `– Kto to zrobił? <s1>– To byłeś</s1> <s2>ty</s2>!` | `[A]– Kto to zrobił? \| [B]– To byłeś {\i1}ty{\i0}!` | W7: dwa fragmenty obok siebie | nie (akcent tak, mówca nie) |
| 5 | `{\i1}Why{\i0} are you here?` | `Co ty tu robisz, <s1>czemu</s1>?` | `Co ty tu robisz, {\i1}czemu{\i0}?` | zmieniony szyk, akcent idzie za sensem | nie |
| 6 | `{\pos(…)\i1}There{\i0} you are!` | `O, <s1>tu</s1> jesteś!` | `{\pos(…)}O, {\i1}tu{\i0} jesteś!` | pozycja dotyczy całej linii | nie |
| 7 | `I {\i1}really{\i0} hate this.` | `Nie cierpię tego <s1>naprawdę</s1>.` | `Nie cierpię tego {\i1}naprawdę{\i0}.` | działa i ma działać dalej | tak |
| 8 | styl kursywny: `For {\i0}you{\i1} only,` | `Tylko dla <s1>ciebie</s1>,` | `Tylko dla {\i0}ciebie{\i1},` | słowo wyjęte z kursywy | tak |
| 9 | `I'm {\i1}upset{\i0}\N by the news!` | `Te wieści mnie <s1>martwią</s1>!` | `Te wieści mnie {\i1}martwią{\i0}!` | zamknięcie tuż przed `\N` to też granica | nie (model dostaje fragment do końca linii) |
| 10 | `{\i1}I was afraid,{\i0}\N{\i1}so I hid.{\i0}` | bez znaczników | cała linia kursywą, jak dziś | nic się nie zmienia na styku | tak |
| 11 | `{\i1}Water{\i0}?` | `Woda?` | `{\i1}Woda{\i0}?` | cała linia, znacznik zbędny | tak |
| 12 | `{biały}You always\N{biały}help others.` | bez znaczników | jak dziś | powtórzony tag bez skutku | tak |
| 13 | `{\fs34}Helpers wanted!!\N{\fs18}Do you like work?` | `Pomocnicy potrzebni od zaraz!! <s1>Lubisz pracę?</s1>` | cały tytuł duży, treść mała, podział wiersza na granicy | tytuł zostaje tytułem (#129, punkt trzeci) | nie |
| 14 | `{\fs34}Magic Beast\N{\fs20}Zork` | `Magiczna bestia <s1>Zork</s1>` | `Magiczna bestia` duże, `Zork` małe | zmienia się tylko rozmiar | przypadkiem, zależnie od długości słów |
| 15 | `{\fs34}Wizard's Pupil\N{\fs20}Anna` | `<s1>Anna</s1>, uczennica maga` | `{\fs34}Anna, \| {\fs20}uczennica maga` | W8: części zamienione, więc granica stoi między nimi, a nie w środku frazy | nie (`Anna, uczennica \| maga`) |
| 15a | jak 15 | `<s1>Anna</s1>, najzdolniejsza uczennica wielkiego maga` | jak dziś: `Anna, najzdolniejsza uczennica \| wielkiego maga` | W13: trzeci wiersz rozepchnąłby tabliczkę | tak |
| 15b | `[A]-Do you have the key?\N[B]-No.` | `<s1>– Nie.</s1> – Masz klucz?` | `[A]– Nie. \| [B]– Masz klucz?` | myślnik należy do swojego mówcy | nie |
| 15c | `[A]-Go!\N[B]-Now?\N[C]-Yes!` | `<s1>– Teraz?</s1> – Ruszaj! – Tak!` | jak dziś, wpis w logu | pierwszy mówca nie miałby żadnego słowa w swoim stylu | tak, bez logu |
| 15d | `-Ready?\N{\i1}-No.{\i0}` | `– Gotowy? – Ni<s1>e.</s1>` | jak dziś, wpis w logu | znacznik nie może rozciąć słowa | – |
| 16 | `{\fs34}Guild Notice\N{\fs20}Rewards: five coins` | `Ogłoszenie gildii <s1>Nagrody: pięć monet</s1>` | `Ogłoszenie gildii \| Nagrody: pięć monet` | W9: dwukropek nie zabiera słowa treści | nie |
| 17 | szyld z 6 wersami w 6 kolorach | bez znaczników | jak dziś | 5 granic, ponad limit | – |
| 18 | jeden mówca z dwoma akcentami i drugi mówca w innym stylu | znaczniki na obu akcentach | akcenty na swoich słowach, mówca według proporcji | W7: lepiej stracić jedną granicę niż wszystkie | tak |
| 19 | `-Hi.\N{\i1}-Hello.{\i0}` | `– Cześć, witaj.` (kwestie zlane, bez znacznika) | jak dziś, wpis w logu | model złamał umowę, a zgadywanie nie ma podstaw | tak, bez logu |
| 20 | `I {\i1}did{\i0} wait.` | `Czekałem.` (bez znacznika) | `Czekałem.`, a tagi jak dziś | brak polskiego odpowiednika (pytanie 3) | tak |
| 21 | `{\i1}thanks{\i0} to {\i1}you{\i0}` | `<s2>tobie</s2> <s1>dzięki</s1>` | jak dziś, wpis w logu | zła kolejność znaczników | tak, bez logu |
| 22 | `The {\c…}Red{\c…} Sword` | `<s1></s1>Czerwony Miecz` | jak dziś, wpis w logu | pusty znacznik niczego nie mówi | tak, bez logu |
| 23 | `[A]A [B]Hero Appeared!` | `<s1>Pojawił się bohater!</s1>` | jak dziś, wpis w logu | rodzajnik zniknął, znacznik objął wszystko | tak, bez logu |
| 24 | jedno zdanie przez dwa wersy, akcent na słowie w drugim | znacznik na słowie | akcent na słowie, podział wiersza dowolny | AniShift dzieli wiersze od nowa | nie, gdy akcent otwiera drugi wers |
| 25 | polska kwestia rozdzielona na dwa zdania wewnątrz znacznika | `<s1>– Nie. Jeszcze nie.</s1>` | oba zdania w stylu mówcy | znacznik obejmuje całą kwestię | nie |
| 26 | `{\i1}-Stop.\N{\r}-Why?` | `<s1>– Stój.</s1> – Dlaczego?` | `{\i1}– Stój.{\r} \| – Dlaczego?` | `\r` cofa styl, więc to granica | nie |
| 27 | `-Hi.\N{\rInny}-Hello.` | bez znaczników | jak dziś | styl nazwany poza zakresem, nie wystąpił w materiale z października | tak |
| 28 | linia z `\p1` | nie idzie do modelu | bajtowo jak źródło | rysunek to nie tekst | tak |
| 29 | karaoke `\k` | jak dziś | bajtowo jak źródło | reguła repozytorium | tak |
| 30 | `Hi {\i1}my {\b1}dear{\b0} friend{\i0}` | `Hej, <s1>mój</s1> drogi <s2>druhu</s2>` | `Hej, {\i1}mój{\b1} drogi {\b0}druhu{\i0}` | zagnieżdżenie: 4 granice, 2 znaczniki | tak |
| 31 | kolor liter `T{…}h{…}e` | bez znaczników | jak dziś, kolory rozłożone na litery | efekt, nie akcent | tak |
| 32 | `{\i1}Cafe` + znak łączony + `{\i0} opens` | znacznik na słowie | znak łączony zostaje przy literze | znak złożony jest niepodzielny | rozcięcia nie ma, miejsce akcentu nie |
| 33 | `Kate{*notka} waits` | bez znaczników | jak dziś | komentarz jest niewidoczny | tak |
| 34 | `No.\h1\N{\i1}Red\hCafe{\i0}` | `Nr 1 <s1>Czerwona Kawiarnia</s1>` | kursywa na nazwie, `\h` jak dziś | miejsce `\h` poza zakresem | tak |
| 35 | SRT: `<i>Why</i> are you here?` | `Co ty tu robisz, <s1>czemu</s1>?` | `Co ty tu robisz, <i>czemu</i>?` | W10; dziś model dostaje znacznik na słowach **bez** kursywy | nie |
| 36 | dowolne z powyższych | Google albo DeepL | jak dziś | bez znaczników (pytanie 4) | tak |

## 5. Drogi rozwiązania

| Droga | Jakość | Koszt | Ryzyko |
| --- | --- | --- | --- |
| **A. Brakujące granice jako znaczniki** (rozszerzenie dzisiejszego mechanizmu) | Model widzi całe zdanie i sam wskazuje słowa. W październiku zwrócił znaczniki w 56 z 56 linii; nowych fragmentów na modelu nie sprawdzono. | Małe zmiany w `text.py`, `linebreak.py`, `fitting.py` i jedno zdanie promptu. W całym materiale około 1 100 znaków więcej na 191 plików. | Model zamieni części albo zgubi znacznik: W8, W11, W12. |
| B. Każda część tłumaczona osobno | Zła, gdy styl zmienia się w środku zdania: model dostaje urwane kawałki, a szyk się nie zmieni. Dobra tylko przy dwóch mówcach. | Więcej rekordów i drugie zasady numerowania linii. | Dwie drogi zależne od rodzaju linii i zgadywanie, która obowiązuje. |
| C. Dopasowanie po fakcie po słowach i interpunkcji | Działa, gdy liczba zdań albo myślników się zgadza. Plakietki „kto \N imię” nie mają interpunkcji, a to najczęstszy przypadek. Akcentu nie znajdzie. | Nowa heurystyka z własnym strojeniem. | Pewny siebie zły wynik. |
| D. `\N` wysyłane do modelu | Model trzyma się angielskiego podziału wierszy. | Mała zmiana kodu. | Odwraca decyzję, że wiersze dzieli AniShift. |
| E. Więcej znaczników (3 i więcej) | Pomaga garstce szyldów: po zmianie A bez pełnych znaczników zostają 24 z 461 linii, część przez limit, część z innych powodów. | Mały. | Gęste znaczniki w prompcie, brak danych, jak radzi sobie model. |

**Rekomendacja: A.** To ten sam mechanizm, który działa dla akcentu w środku wersu, i jedyny, który zna sens zdania. Nie wprowadza żadnego progu: styl się zmienia albo nie.

**Zachowanie awaryjne**, od najlepszego do najgorszego:

1. Całe znaczniki: granice na znacznikach.
2. Model zamienił dwie części z osobnych wersów: granica między częściami (W8).
3. Znaczniki uszkodzone albo brak: dzisiejsza proporcja, dosunięta do krawędzi słowa, i wpis w logu.

Tekst jest wyświetlany w każdym z tych wypadków.

**Pamięć tłumaczeń.** AniShift jej nie ma, więc nie ma czego przenosić. Znaczniki wchodzą do klucza, po którym w jednym przebiegu łączą się powtórzone szyldy: ten sam tekst w dwóch układach stylów to dwa zapytania, jak dziś.

**Koszt tokenów.** W materiale znaczniki dostaną 452 linie zamiast 332, czyli średnio poniżej jednej nowej na plik. Tekst linii z tagami rośnie o 0,7%, a cały plik mniej. Liczby tokenów nie mierzyłem.

**Inne narzędzia:**

- Subtitle Edit przed tłumaczeniem zdejmuje tagi z początku i końca linii i nie wysyła rysunków, a tagi zależne od miejsca zostawia w tekście ([PR 15262](https://github.com/SubtitleEdit/subtitleedit/pull/15262), scalony 2026-09-24). Znaczniki AniShift robią to samo w prostszym zapisie.
- API DeepL samo przenosi znaczniki wokół słów (`tag_handling=xml`, [dokumentacja](https://developers.deepl.com/docs/xml-and-html-handling/xml)). AniShift dziś je przed wysłaniem usuwa.

## 6. Rozstrzygnięcia na tę wersję

1. **Plakietki i tytuły zachowują kolejność części ze źródła**, bo rola i imię mają zachować swoje rozmiary. Mówi o tym jedno zdanie promptu.
2. **Ta sama reguła obejmuje szyldy, także zmianę samego rozmiaru**, bo szyldów z tym błędem jest więcej niż kwestii, a bez rozmiaru większość tytułów zostałaby bez poprawy.
3. **Wyróżnione słowo bez polskiego odpowiednika: jak dotąd**, czyli styl trafia na zgadnięte słowo. Sprawa wraca, gdy log pokaże, ile takich linii jest naprawdę.
4. **Google i DeepL bez zmian.** DeepL sam umie przenosić znaczniki, więc przekazanie mu ich to osobne zadanie, gdy właściciel zacznie go używać do napisów.

## 7. Jak sprawdzić poprawkę

- **Testy przypadków:** wiersze tabeli z sekcji 4 są testami w `tests/services/subtitles/test_subtitles_text.py`. Wiersze 1–4 i 13–16 przechodzą też przez cały zapis pliku (`layout_translated`), bo tam widać podział wierszy i działanie `fitting.py`.
- **Istniejące testy:** pięć testów zapisywało brak znaczników dla przypadków z W1 i W2: wyróżnienie od początku linii (dwa), od początku drugiego wersu, zamknięte i otwarte ponownie na końcu wersu, oraz włączone na styku w stylu kursywnym. Zmieniły oczekiwanie i nazwę. Inne testy zostają bez zmian.
- **Cały materiał, bez modelu:** bez znaczników 0 różnic wobec stanu sprzed zmiany, 0 zgubionych poleceń, 0 linii, które straciły znaczniki, i nie mniej niż 435 z 461 linii z pełnymi znacznikami. Wyniki są w [evidence.md](evidence.md).
- **Lista zmian:** każda linia, dla której zmienia się tekst wysyłany do modelu, wypisana i przejrzana przez recenzenta. Lista zostaje poza repozytorium, bo to cudze napisy.
- **Prawdziwy model:** jeden odcinek z plakietkami i jeden z dwoma mówcami, na słowo właściciela, bo to płatne. Tylko ta próba pokaże, czy model oznacza całą kwestię mówcy i trzyma kolejność części.
- **Obrazy dla właściciela:** galeria „źródło, przed, po” w `workspace/.quality/cases/34-style-boundaries/review/`.

## 8. Co sprawdzono, a czego nie

Sprawdzone: testy, cały materiał bez modelu ([evidence.md](evidence.md)) i obrazy.

Niesprawdzone:

- Zachowanie modelu na nowych znacznikach i nowym zdaniu promptu: wymaga płatnych zapytań.
- Częstość przypadków w źródłach SRT.
- Plakat z #129 na jego prawdziwym źródle: MKV nie ma na dysku. Obraz w galerii powstał z angielskiego tekstu przepisanego ze zrzutu ekranu.

Zostaje słabe:

- Gdy znacznik przegrywa według W13, tytuł bywa rozcięty w połowie jak dotąd, także wtedy, gdy trzeci wiersz dałby większe litery.
- Dwa szyldy obok siebie w jednym czasie: szerszy wiersz pierwszego może wymusić trzeci wiersz drugiego, choć osobno oba są dobre. W próbie na wymyślonych szyldach 1 na 500. Porównanie całego zestawu zamiast jednego szyldu to większa zmiana, więc zostaje do prawdziwego przypadku.
- Zmiana samego koloru nie wymusza podziału wiersza w szyldzie, więc krótki przekład dwóch wierszy może stanąć w jednym, jak przed zmianą.
