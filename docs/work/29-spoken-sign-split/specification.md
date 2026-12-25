# Co lektor czyta, a co jest tylko na ekranie

Stan: przyjęta przez właściciela 2026-12-25, reguły działają w aplikacji (`anishift/services/subtitles/roles.py`), a wszystkie liczby niżej pochodzą z niej. Tego samego dnia właściciel zmienił jedną decyzję: krótki podpis wersalikami nie jest już wyjątkiem i lektor może go przeczytać w pauzie, jak każdy szyld. Podpisy w plikach SRT doszły osobną zmianą z tej samej propozycji (sekcja „Pliki SRT”). „Dziś” i „przed zmianą” znaczą w tym dokumencie stan sprzed tych reguł. Zgłoszenie: [#16](https://github.com/MattyMroz/AniShift/issues/16).

## Cel

Lektor czyta każdą kwestię, a napisu z ekranu nigdy nie czyta tak, jakby ktoś go mówił.

Najważniejsze: żadna kwestia nie ginie. Przeczytany napis jest tylko hałasem, a pominięta kwestia to dziura w odcinku.

## Powód

Przed zmianą lektor czytał jak dialog setki komiksowych podpisów, szyldów i stopek, bo twórcy napisów wpisują je w ten sam styl co dialog. Kilka prawdziwych kwestii pomijał, bo stoją w rzadkim stylu, na przykład u góry ekranu.

## Nazwy

- **Kwestia**: to, co postać mówi albo myśli na głos.
- **Napis z ekranu**: szyld, tytuł, wiadomość, podpis. Widz go widzi, nikt go nie mówi.
- **Podpis wersalikami**: komiksowy dopisek na ekranie, który tłumacz zapisał samymi wielkimi literami.
- **Czytanie w pauzie**: obecna zasada `sign_narration`. Lektor może przeczytać napis z ekranu tylko wtedy, gdy nikt nie mówi.
- **Styl**: nazwany wygląd linii w pliku ASS, na przykład dialog, góra ekranu, szyld.
- **Pole aktora**: miejsce w pliku ASS, w którym tłumacz wpisuje, kto mówi, albo że to szyld.

## Stan wyjściowy

Zbiór z etykietami: 183 pliki, 35 serii. Etykiety stylów istniały wcześniej. Ta praca dodała etykiety 1321 linii, bo jeden styl często miesza dialog z napisami i etykieta stylu tego nie widzi (`scripts/subtitle_quality/split_labels.json`, same numery).

Serie są podzielone na dwie części. Na części roboczej powstały reguły. Część kontrolna była zamknięta, dopóki reguły nie były gotowe. Po jej otwarciu doszły trzy uzupełnienia, które nie mają więc niezależnego sprawdzenia: opis koloru albo efektu w polu aktora bez znaku rozdzielającego (jedna zmieniona linia w gotowych odcinkach), piosenka nazwana w polu aktora (30 linii w zbiorze) i szerszy wzorzec stopki, ułożony po niezależnej recenzji na stopkach z całego zbioru (74 linie). Poprawki po recenzji wdrożenia (styl nazwany jak szyld, jedno pole aktora w całym pliku, słowa złożone i adres w zdaniu) nie zmieniły żadnej linii w zbiorze ani w gotowych odcinkach.

| Część | Reguły | Zgubione kwestie | Przeczytane napisy z ekranu | Style dobrze rozpoznane |
|---|---|---|---|---|
| robocza, 21 serii | przed zmianą | 7 z 27 617 | 402 z 2809 | 501 z 511 |
| robocza | po zmianie | 0 | 31 | 507 z 511 |
| kontrolna, 14 serii | przed zmianą | 0 z 25 025 | 111 z 2397 | 461 z 462 |
| kontrolna | po zmianie | 0 | 3 | 461 z 462 |

Osobno, bo to inny kłopot: 436 linii piosenek w stylu dialogu, wszystkie w części kontrolnej. Przed zmianą lektor czytał wszystkie, reguły uciszają 30, a 406 zostaje (sekcja „Co świadomie zostaje błędne”).

Gotowe odcinki w `workspace/ready`: 100 odcinków z napisami ASS. Zmieniają się 404 z 33 739 linii, w 23 odcinkach. 390 napisów przestaje być czytanych jak dialog, 4 zgubione kwestie wracają, a 10 linii to piosenki śpiewane przez postać w scenie. 394 linie poza piosenkami obejrzał autor reguł, a potem niezależny recenzent. Żadna nie jest pomyłką. Gotowe pliki zostają bez zmian: reguły działają dla nowych odcinków i przy ponownym zrobieniu.

Skąd wiadomo, że uciszone linie to naprawdę napisy z ekranu, a nie kwestie:

- 156 uciszonych linii z 10 gotowych odcinków ma w tym samym pliku wideo angielską ścieżkę, w której tłumacz nazwał szyldy szyldami. Zgadzają się 154. Jedna z pozostałych to napis powtarzający okrzyk, który lektor i tak czyta z linii dialogu, a druga to szyld, którego ścieżka angielska nie tłumaczy.
- 5 innych odcinków z 3 serii ma osobną angielską ścieżkę z samymi napisami z ekranu. Z 78 linii wersalikami w pełnej ścieżce 65 stoi także w niej, a 13 to zastrzeżenia, szyldy i odgłosy. Żadna nie jest kwestią.
- 9 najbardziej podejrzanych linii (wersaliki, które brzmią jak okrzyk) sprawdzono na klatkach filmu. Wszystkie 9 widać na ekranie po japońsku.

## Trzy główne przyczyny pomyłek

1. **Wersaliki w stylu dialogu.** Tłumacz, który ma tylko jeden styl, zapisuje podpisy wielkimi literami. Dzisiejsza reguła chroni krótkie linie i linie z wykrzyknikiem, żeby nie zgubić krzyku, więc przepuszcza większość podpisów. To 361 linii w zbiorze i 340 z 404 zmian w gotowych odcinkach.
2. **Szyld albo stopka bez rozpoznanego oznaczenia.** Pole aktora mówi „szyld po lewej”, a program zna tylko samo słowo „szyld”. Stopka mówi „Timer” albo podaje adres grupy, a program zna tylko kilka ról. W zbiorze to 40 szyldów i 78 stopek, w gotowych odcinkach 50 szyldów.
3. **Rzadki styl dialogu.** Styl używany w odcinku przez kilka linii program uznaje za szyld, więc gubi te kwestie.

## Reguły

Sam wygląd linii w stylu dialogu nigdy nie zabiera jej głosu, bo tak samo wygląda głos z telefonu i drugi mówca. Pole aktora ze znaną postacią, czyli taką, która ma kwestie w stylu dialogu tego pliku, chroni ją przed regułą 2 i przed uznaniem za stopkę, która zaczyna się od osoby („Tłumacz:”, „Timer:”). Stopki, która zaczyna się od czynności („Korekta:”, „Tłumaczenie:”), pole aktora nie chroni, bo w prawdziwych plikach takie linie mają wpisane imiona postaci.

1. **Opis w polu aktora.** Linia, której pole aktora zaczyna się od słowa oznaczającego napis z ekranu, jest tylko na ekranie, także gdy po tym słowie stoi miejsce albo kolor. Gdy po tym słowie stoi samo imię znanej postaci, to ona czyta tekst na głos i linia zostaje u lektora. Nazwa postaci, która tylko zaczyna się od takiego słowa (`Sign Holder`), nie jest oznaczeniem. Nie jest nim też słowo, które stoi przy większości linii dialogu w pliku (`Caption`, `Title`, `text`), bo wtedy niczego nie odróżnia. Wyjątek to `SIGN`: tak wyglądają ścieżki z samymi szyldami.
2. **Zwyczaj pliku.** Gdy plik używa wersalików do podpisów (ma ich co najmniej kilka różnych i są wyraźną częścią wszystkich linii wersalikami), każda linia w całości wersalikami jest napisem z ekranu. Lektor może ją przeczytać tylko w pauzie, także gdy ma jedno słowo albo jest tytułem odcinka. Odgłos z powtórzonego słowa („TUP, TUP”) tryb `smart` dalej pomija. Gdy plik tego zwyczaju nie ma, wersaliki znaczą krzyk i lektor czyta jak dziś. Zwyczaju nie ma plik, w którym wersaliki to duża część wszystkich linii, bo wtedy są po prostu jego pismem. Podpisem przy ustalaniu zwyczaju nie jest też linia, w której stoi nawias, gwiazdka albo znak piosenki („[DRZWI SKRZYPIĄ]”, „TŁUM: (WIWATUJE)”, „♪”, „♫”, „#”), bo tak piszą napisy dla niesłyszących. Taka linia liczy się przeciw zwyczajowi, jak każda inna linia wersalikami. Imię przed dwukropkiem chroni linię tak jak pole aktora, gdy w innym miejscu pliku stoi przed zwykłą kwestią („ANNA: Chodź tu” i „ANNA: OK”). Tekst w piśmie bez wielkich liter, na przykład chińskim, nie jest wersalikami, także gdy ma w środku łaciński skrót.
3. **Odzyskanie kwestii.** Linia w rzadkim stylu, który wygląda jak dialog (ta sama czcionka i prawie ten sam rozmiar), jest kwestią, gdy sama nie zmienia wyglądu i jest zdaniem albo mówi ją postać znana z dialogu. Styl, którego nazwa mówi, że to szyld, tytuł albo notatka, nie przechodzi przez tę regułę, nawet gdy wygląda jak dialog.
4. **Nigdy, nawet w pauzie: piosenka i stopka.** Ciąg wielu linii bez kropek, trwający co najmniej pół minuty, pod którym nikt nie mówi, to piosenka, nawet gdy styl nie ma piosenki w nazwie. Taki ciąg w stylu dialogu jest piosenką tylko wtedy, gdy pole aktora nazywa go czołówką albo tyłówką, a skrót jest zapisany wielkimi literami (`OP`, `ED`, `ED2`). Linia, którą postać śpiewa w scenie, jest piosenką, gdy mówi to pole aktora (`Anna; Singing`, `Anna-Song`). Napis, który widać w czasie piosenki, nie jest czytany, jak dziś przy piosenkach nazwanych w stylu. Stopka to linia, która zaczyna się od roli przy napisach, dwukropka albo łącznika między spacjami i nazwiska albo pseudonimu, stoi w stylu na stopki albo podaje adres. Adres jest stopką tylko wtedy, gdy zaczyna albo kończy linię bez znaku końca zdania.

Reguła 4 skraca też listę napisów, które lektor może przeczytać w pauzie. W gotowych odcinkach wypada z niej 27 stopek, które już dziś były tylko na ekranie, a w zbiorze głównie piosenki z 12 plików i stopki z 20 plików.

Z 340 podpisów wersalikami, które w gotowych odcinkach przestają być dialogiem, lektor przeczyta w pauzach około 289, średnio 18 na odcinek z podpisami. Z 228 krótkich, czyli z jednego albo dwóch słów, przeczyta około 193. To szacunek z długości tekstu przy 15 znakach na sekundę i domyślnym przyspieszeniu do 20%; przy 13 i 18 znakach wychodzi 263 i 310.

Postać, która „mówi” tylko napisem na ekranie, na przykład potwór bez głosu, zostaje jak dziś: na ekranie, z czytaniem w pauzie.

Liczby stoją tylko w definicjach „mało”, „średnio” i „dużo”, na początku pliku `roles.py`. Najważniejsze: zwyczaj pliku z reguły 2 zaczyna się od czterech różnych podpisów bez kropki, wykrzyknika i pytajnika, które są blisko połową wszystkich linii wersalikami, a dla linii z takim znakiem potrzeba pięciu i ponad połowy. Zwyczaj znika, gdy wersaliki to około jednej trzeciej linii pliku. W sprawdzonych plikach z dialogiem to najwyżej 18%, a po przepisaniu całego pliku na wersaliki co najmniej 92%.

## Pliki SRT

Plik SRT nie ma stylów ani pola aktora, więc działa w nim tylko reguła 2, z tymi samymi progami. Podpis wersalikami w pliku ze zwyczajem podpisów zostaje na ekranie, a lektor może go przeczytać w pauzie. Każda inna linia jest kwestią, także stopka i długi krzyk wersalikami w pliku bez takiego zwyczaju. Decyzja zapada na pliku źródłowym, więc podpis zostaje podpisem także wtedy, gdy przekład ma małe litery albo jest zapisany jako ASS, który zaokrągla czasy do setnych sekundy. Dokument SRT czytany jako książka jest czytany w całości, bo jego tytuły rozdziałów wersalikami to treść.

Sprawdzone pliki: 10 gotowych napisów SRT i 283 ścieżki SRT w 28 z 123 gotowych plików wideo, razem 93 745 linii.

- 2978 linii przestaje być kwestią. Zgubionych kwestii: 0.
- W ścieżkach wideo to 2824 linie. 497 przeczytał autor reguł, w tym wszystkie polskie i angielskie. Pozostałe 2327 w innych językach stoi w czasie, w którym inna ścieżka tego samego odcinka ma napis z ekranu. 4 wątpliwe miejsca sprawdzono na klatkach filmu: wszystkie widać na ekranie.
- W gotowych napisach SRT to 154 linie w 9 z 10 plików. Lektor przeczyta w pauzach około 106 z nich (szacunek jak wyżej, 15 znaków na sekundę).
- Pliki ASS zapisane jako SRT (183 ze zbioru i 100 gotowych): żadna kwestia nie ginie, choć SRT gubi pole aktora, które chroni krzyk znanej postaci.
- Pliki SRT bez podpisów przepisane całe na wersaliki (86 plików w trzech zapisach: jak w pliku, jedna linia na napis, bez znaków zdania): żadna kwestia nie ginie.

Napisy ekranowe z SRT powstają, gdy ten sam przebieg robi lektora albo pełne polskie napisy, i wtedy, gdy plik SRT jest po polsku. Zamówione same z obcego pliku nie powstają, jak dotąd, bo kosztowałyby przekład całego pliku ([#47](https://github.com/MattyMroz/AniShift/issues/47)).

Skutek uboczny: `anishift run` i „Auto” z zamówionymi napisami ekranowymi dorobią `.displayed.pl.srt` w 9 gotowych odcinkach z podpisami, a ich lektora i pełnych napisów nie ruszą.

## Przypadki brzegowe

Przykłady są wymyślone. „Czyta” znaczy: lektor czyta jak kwestię. „Ekran” znaczy: linia zostaje na ekranie, a lektor może ją przeczytać tylko w pauzie. „Nigdy” znaczy: także nie w pauzie.

| Przypadek | Przykład | Wynik |
|---|---|---|
| Pole aktora: szyld z miejscem albo kolorem | „Piekarnia”, pole `SIGN {left}` | ekran |
| To samo z wykrzyknikiem | „Świeży chleb!”, pole `SIGN FX RED` | ekran |
| Tekst czytany na głos przez postać | „Drogi pamiętniku...”, pole `text/Anna`, `text (Anna)` albo `Text - Anna` | czyta |
| Szyld obok postaci | „Stolik numer dwa”, pole `text; left of Anna` | ekran |
| Postać o nazwie, która zaczyna się od oznaczenia | „Zaraz wracam.”, pole `Sign Holder` | czyta |
| Kwestia przesunięta, bo przeszkadza szyld | „Nie słyszę cię.”, pole `Sign Overlap` | czyta |
| Samo słowo „szyld” przy zwykłym zdaniu w głównym stylu, bez żadnych zmian wyglądu | „Zaraz wracam.”, pole `SIGN` | czyta, bo to pomyłka tłumacza |
| Postać o nazwie podobnej do oznaczenia | „Rozkaz króla!”, pole `messenger` | czyta |
| Pole aktora mówi „napis”, a nie „szyld” | „Zaraz wracam”, pole `Subtitle` | czyta |
| To samo słowo przy większości linii dialogu w pliku | zwykła rozmowa, prawie wszędzie pole `Caption`, `Title`, `Message`, `SFX` albo `text` | czyta |
| Ścieżka z samymi szyldami | same szyldy, wszędzie pole `SIGN FX` | ekran |
| Samo słowo „szyld”, a linia ma inny wygląd niż dialog | „Gratulacje!” w innym kolorze, pole `SIGN` | ekran |
| Głos z telefonu | „Halo, słyszysz mnie?” inną czcionką, pole `Anna` | czyta |
| Drugi mówca | „Zaraz wracam.” w innym rozmiarze, miejscu i kolorze, puste pole aktora | czyta |
| Podpis wersalikami w pliku z takim zwyczajem, każdej długości | „DZIEŃ SZÓSTY”, „KTO TO BYŁ?”, „HE, HE” | ekran |
| Plik z trzema różnymi podpisami | „KTO TO BYŁ” jako trzeci | czyta |
| Plik z czterema różnymi podpisami | „KTO TO BYŁ” jako czwarty | ekran |
| Podpis ze znakiem zdania obok czterech innych | „KTO TO BYŁ?” | czyta |
| Podpis ze znakiem zdania obok pięciu innych | „KTO TO BYŁ?” | ekran |
| Wersaliki w pliku bez takiego zwyczaju | „PUŚĆ MNIE!” | czyta |
| Krzyk postaci znanej z dialogu, w pliku ze zwyczajem | „PUŚĆ MNIE!” i „PUŚĆ MNIE”, pole `Anna` | czyta |
| SRT: podpis wersalikami w pliku z takim zwyczajem | „STARY MŁYN” | ekran |
| SRT: ten sam podpis, a przekład ma małe litery | „OLD MILL” i „Stary młyn” | ekran |
| SRT: odgłos w gwiazdkach w pliku z takim zwyczajem | „*BUM BUM*” | nigdy |
| SRT: kwestia obok podpisów | „Puść mnie!” | czyta |
| SRT: wersaliki w pliku bez takiego zwyczaju, także długie | „PUŚĆ MNIE!”, „PUŚĆ MNIE STĄD NATYCHMIAST” | czyta |
| SRT dla niesłyszących: krzyk obok opisów dźwięków, bez podpisów | „[DRZWI SKRZYPIĄ]”, „TŁUM: (WIWATUJE)” albo „# KWIATY ŚPIĄ #” i „UCIEKAJ!” | czyta wszystko, jak dziś |
| SRT: cztery podpisy obok sześciu opisów dźwięków | „STARY MŁYN” | czyta |
| SRT: podpis z numerem | „SALA #1” | ekran |
| SRT: imię znane ze zwykłej kwestii, w pliku ze zwyczajem podpisów | „ANNA: OK”, „ANNA: PUŚĆ MNIE!”, a gdzie indziej „ANNA: Chodź tu.” | czyta |
| SRT: imię, które stoi tylko przed wersalikami, w pliku ze zwyczajem podpisów | „ANNA: OK” | ekran |
| SRT: podpis z dwukropkiem | „DZIEŃ 2: PRZYJAZD” | ekran |
| SRT: cały plik wersalikami, także bez znaków zdania | „PUŚĆ MNIE” | czyta |
| SRT: stopka | „Korekta: Jan Nowak” | czyta, jak dziś |
| SRT czytany jako książka | „ROZDZIAŁ PIERWSZY” | czyta |
| Zdanie w piśmie bez wielkich liter z łacińskim skrótem | „我在NASA工作” | czyta |
| Jąkanie | „J-J-J...” | czyta |
| Skrót | „OK, OK.” | czyta |
| Tylko jedno słowo wersalikami | „To MAREK.” | czyta |
| Zdanie w rzadkim stylu podobnym do dialogu | „Czekaj!” u góry ekranu | czyta |
| Urwana linia znanej postaci w takim stylu | „no i co”, pole `Anna` | czyta |
| Tytuł w takim stylu | „Rozdział szósty” | ekran |
| Zdanie w takim stylu, ale z dopisaną inną czcionką | „Czekaj!” | ekran, jak dziś |
| Zdanie w rzadkim stylu z czcionką dialogu, ale innym rozmiarem | „Czekaj!” | ekran, jak dziś |
| Zdanie w stylu nazwanym jak szyld, choć wygląda jak dialog | „Wstęp wzbroniony!”, styl `Sign` | ekran |
| Wiadomość w stylu o innej czcionce, nawet z nazwą postaci | „Czekaj!” na ekranie telefonu | ekran |
| Stopka z rolą i nazwiskiem albo pseudonimami | „Korekta: Jan Nowak”, „Timer: marek”, „QC: Marek, Ola” | nigdy |
| Adres albo ogłoszenie grupy | „Strona: www.example.com”, „Zapraszamy na discord.gg/example” | nigdy |
| Stopka bez dwukropka w stylu na stopki | „QC Anna Kowalska” | nigdy |
| Szyld w stylu, który ma w nazwie tylko słowo „napisy” | „Piekarnia” | ekran |
| Kwestia zaczynająca się jak stopka | „Tłumacz: co on mówi?”, „Tłumacz: Nie wiem”, „Tłumacz: Nie, on się nie zgadza” | czyta |
| Słowo złożone, które zaczyna się jak rola | „Karaoke-Bar w Shibuyi” | czyta |
| Adres w zdaniu | „Wejdź na www.example.com”, „Wejdź na https://example.com i zobacz.”, „Napisz na discord.gg/example!” | czyta |
| Piosenka w stylu bez piosenki w nazwie | kilkanaście wersów czołówki | nigdy |
| Piosenka w stylu dialogu, pole aktora `OP` albo `ED` | kilkanaście wersów czołówki | nigdy |
| Piosenka śpiewana przez postać w scenie | „Kwiaty śpią”, pole `Anna; Singing` albo `Anna-Song` | nigdy |
| Postać z „Song” w imieniu | „Zaraz wracam.”, pole `Ji-Song` | czyta |
| Szyld widoczny w czasie piosenki | „Kwiaciarnia” w połowie czołówki | nigdy |
| Postać o imieniu podobnym do znaku piosenki | 40 sekund monologu bez kropek, pole `Ed` | czyta |
| Zapowiedź następnego odcinka złożona z kilku plansz | pięć plansz przez 20 sekund | ekran |
| Ciąg napisów, któremu brakuje jednej cechy piosenki | cztery różne teksty w kółko; krócej niż pół minuty; zdania z kropkami; długie przerwy; ktoś mówi w tym czasie | ekran |

Każdy z tych przypadków sprawdza `tests/services/subtitles/test_subtitles_roles.py`, a `Sign Holder` starszy test w `test_subtitles_split.py`. Podpis SRT z przekładem małymi literami, zapisanym jako SRT i jako ASS, sprawdza `tests/application/test_execution_handlers.py`, a książkę `tests/application/test_tts_handler.py`.

## Niezmienne

- Wszystko, co jest napisem z ekranu, dalej jest tłumaczone i zostaje w pełnym pliku polskich napisów.
- Zasada, tempo i wagi czytania w pauzie (`sign_narration`) zostają bez zmian. Zmienia się tylko to, co reguła 4 z niego wyłącza.
- Rysunki, karaoke, ręczny wybór stylów, wyrównanie do środka ekranu i pliki bez żadnej kwestii działają jak dziś.
- Decyzje zapadają raz, na pliku źródłowym, a polski przekład je dziedziczy.

## Co świadomie zostaje błędne

- **Piosenka w stylu dialogu bez żadnego oznaczenia:** 406 linii w 7 plikach jednej serii ze zbioru i 13 linii w jednym gotowym odcinku. Sam tekst nie odróżnia jej bezpiecznie od narracji i od przekładu bez kropek, a pomyłka zabrałaby całe minuty dialogu.
- **Krzyk wersalikami bez pola aktora w pliku ze zwyczajem podpisów:** taka kwestia przestaje być dialogiem i zostaje najwyżej w pauzie, bo wygląda dokładnie jak podpis. Chroni ją pole aktora albo imię przed dwukropkiem znane ze zwykłej kwestii, ale imiona postaci ma tylko 2 z 18 gotowych odcinków z tym zwyczajem. W zbiorze i w gotowych odcinkach nie ma ani jednej takiej kwestii.
- **Długi krzyk wersalikami bez znaku na końcu i bez przecinka** (od czterech słów), także znanej postaci: starsza reguła długich wersalików działa jak dziś i uznaje go za napis. W zbiorze nie ma takiej kwestii.
- **Postać, która mówi samymi wersalikami** bez kropek i bez pola aktora, na przykład robot: jej linie wyglądają jak podpisy, więc lektor przeczyta je najwyżej w pauzie. W zbiorze i w gotowych odcinkach takiej postaci nie ma.
- **Kwestia z samych skrótowców** („NASA?”) w pliku ze zwyczajem podpisów, bez pola aktora: zostaje na ekranie.
- **Kwestia zapisana dokładnie jak stopka** („Tłumacz: Pani Anno”) bez kropki i bez pola aktora oraz długi monolog bez kropek postaci wpisanej jako `ED` wielkimi literami: nie są czytane. W zbiorze i w gotowych odcinkach takich nie ma.
- **Podpis z jednego słowa do trzech liter** („BUM”): 20 linii w gotowych odcinkach i 17 z 34 napisów, które w zbiorze zostają czytane. Tak samo wyglądają skróty.
- **Szyld i zastrzeżenie w stylu dialogu, które zdradza tylko wygląd:** 10 linii w zbiorze i żadna w gotowych odcinkach. To 5 szyldów, 3 zastrzeżenia o fikcji i 2 podziękowania dla wspierających. Reguła wyglądu uciszyłaby je, ale zabrałaby głos z telefonu (sekcja „Odrzucone”).
- **Plik z mniej niż czterema różnymi podpisami:** działa dzisiejsza reguła, więc krótki podpis bywa czytany. W gotowych odcinkach to 6 linii.
- **Podpis ze znakiem zdania w pliku SRT z czterema podpisami bez znaku:** 3 linie w jednym gotowym odcinku zostają kwestiami. Próg jest ten sam co w ASS.
- **Szyld małymi literami i stopka w SRT:** lektor je czyta jak dziś, bo w SRT działa tylko reguła 2.
- **Ścieżka SRT z samymi podpisami wersalikami:** lektor czyta ją jak dziś, bo wygląda jak krótki film zapisany w całości wersalikami. Takich ścieżek jest 24 z 283, a każda ma najwyżej 43 linie i stoi obok pełnych napisów.
- **Podpisy wersalikami w nawiasach**, gdy plik nie ma dość innych podpisów: lektor czyta je i podpisy obok nich, bo tak samo wyglądają opisy dźwięków. To 23 linie w 4 z 283 ścieżek SRT. Dotyczy to także ASS: w szerszym zbiorze 875 plików w różnych językach to 73 linie w 7 plikach. W zbiorze z etykietami i w gotowych odcinkach ASS nie zmienia się żadna linia.
- **Opis dźwięku wersalikami bez nawiasów** („DRZWI SKRZYPIĄ”): wygląda dokładnie jak podpis, więc tworzy zwyczaj, a krzyk wersalikami w takim pliku trafia najwyżej do pauzy. W sprawdzonych plikach nie zginęła przez to żadna kwestia.
- **Napis z ekranu zapisany jak zwykłe zdanie** w stylu dialogu, bez pola aktora i bez zmian wyglądu: nic w pliku go nie zdradza.
- **Jedna linia z podpisem i kwestią naraz** („WYJŚCIE” i pod spodem „Tędy!”): lektor czyta całość, bo gubienie kwestii jest gorsze. W zbiorze jest 10 takich linii.

## Odłożone

- Piosenka w stylu dialogu rozpoznawana po jej miejscu w pliku wideo. Rozdział nazwany jak czołówka albo tyłówka ma 94 ze 109 gotowych plików, ale odłożona praca nad napisami piosenek (gałąź `feat/opening-songs`) ustaliła, że rozdziały często mylą miejsce, i znajduje piosenkę po dźwięku. Gdy ta praca wróci, jej wynik jest najlepszą poszlaką.
- Osobna ścieżka „tylko napisy z ekranu” z tego samego pliku wideo jako gotowa odpowiedź: ma ją 30 ze 109 gotowych plików.
- Rozdzielanie linii, która jest naraz podpisem i kwestią.

## Odrzucone

- „Każda linia wersalikami to podpis”, bo zgubiłaby prawdziwy krzyk. W zbiorze i w gotowych odcinkach są kwestie wykrzyczane w całości wersalikami, w plikach bez zwyczaju podpisów.
- „Linia z inną czcionką, rozmiarem i miejscem to szyld”, bo tak samo zapisuje się głos z telefonu i drugiego mówcę. Taka reguła nie zmieniała niczego w gotowych odcinkach, a w zbiorze łapała 84 linie, z czego 74 to stopki, które rozpoznaje teraz ich treść.
- „Dwa wersy od myślnika to rozmowa, także wersalikami”, bo w prawdziwych plikach ze zwyczajem podpisów wszystkie 10 takich linii to napisy z ekranu (w 3 przed myślnikiem stoi niewidoczny znak kierunku tekstu).
- „Każda przesunięta linia to szyld”, bo przesunięte bywają zwykłe kwestie, gdy mówią dwie osoby.
- Reguła piosenki dla linii w stylu dialogu po samym tekście, bo w próbie uznała za piosenkę dwie minuty zwykłej rozmowy.
- Model językowy jako sędzia, bo dawałby różne wyniki dla tego samego pliku.

## Warunki sukcesu

- Komenda pomiaru pokazuje: zgubione kwestie 0, przeczytane napisy z ekranu najwyżej 34, przeczytane linie piosenek najwyżej 406, style dobrze rozpoznane co najmniej 968 z 973. Sprawdza wykonawca.
- Lista linii, które zmieniły rolę w gotowych odcinkach, to 394 linie przyjętej propozycji i 10 linii piosenek śpiewanych w scenie. Sprawdza wykonawca.
- `tests/services/subtitles/test_regression_classifier.py` przechodzi bez obniżania progu i bez nowych wyjątków, a `tests/scripts/subtitle_quality/test_quality_split.py` pilnuje liczb z pierwszego punktu. Oba pomijają się, gdy zbioru nie ma na dysku.
- W plikach SRT na dysku żadna kwestia nie ginie. Sprawdza wykonawca.
- Przypadki brzegowe z tabeli przechodzą jako testy aplikacji.
- Właściciel słucha jednego gotowego odcinka z wieloma podpisami przed zmianą i po zmianie.

## Pomiar

Z folderu repozytorium, w którym `workspace/.quality` ma zbiór:

```bash
uv run python -m scripts.subtitle_quality split
```

Z innej kopii repozytorium dopisuje się `--quality <folder ze zbiorem>`. Rola każdej linii w dowolnych plikach ASS (`speech` czyta, `sign` może przeczytać w pauzie, `song` i `silent` nigdy):

```bash
uv run python -m scripts.subtitle_quality split <folder z plikami ASS>
```

Przed zmianą reguły i po niej zapisuje się tę listę do dwóch plików, a ich `diff` pokazuje każdą linię, która zmieniła rolę.
