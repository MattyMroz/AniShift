# Co lektor czyta, a co jest tylko na ekranie

Stan: propozycja, czeka na przyjęcie przez właściciela. Kod aplikacji jest bez zmian. Reguły działają w skrypcie próbnym `scripts/subtitle_quality/split_proposal.py`, a wszystkie liczby niżej pochodzą z niego. Zgłoszenie: [#16](https://github.com/MattyMroz/AniShift/issues/16).

## Cel

Lektor czyta każdą kwestię, a napisu z ekranu nigdy nie czyta tak, jakby ktoś go mówił.

Najważniejsze: żadna kwestia nie ginie. Przeczytany napis jest tylko hałasem, a pominięta kwestia to dziura w odcinku.

## Powód

Dziś lektor czyta jak dialog setki komiksowych podpisów, szyldów i stopek, bo twórcy napisów wpisują je w ten sam styl co dialog. Kilka prawdziwych kwestii pomija, bo stoją w rzadkim stylu, na przykład u góry ekranu.

## Nazwy

- **Kwestia**: to, co postać mówi albo myśli na głos.
- **Napis z ekranu**: szyld, tytuł, wiadomość, podpis. Widz go widzi, nikt go nie mówi.
- **Podpis wersalikami**: komiksowy dopisek na ekranie, który tłumacz zapisał samymi wielkimi literami.
- **Czytanie w pauzie**: obecna zasada `sign_narration`. Lektor może przeczytać napis z ekranu tylko wtedy, gdy nikt nie mówi.
- **Styl**: nazwany wygląd linii w pliku ASS, na przykład dialog, góra ekranu, szyld.
- **Pole aktora**: miejsce w pliku ASS, w którym tłumacz wpisuje, kto mówi, albo że to szyld.

## Stan wyjściowy

Zbiór z etykietami: 183 pliki, 35 serii. Etykiety stylów istniały wcześniej. Ta praca dodała etykiety 1321 linii, bo jeden styl często miesza dialog z napisami i etykieta stylu tego nie widzi (`scripts/subtitle_quality/split_labels.json`, same numery).

Serie są podzielone na dwie części. Na części roboczej powstały reguły. Część kontrolna była zamknięta, dopóki reguły nie były gotowe. Po jej otwarciu doszły dwa drobne uzupełnienia, które nie mają więc niezależnego sprawdzenia: opis koloru albo efektu w polu aktora bez znaku rozdzielającego (jedna zmieniona linia w gotowych odcinkach) i piosenka nazwana w polu aktora (30 linii w zbiorze).

| Część | Reguły | Zgubione kwestie | Przeczytane napisy z ekranu | Style dobrze rozpoznane |
|---|---|---|---|---|
| robocza, 21 serii | dziś | 7 z 27 617 | 402 z 2809 | 501 z 511 |
| robocza | propozycja | 0 | 23 | 507 z 511 |
| kontrolna, 14 serii | dziś | 0 z 25 025 | 111 z 2397 | 461 z 462 |
| kontrolna | propozycja | 0 | 1 | 461 z 462 |

Osobno, bo to inny kłopot: 436 linii piosenek w stylu dialogu, wszystkie w części kontrolnej. Dziś lektor czyta wszystkie, propozycja ucisza 30, a 406 zostaje (sekcja „Co świadomie zostaje błędne”).

Gotowe odcinki w `workspace/ready`: 100 odcinków z napisami ASS. Zmienia się 394 z 33 739 linii, w 21 odcinkach. 390 napisów przestaje być czytanych jak dialog, 4 zgubione kwestie wracają. Każda z tych linii została obejrzana i żadna nie jest pomyłką.

Skąd wiadomo, że uciszone linie to naprawdę napisy z ekranu, a nie kwestie:

- 156 uciszonych linii z 10 gotowych odcinków ma w tym samym pliku wideo angielską ścieżkę, w której tłumacz nazwał szyldy szyldami. Zgadzają się 154. Jedna z pozostałych to napis powtarzający okrzyk, który lektor i tak czyta z linii dialogu, a druga to szyld, którego ścieżka angielska nie tłumaczy.
- 5 innych odcinków z 3 serii ma osobną angielską ścieżkę z samymi napisami z ekranu. Z 78 linii wersalikami w pełnej ścieżce 65 stoi także w niej, a 13 to zastrzeżenia, szyldy i odgłosy. Żadna nie jest kwestią.
- 9 najbardziej podejrzanych linii (wersaliki, które brzmią jak okrzyk) sprawdzono na klatkach filmu. Wszystkie 9 widać na ekranie po japońsku.

## Trzy główne przyczyny pomyłek

1. **Wersaliki w stylu dialogu.** Tłumacz, który ma tylko jeden styl, zapisuje podpisy wielkimi literami. Dzisiejsza reguła chroni krótkie linie i linie z wykrzyknikiem, żeby nie zgubić krzyku, więc przepuszcza większość podpisów. To 361 linii w zbiorze i 340 z 394 zmian w gotowych odcinkach.
2. **Szyld bez rozpoznanego oznaczenia.** Pole aktora mówi „szyld po lewej”, a program zna tylko samo słowo „szyld”. Inne szyldy zdradza tylko wygląd: obca czcionka, rozmiar i miejsce.
3. **Rzadki styl dialogu.** Styl używany w odcinku przez kilka linii program uznaje za szyld, więc gubi te kwestie.

## Proponowane reguły

Każda reguła zbiera poszlaki o różnej wadze. Żadna pojedyncza cecha wyglądu nie zabiera linii głosu, a zwykłe zdanie z kropką, pytajnikiem albo wykrzyknikiem jest chronione mocniej niż sam podpis.

1. **Opis w polu aktora.** Linia, której pole aktora zaczyna się od słowa oznaczającego napis z ekranu, jest tylko na ekranie, także gdy po tym słowie stoi miejsce albo kolor.
2. **Wygląd linii.** Linia w stylu dialogu, która na samym początku zmienia wygląd na kilka sposobów naraz (inna czcionka, inny rozmiar, własne miejsce, własny kolor, własna obwódka lub rozmycie), jest napisem z ekranu. Czcionka i rozmiar ważą dużo, miejsce średnio, kolor i obwódka mało.
3. **Zwyczaj pliku.** Gdy plik używa wersalików do podpisów (ma ich co najmniej kilka różnych i są wyraźną częścią wszystkich linii wersalikami), każda linia w całości wersalikami jest napisem z ekranu. Gdy plik tego zwyczaju nie ma, wersaliki znaczą krzyk i lektor czyta jak dziś.
4. **Odzyskanie kwestii.** Linia w rzadkim stylu, który wygląda jak dialog (ta sama czcionka i prawie ten sam rozmiar), jest kwestią, gdy jest zdaniem albo mówi ją postać znana z dialogu.
5. **Nigdy, nawet w pauzie: piosenka i stopka.** Ciąg wielu linii bez kropek, trwający co najmniej pół minuty, pod którym nikt nie mówi, to piosenka, nawet gdy styl nie ma piosenki w nazwie. Taki ciąg w stylu dialogu jest piosenką tylko wtedy, gdy pole aktora nazywa go czołówką albo tyłówką. Stopka autorów napisów jest rozpoznawana także po nazwie stylu i po większej liczbie ról.

Reguła 5 zmienia głównie listę napisów, które lektor może przeczytać w pauzie. Dziś w zbiorze trafia na nią 390 linii piosenek z 12 plików i 16 stopek, a w gotowych odcinkach 27 stopek z 10 odcinków.

Liczby stoją tylko w definicjach „mało”, „średnio” i „dużo”, na początku skryptu próbnego. Najważniejsze: zwyczaj pliku z reguły 3 zaczyna się od czterech różnych podpisów bez kropki, wykrzyknika i pytajnika, które są blisko połową wszystkich linii wersalikami, a dla linii z takim znakiem potrzeba pięciu i ponad połowy.

## Przypadki brzegowe

Przykłady są wymyślone. „Czyta” znaczy: lektor czyta jak kwestię. „Ekran” znaczy: linia zostaje na ekranie, a lektor może ją przeczytać tylko w pauzie. „Nigdy” znaczy: także nie w pauzie.

| Przypadek | Przykład | Wynik |
|---|---|---|
| Pole aktora: szyld z miejscem albo kolorem | „Piekarnia”, pole `SIGN {left}` | ekran |
| To samo z wykrzyknikiem | „Świeży chleb!”, pole `SIGN FX RED` | ekran |
| Tekst czytany na głos przez postać | „Drogi pamiętniku...”, pole `text/Anna` | czyta |
| Kwestia przesunięta, bo przeszkadza szyld | „Nie słyszę cię.”, pole `Sign Overlap` | czyta |
| Samo słowo „szyld” przy zwykłym zdaniu w głównym stylu, bez żadnych zmian wyglądu | „Zaraz wracam.”, pole `SIGN` | czyta, bo to pomyłka tłumacza |
| Postać o nazwie podobnej do oznaczenia | „Rozkaz króla!”, pole `messenger` | czyta |
| Inna czcionka, rozmiar i miejsce | „Kapitan straży.” | ekran |
| Tylko przesunięta | „Zaraz wracam.” | czyta |
| Tylko w innym kolorze, na przykład drugi mówca | „Zaraz wracam.” | czyta |
| Tylko większa, na przykład krzyk | „Uciekaj!” | czyta |
| Większa i przesunięta, ale zwykłe zdanie | „Zaraz wracam.” | czyta |
| Ta sama zmiana wyglądu na większości linii stylu | cały dialog w jednej dopisanej czcionce | czyta, bo to wygląd dialogu |
| Podpis wersalikami w pliku z takim zwyczajem | „DZIEŃ SZÓSTY”, „KTO TO BYŁ?”, „HE, HE” | ekran |
| Wersaliki w pliku bez takiego zwyczaju | „PUŚĆ MNIE!” | czyta |
| Krzyk postaci znanej z dialogu, w pliku ze zwyczajem | „PUŚĆ MNIE!”, pole `Anna` | czyta |
| Jąkanie | „J-J-J...” | czyta |
| Skrót | „OK, OK.” | czyta |
| Tylko jedno słowo wersalikami | „To MAREK.” | czyta |
| Zdanie w rzadkim stylu podobnym do dialogu | „Czekaj!” u góry ekranu | czyta |
| Urwana linia znanej postaci w takim stylu | „no i co”, pole `Anna` | czyta |
| Tytuł w takim stylu | „Rozdział szósty” | ekran |
| Wiadomość w stylu o innej czcionce, nawet z nazwą postaci | „Czekaj!” na ekranie telefonu | ekran |
| Stopka z rolą | „Korekta: Jan Nowak” | nigdy |
| Stopka bez dwukropka w stylu na stopki | „QC Anna Kowalska” | nigdy |
| Zdanie zaczynające się jak stopka | „Tłumacz: co on mówi?” | czyta |
| Piosenka w stylu bez piosenki w nazwie | kilkanaście wersów czołówki | nigdy |
| Piosenka w stylu dialogu, pole aktora `OP` albo `ED` | kilkanaście wersów czołówki | nigdy |
| Postać o imieniu takim jak znak piosenki | rozmowa, pole `Ed` | czyta |
| Zapowiedź następnego odcinka złożona z kilku plansz | pięć plansz przez 20 sekund | ekran |

Każdy z tych przypadków sprawdza test `tests/scripts/subtitle_quality/test_split_proposal.py`.

## Niezmienne

- Wszystko, co jest napisem z ekranu, dalej jest tłumaczone i zostaje w pełnym pliku polskich napisów.
- Zasada, tempo i wagi czytania w pauzie (`sign_narration`) zostają bez zmian. Zmienia się tylko to, co reguła 5 z niego wyłącza.
- Plik SRT dalej jest czytany w całości, bo nie ma osobnej warstwy ekranu.
- Rysunki, karaoke, ręczny wybór stylów, wyrównanie do środka ekranu i pliki bez żadnej kwestii działają jak dziś.
- Decyzje zapadają raz, na pliku źródłowym, a polski przekład je dziedziczy.

## Co świadomie zostaje błędne

- **Piosenka w stylu dialogu bez żadnego oznaczenia:** 406 linii w 7 plikach jednej serii ze zbioru i 13 linii w jednym gotowym odcinku. Sam tekst nie odróżnia jej bezpiecznie od narracji i od przekładu bez kropek, a pomyłka zabrałaby całe minuty dialogu.
- **Podpis z jednego słowa do trzech liter** („BUM”): 20 linii w gotowych odcinkach i 17 z 24 linii, które zostają w zbiorze. Tak samo wyglądają skróty.
- **Plik z mniej niż czterema różnymi podpisami:** działa dzisiejsza reguła, więc krótki podpis bywa czytany. W gotowych odcinkach to 6 linii.
- **Napis z ekranu zapisany jak zwykłe zdanie** w stylu dialogu, bez pola aktora i bez zmian wyglądu: nic w pliku go nie zdradza.
- **Jedna linia z podpisem i kwestią naraz** („WYJŚCIE” i pod spodem „Tędy!”): lektor czyta całość, bo gubienie kwestii jest gorsze. W zbiorze jest 10 takich linii.

## Otwarte

Odpowiedzi właściciela. Reguły 1–4 od nich nie zależą.

1. **Czy podpis wersalikami czytać w pauzie?** Bez decyzji obejmie go obecna zasada, a z szacunku po długości tekstu wynika, że w gotowych odcinkach lektor przeczyta w pauzie około 270 z 340 uciszonych podpisów. Przestanie więc wchodzić w dialog, ale nie zamilknie. Propozycja: podpis z jednego albo dwóch słów (210 z 340) nigdy nie jest czytany, tak jak odgłosy, a dłuższy może być czytany w pauzie.
2. **Czy piosenkę śpiewaną przez postać w scenie czytać?** W gotowych odcinkach to 7 linii jednego odcinka, z oznaczeniem śpiewu w polu aktora. Dziś lektor je czyta. Propozycja: nie czytać, tak jak każdej piosenki.
3. **Postać, która „mówi” tylko napisem na ekranie**, na przykład potwór bez głosu: 6 linii jednego gotowego odcinka. Dziś i po zmianie to napis z ekranu, czytany w pauzie. Propozycja: zostawić.
4. **Czy regułę zwyczaju pliku stosować także do napisów SRT?** W 5 sprawdzonych odcinkach jest 75 takich podpisów i lektor czyta wszystkie. Propozycja: tak, osobną zmianą, bo dziś SRT nie ma podziału na lektora i ekran.

## Odłożone

- Piosenka w stylu dialogu rozpoznawana po jej miejscu w pliku wideo. Rozdział nazwany jak czołówka albo tyłówka ma 94 ze 109 gotowych plików, ale odłożona praca nad napisami piosenek (gałąź `feat/opening-songs`) ustaliła, że rozdziały często mylą miejsce, i znajduje piosenkę po dźwięku. Gdy ta praca wróci, jej wynik jest najlepszą poszlaką.
- Osobna ścieżka „tylko napisy z ekranu” z tego samego pliku wideo jako gotowa odpowiedź: ma ją 30 ze 109 gotowych plików.
- Rozdzielanie linii, która jest naraz podpisem i kwestią.

## Odrzucone

- „Każda linia wersalikami to podpis”, bo zgubiłaby prawdziwy krzyk. W zbiorze i w gotowych odcinkach są kwestie wykrzyczane w całości wersalikami, w plikach bez zwyczaju podpisów.
- „Każda przesunięta linia to szyld”, bo przesunięte bywają zwykłe kwestie, gdy mówią dwie osoby.
- Reguła piosenki dla linii w stylu dialogu po samym tekście, bo w próbie uznała za piosenkę dwie minuty zwykłej rozmowy.
- Model językowy jako sędzia, bo dawałby różne wyniki dla tego samego pliku.

## Warunki sukcesu

- Po wdrożeniu komenda pomiaru pokazuje dla reguł aplikacji: zgubione kwestie 0, przeczytane napisy z ekranu najwyżej 24, przeczytane linie piosenek najwyżej 406, style dobrze rozpoznane co najmniej 968 z 973. Sprawdza wykonawca.
- Lista linii, które zmieniły rolę w gotowych odcinkach, jest taka sama jak w propozycji (394 linie). Sprawdza wykonawca.
- `tests/services/subtitles/test_regression_classifier.py` przechodzi bez obniżania progu i bez nowych wyjątków.
- Przypadki brzegowe z tabeli przechodzą jako testy aplikacji, a skrypt próbny i jego testy znikają w tej samej zmianie.
- Właściciel słucha jednego gotowego odcinka z wieloma podpisami przed zmianą i po zmianie.

## Pomiar

Z folderu repozytorium, w którym `workspace/.quality` ma zbiór:

```bash
uv run python -m scripts.subtitle_quality split
```

Z innej kopii repozytorium dopisuje się `--quality <folder ze zbiorem>`. Lista linii, które zmieniają rolę w dowolnych plikach ASS:

```bash
uv run python -m scripts.subtitle_quality split <folder z plikami ASS>
```
