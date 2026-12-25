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

Serie są podzielone na dwie części. Na części roboczej powstały reguły. Część kontrolna była zamknięta, dopóki reguły nie były gotowe. Po jej otwarciu doszły trzy uzupełnienia, które nie mają więc niezależnego sprawdzenia: opis koloru albo efektu w polu aktora bez znaku rozdzielającego (jedna zmieniona linia w gotowych odcinkach), piosenka nazwana w polu aktora (30 linii w zbiorze) i szerszy wzorzec stopki, ułożony po niezależnej recenzji na stopkach z całego zbioru (74 linie).

| Część | Reguły | Zgubione kwestie | Przeczytane napisy z ekranu | Style dobrze rozpoznane |
|---|---|---|---|---|
| robocza, 21 serii | dziś | 7 z 27 617 | 402 z 2809 | 501 z 511 |
| robocza | propozycja | 0 | 31 | 507 z 511 |
| kontrolna, 14 serii | dziś | 0 z 25 025 | 111 z 2397 | 461 z 462 |
| kontrolna | propozycja | 0 | 3 | 461 z 462 |

Osobno, bo to inny kłopot: 436 linii piosenek w stylu dialogu, wszystkie w części kontrolnej. Dziś lektor czyta wszystkie, propozycja ucisza 30, a 406 zostaje (sekcja „Co świadomie zostaje błędne”).

Gotowe odcinki w `workspace/ready`: 100 odcinków z napisami ASS. Zmienia się 394 z 33 739 linii, w 21 odcinkach. 390 napisów przestaje być czytanych jak dialog, 4 zgubione kwestie wracają. Każdą z tych linii obejrzał autor reguł, a potem niezależny recenzent. Żadna nie jest pomyłką.

Skąd wiadomo, że uciszone linie to naprawdę napisy z ekranu, a nie kwestie:

- 156 uciszonych linii z 10 gotowych odcinków ma w tym samym pliku wideo angielską ścieżkę, w której tłumacz nazwał szyldy szyldami. Zgadzają się 154. Jedna z pozostałych to napis powtarzający okrzyk, który lektor i tak czyta z linii dialogu, a druga to szyld, którego ścieżka angielska nie tłumaczy.
- 5 innych odcinków z 3 serii ma osobną angielską ścieżkę z samymi napisami z ekranu. Z 78 linii wersalikami w pełnej ścieżce 65 stoi także w niej, a 13 to zastrzeżenia, szyldy i odgłosy. Żadna nie jest kwestią.
- 9 najbardziej podejrzanych linii (wersaliki, które brzmią jak okrzyk) sprawdzono na klatkach filmu. Wszystkie 9 widać na ekranie po japońsku.

## Trzy główne przyczyny pomyłek

1. **Wersaliki w stylu dialogu.** Tłumacz, który ma tylko jeden styl, zapisuje podpisy wielkimi literami. Dzisiejsza reguła chroni krótkie linie i linie z wykrzyknikiem, żeby nie zgubić krzyku, więc przepuszcza większość podpisów. To 361 linii w zbiorze i 340 z 394 zmian w gotowych odcinkach.
2. **Szyld albo stopka bez rozpoznanego oznaczenia.** Pole aktora mówi „szyld po lewej”, a program zna tylko samo słowo „szyld”. Stopka mówi „Timer” albo podaje adres grupy, a program zna tylko kilka ról. W zbiorze to 40 szyldów i 78 stopek, w gotowych odcinkach 50 szyldów.
3. **Rzadki styl dialogu.** Styl używany w odcinku przez kilka linii program uznaje za szyld, więc gubi te kwestie.

## Proponowane reguły

Sam wygląd linii w stylu dialogu nigdy nie zabiera jej głosu, bo tak samo wygląda głos z telefonu i drugi mówca. Pole aktora ze znaną postacią, czyli taką, która ma kwestie w stylu dialogu tego pliku, chroni ją przed regułą 2 i przed uznaniem za stopkę z rolą.

1. **Opis w polu aktora.** Linia, której pole aktora zaczyna się od słowa oznaczającego napis z ekranu, jest tylko na ekranie, także gdy po tym słowie stoi miejsce albo kolor. Gdy po tym słowie stoi samo imię znanej postaci, to ona czyta tekst na głos i linia zostaje u lektora.
2. **Zwyczaj pliku.** Gdy plik używa wersalików do podpisów (ma ich co najmniej kilka różnych i są wyraźną częścią wszystkich linii wersalikami), każda linia w całości wersalikami jest napisem z ekranu. Gdy plik tego zwyczaju nie ma, wersaliki znaczą krzyk i lektor czyta jak dziś. Tekst w piśmie bez wielkich liter, na przykład chińskim, nie jest wersalikami, także gdy ma w środku łaciński skrót.
3. **Odzyskanie kwestii.** Linia w rzadkim stylu, który wygląda jak dialog (ta sama czcionka i prawie ten sam rozmiar), jest kwestią, gdy sama nie zmienia wyglądu i jest zdaniem albo mówi ją postać znana z dialogu.
4. **Nigdy, nawet w pauzie: piosenka i stopka.** Ciąg wielu linii bez kropek, trwający co najmniej pół minuty, pod którym nikt nie mówi, to piosenka, nawet gdy styl nie ma piosenki w nazwie. Taki ciąg w stylu dialogu jest piosenką tylko wtedy, gdy pole aktora nazywa go czołówką albo tyłówką, a skrót jest zapisany wielkimi literami (`OP`, `ED`, `ED2`). Stopka to linia, która zaczyna się od roli przy napisach i nazwiska albo pseudonimu, podaje adres grupy albo stoi w stylu na stopki.

Reguła 4 zmienia głównie listę napisów, które lektor może przeczytać w pauzie. Dziś w zbiorze trafia na nią 390 linii piosenek z 12 plików i 70 stopek z 20 plików, a w gotowych odcinkach 27 stopek z 10 odcinków. Do tego 78 stopek i 30 linii piosenek, które dziś w zbiorze lektor czyta jak dialog, też nie jest czytanych nigdy, a nie dopiero w pauzie.

Liczby stoją tylko w definicjach „mało”, „średnio” i „dużo”, na początku skryptu próbnego. Najważniejsze: zwyczaj pliku z reguły 2 zaczyna się od czterech różnych podpisów bez kropki, wykrzyknika i pytajnika, które są blisko połową wszystkich linii wersalikami, a dla linii z takim znakiem potrzeba pięciu i ponad połowy.

## Przypadki brzegowe

Przykłady są wymyślone. „Czyta” znaczy: lektor czyta jak kwestię. „Ekran” znaczy: linia zostaje na ekranie, a lektor może ją przeczytać tylko w pauzie. „Nigdy” znaczy: także nie w pauzie.

| Przypadek | Przykład | Wynik |
|---|---|---|
| Pole aktora: szyld z miejscem albo kolorem | „Piekarnia”, pole `SIGN {left}` | ekran |
| To samo z wykrzyknikiem | „Świeży chleb!”, pole `SIGN FX RED` | ekran |
| Tekst czytany na głos przez postać | „Drogi pamiętniku...”, pole `text/Anna`, `text (Anna)` albo `Text - Anna` | czyta |
| Szyld obok postaci | „Stolik numer dwa”, pole `text; left of Anna` | ekran |
| Kwestia przesunięta, bo przeszkadza szyld | „Nie słyszę cię.”, pole `Sign Overlap` | czyta |
| Samo słowo „szyld” przy zwykłym zdaniu w głównym stylu, bez żadnych zmian wyglądu | „Zaraz wracam.”, pole `SIGN` | czyta, bo to pomyłka tłumacza |
| Postać o nazwie podobnej do oznaczenia | „Rozkaz króla!”, pole `messenger` | czyta |
| Samo słowo „szyld”, a linia ma inny wygląd niż dialog | „Gratulacje!” w innym kolorze, pole `SIGN` | ekran |
| Głos z telefonu | „Halo, słyszysz mnie?” inną czcionką, pole `Anna` | czyta |
| Drugi mówca | „Zaraz wracam.” w innym rozmiarze, miejscu i kolorze, puste pole aktora | czyta |
| Podpis wersalikami w pliku z takim zwyczajem | „DZIEŃ SZÓSTY”, „KTO TO BYŁ?”, „HE, HE” | ekran |
| Wersaliki w pliku bez takiego zwyczaju | „PUŚĆ MNIE!” | czyta |
| Krzyk postaci znanej z dialogu, w pliku ze zwyczajem | „PUŚĆ MNIE!” i „PUŚĆ MNIE”, pole `Anna` | czyta |
| Zdanie w piśmie bez wielkich liter z łacińskim skrótem | „我在NASA工作” | czyta |
| Jąkanie | „J-J-J...” | czyta |
| Skrót | „OK, OK.” | czyta |
| Tylko jedno słowo wersalikami | „To MAREK.” | czyta |
| Zdanie w rzadkim stylu podobnym do dialogu | „Czekaj!” u góry ekranu | czyta |
| Urwana linia znanej postaci w takim stylu | „no i co”, pole `Anna` | czyta |
| Tytuł w takim stylu | „Rozdział szósty” | ekran |
| Zdanie w takim stylu, ale z dopisaną inną czcionką | „Czekaj!” | ekran, jak dziś |
| Wiadomość w stylu o innej czcionce, nawet z nazwą postaci | „Czekaj!” na ekranie telefonu | ekran |
| Stopka z rolą i nazwiskiem albo pseudonimami | „Korekta: Jan Nowak”, „Timer: marek”, „QC: Marek, Ola” | nigdy |
| Adres albo ogłoszenie grupy | „Strona: www.example.com”, „Zapraszamy na discord.gg/example” | nigdy |
| Stopka bez dwukropka w stylu na stopki | „QC Anna Kowalska” | nigdy |
| Szyld w stylu, który ma w nazwie tylko słowo „napisy” | „Piekarnia” | ekran |
| Kwestia zaczynająca się jak stopka | „Tłumacz: co on mówi?”, „Tłumacz: Nie wiem” | czyta |
| Adres w środku zdania | „Wejdź na www.example.com” | czyta |
| Piosenka w stylu bez piosenki w nazwie | kilkanaście wersów czołówki | nigdy |
| Piosenka w stylu dialogu, pole aktora `OP` albo `ED` | kilkanaście wersów czołówki | nigdy |
| Postać o imieniu podobnym do znaku piosenki | 40 sekund monologu bez kropek, pole `Ed` | czyta |
| Zapowiedź następnego odcinka złożona z kilku plansz | pięć plansz przez 20 sekund | ekran |

Każdy z tych przypadków sprawdza test `tests/scripts/subtitle_quality/test_split_proposal.py`.

## Niezmienne

- Wszystko, co jest napisem z ekranu, dalej jest tłumaczone i zostaje w pełnym pliku polskich napisów.
- Zasada, tempo i wagi czytania w pauzie (`sign_narration`) zostają bez zmian. Zmienia się tylko to, co reguła 4 z niego wyłącza.
- Plik SRT dalej jest czytany w całości, bo nie ma osobnej warstwy ekranu.
- Rysunki, karaoke, ręczny wybór stylów, wyrównanie do środka ekranu i pliki bez żadnej kwestii działają jak dziś.
- Decyzje zapadają raz, na pliku źródłowym, a polski przekład je dziedziczy.

## Co świadomie zostaje błędne

- **Piosenka w stylu dialogu bez żadnego oznaczenia:** 406 linii w 7 plikach jednej serii ze zbioru i 13 linii w jednym gotowym odcinku. Sam tekst nie odróżnia jej bezpiecznie od narracji i od przekładu bez kropek, a pomyłka zabrałaby całe minuty dialogu.
- **Krzyk wersalikami bez pola aktora w pliku ze zwyczajem podpisów:** taka kwestia ginie, bo wygląda dokładnie jak podpis. Pole aktora ją chroni, ale imiona postaci ma tylko 2 z 18 gotowych odcinków z tym zwyczajem. W zbiorze i w gotowych odcinkach nie ma ani jednej takiej kwestii.
- **Postać, która mówi samymi wersalikami** bez kropek i bez pola aktora, na przykład robot: jej linie wyglądają jak podpisy i giną. W zbiorze i w gotowych odcinkach takiej postaci nie ma.
- **Kwestia z samych skrótowców** („NASA?”) w pliku ze zwyczajem podpisów, bez pola aktora: zostaje na ekranie.
- **Kwestia zapisana dokładnie jak stopka** („Tłumacz: Pani Anno”) bez kropki i bez pola aktora oraz długi monolog bez kropek postaci wpisanej jako `ED` wielkimi literami: nie są czytane. W zbiorze i w gotowych odcinkach takich nie ma.
- **Podpis z jednego słowa do trzech liter** („BUM”): 20 linii w gotowych odcinkach i 17 z 34 napisów, które w zbiorze zostają czytane. Tak samo wyglądają skróty.
- **Szyld i zastrzeżenie w stylu dialogu, które zdradza tylko wygląd:** 10 linii w zbiorze i żadna w gotowych odcinkach. To 5 szyldów, 3 zastrzeżenia o fikcji i 2 podziękowania dla wspierających. Reguła wyglądu uciszyłaby je, ale zabrałaby głos z telefonu (sekcja „Odrzucone”).
- **Plik z mniej niż czterema różnymi podpisami:** działa dzisiejsza reguła, więc krótki podpis bywa czytany. W gotowych odcinkach to 6 linii.
- **Napis z ekranu zapisany jak zwykłe zdanie** w stylu dialogu, bez pola aktora i bez zmian wyglądu: nic w pliku go nie zdradza.
- **Jedna linia z podpisem i kwestią naraz** („WYJŚCIE” i pod spodem „Tędy!”): lektor czyta całość, bo gubienie kwestii jest gorsze. W zbiorze jest 10 takich linii.

## Otwarte

Pytanie zadane właścicielowi:

1. **Czy podpis wersalikami czytać w pauzie?** Propozycja: podpis z jednego albo dwóch słów (229 z 340 w gotowych odcinkach) nigdy nie jest czytany, tak jak odgłosy, a dłuższy tylko w pauzie. Bez tej decyzji obejmie go obecna zasada i lektor przeczyta w pauzach około 270 z 340.

Przyjęte według propozycji, chyba że właściciel powie inaczej:

2. **Piosenka śpiewana przez postać w scenie** (7 linii jednego gotowego odcinka, oznaczone w polu aktora): nie jest czytana, tak jak każda piosenka. Skrypt próbny jeszcze tego nie robi.
3. **Postać, która „mówi” tylko napisem na ekranie** (6 linii jednego gotowego odcinka): zostaje jak dziś, na ekranie i w pauzie.
4. **Podpisy wersalikami w napisach SRT** (75 w 5 sprawdzonych odcinkach): ta sama reguła, ale osobną zmianą, bo dziś SRT nie ma podziału na lektora i ekran.

## Odłożone

- Piosenka w stylu dialogu rozpoznawana po jej miejscu w pliku wideo. Rozdział nazwany jak czołówka albo tyłówka ma 94 ze 109 gotowych plików, ale odłożona praca nad napisami piosenek (gałąź `feat/opening-songs`) ustaliła, że rozdziały często mylą miejsce, i znajduje piosenkę po dźwięku. Gdy ta praca wróci, jej wynik jest najlepszą poszlaką.
- Osobna ścieżka „tylko napisy z ekranu” z tego samego pliku wideo jako gotowa odpowiedź: ma ją 30 ze 109 gotowych plików.
- Rozdzielanie linii, która jest naraz podpisem i kwestią.

## Odrzucone

- „Każda linia wersalikami to podpis”, bo zgubiłaby prawdziwy krzyk. W zbiorze i w gotowych odcinkach są kwestie wykrzyczane w całości wersalikami, w plikach bez zwyczaju podpisów.
- „Linia z inną czcionką, rozmiarem i miejscem to szyld”, bo tak samo zapisuje się głos z telefonu i drugiego mówcę. Taka reguła nie zmieniała niczego w gotowych odcinkach, a w zbiorze łapała 84 linie, z czego 74 to stopki, które rozpoznaje teraz ich treść.
- „Każda przesunięta linia to szyld”, bo przesunięte bywają zwykłe kwestie, gdy mówią dwie osoby.
- Reguła piosenki dla linii w stylu dialogu po samym tekście, bo w próbie uznała za piosenkę dwie minuty zwykłej rozmowy.
- Model językowy jako sędzia, bo dawałby różne wyniki dla tego samego pliku.

## Warunki sukcesu

- Po wdrożeniu komenda pomiaru pokazuje dla reguł aplikacji: zgubione kwestie 0, przeczytane napisy z ekranu najwyżej 34, przeczytane linie piosenek najwyżej 406, style dobrze rozpoznane co najmniej 968 z 973. Sprawdza wykonawca.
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
