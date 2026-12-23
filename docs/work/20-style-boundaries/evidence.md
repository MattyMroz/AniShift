# Dowody: granice stylów po tłumaczeniu (#34)

Stan na 2026-12-23, kod przed zmianą: `main`, `ea732fe6`. Tekstów napisów tu nie ma, bo repozytorium jest publiczne.

## Materiał

- 183 pliki ASS z `workspace/.quality/dataset_ass`.
- 52 angielskie ścieżki ASS wyjęte `mkvextract` z MKV w `workspace/ready`: wszystkie pliki bez polskiej ścieżki i po jednym z pozostałych serii.
- 44 pliki polskie są poza liczeniem klas. Zostaje 191 plików i 67 445 unikalnych par „styl i surowy tekst”.

## Liczenie klas

Dla każdego słowa policzony jest wygląd: kursywa, pogrubienie, podkreślenie, przekreślenie, kolor tekstu, kolor obwódki i rozmiar. Linia należy do pomiaru, gdy wygląd zmienia się między słowami. Linia ma „pełne znaczniki”, gdy między każdymi dwoma słowami o różnym wyglądzie leży oznaczona granica.

| Pomiar | Przed | Po |
| --- | ---: | ---: |
| linie z pełnymi znacznikami, z 461 | 303 | 437 |
| linie z choć jednym znacznikiem | 332 | 452 |
| linie, które straciły znaczniki | – | 0 |
| linie, w których zmienił się tekst do modelu | – | 140 (50 kwestii, 90 szyldów) |

## Brak skutków ubocznych

- 17 097 unikalnych linii z tagami (razem z polskimi), przekład zastępczy z dłuższymi słowami i zachowanymi znacznikami: 0 zgubionych poleceń, 0 zmian tekstu. Ten sam przekład bez znaczników: 0 różnic wobec kodu sprzed zmiany.
- 42 odcinki ułożone przez `layout_translated` z prawdziwymi polskimi tekstami bez znaczników, w ASS i SRT, 29 176 zdarzeń: wynik bajtowo taki sam jak przed zmianą.
- Linie, w których znaczniki się nie zmieniły, mają ten sam wynik co przed zmianą.

## Gotowe pliki

W 42 parach „źródło i polski plik” jest 17 unikalnych szyldów ze zmianą stylu między wierszami (bez dwóch gradientów). W 8 granica stała w złym miejscu. Ocena przez czytanie.

## Inne narzędzia

- Subtitle Edit: [PR 15262](https://github.com/SubtitleEdit/subtitleedit/pull/15262), scalony 2026-09-24.
- DeepL: [Translating XML](https://developers.deepl.com/docs/xml-and-html-handling/xml), odczyt 2026-12-23.
