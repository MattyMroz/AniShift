# 30 — automatyczny typesetting: co próbowaliśmy i czemu odłożone

**Status:** odłożone decyzją właściciela 2026-12-25. To zapis prób, nie plan. Gdy temat wróci, zacznij od sekcji „Gdyby wracać”.

Typesetting to ustawianie napisów z ekranu (szyldów, tabliczek, wiadomości w telefonie, tytułów odcinków) tak, żeby wyglądały jak część obrazu. Pytanie brzmiało: czy program zrobi to sam, bez człowieka i bez płatnego modelu.

## W skrócie

- Program umie zmierzyć miejsce, kolor, grubość i ruch liter. Nie umie ocenić, czy wynik ładnie wygląda, a o tym decyduje typesetting.
- Najlepszy efekt dało szanowanie tego, co ustawił człowiek: jego czcionki, miejsca i ramki. Te zmiany są w programie.
- Każda próba, w której program sam wybierał wygląd, odpadła. Ostatnia, najlepsza, dała w ocenie w ciemno 11 szyldów lepszych i 13 gorszych niż dziś.
- Gotowego, darmowego automatu do tego nie znaleźliśmy.

## Dlaczego to trudne

Dobry szyld wymaga pięciu trafnych odpowiedzi naraz. Jedna zła psuje całość:

1. **Co do czego:** który polski tekst należy do którego napisu na ekranie.
2. **Gdzie:** miejsce, kąt, wielkość i podział na wiersze, w granicach tabliczki.
3. **Jakim pismem:** szeryfowym, prostym, odręcznym, pędzlowym, zaokrąglonym, komiksowym; jak grubym i jak pochylonym.
4. **W jakim kolorze:** litery, obrys, poświata, rozmycie.
5. **Kiedy i jak się rusza:** pojawienie się, zanikanie, ruch kamery, perspektywa.

Do tego dochodzi zakrywanie oryginału. W pliku ASS nie da się wyciąć liter z filmu, można je tylko przykryć kolorem. Na równej powierzchni tego nie widać, na rysunku, wzorze albo zdjęciu zostaje plama.

## Co weszło do programu

[PR #209](https://github.com/MattyMroz/AniShift/pull/209), [#212](https://github.com/MattyMroz/AniShift/pull/212) i [#216](https://github.com/MattyMroz/AniShift/pull/216). Reguły trzymają [visual-quality.md](../10-quality/visual-quality.md) i [text-layout.md](../10-quality/text-layout.md).

- Szyld zachowuje czcionkę typesettera, gdy jest ona dołączona do odcinka, ma polskie litery i wyraźnie różni się rodzajem od czcionki dialogów.
- Tekst na ramce ma równe miejsce u góry i na dole, a obok powiększonej ramki nie ma białego paska.
- Szyld z kilku części (nick, nagłówek, wypowiedź) jest tłumaczony i układany osobno w każdej części.

Dowód na czcionkę: ludzie, którzy zrobili oficjalne polskie napisy, zostawili czcionkę szyldu w 417 z 436 porównanych miejsc, a dwóch niezależnych sędziów wybrało ją w 39 z 52 głosów.

## Próby po kolei

Próg przyjęcia był stały: co najmniej 8 na 10 i najwyżej jeden zepsuty szyld na 20 zmienionych. Oceny „lepiej” i „gorzej” pochodzą od modeli albo wykonawcy próby, chyba że punkt mówi inaczej.

### 1. Poprawki ramek i kolorów w gotowych szyldach (24 grudnia)

Materiał: 99 odcinków, 34 105 zdarzeń, ślepa próba na 52 parach i dwóch sędziach.

- **Zmniejszanie ramki do krótszego polskiego tekstu: odpadło.** Zero głosów za, 12 przeciw. Ludzie nie zmienili szerokości ani jednej z 62 porównanych ramek, bo tabliczka pasuje do japońskiej obok.
- **Kolor szyldu wzięty z tła kadru: odpadło.** Zysk lekki, na jasnym tle napis bladł, a kolor skakał między sąsiednimi podpisami.
- **Miękka krawędź na wszystkich szyldach: odpadło.** Na 56 losowych szyldach 8 lepiej, 30 bez różnicy, 18 gorzej. Mediana kontrastu spadła z 7,2 do 4,8.
- **Podział szyldów z gradientem na części: odpadło.** Dotyczyło dwóch szyldów, a cięło na pół tytuł jednej serii w 23 miejscach.

### 2. Czytanie ekranu przez OneOCR i dokładanie brakujących napisów (25 grudnia): 3 na 10

- **Pomysł:** OCR czyta klatkę na sekundę, model wybiera, co przetłumaczyć, a program wstawia polski napis tam, gdzie tłumacz niczego nie zrobił.
- **Wynik:** w 17 odcinkach z 17 serii obejrzano 412 ekranów z japońskim. 207 było już po polsku, 126 zbędnych, 36 zrozumiałych bez tłumaczenia, 34 to błędy OCR. Potrzebnych i bez polskiego było 9.
- **Jakość 16 wstawionych:** 4 dobre, 9 znośnych, 3 złe.
- **Koszt:** 2 do 3,5 minuty na odcinek.
- **Dlaczego odpadło:** prawie nie ma czego dokładać. Do tego model przy tej samej klatce i temperaturze 0 wybierał za każdym razem trochę inne teksty: zgodził się w 24 z 44.

### 3. Wzory zrobione ręcznie: 9 do 10 na 10

- **Pomysł:** sprawdzić, jak dobrze może to wyglądać, gdy człowiek wybierze miejsce, wielkość i wiersze, a program zmierzy kolor, tło i ostrość.
- **Wynik:** 14 szyldów z 8 serii. Napis w miejscu japońskiego: 10 dobrych na 12 prób. Napis obok, w stylu obrazu: 11 dobrych na 20. Tabliczka narysowana od nowa na wzór japońskiej: najładniejsza, ale to jeden wzór na jedną serię.
- **Ten sam pomysł bez człowieka:** na 149 losowych szyldach program odważył się na 26. Lepiej 12, bez różnicy 3, gorzej 11.
- **Wniosek:** technika rysowania jest dobra. Zawodzą decyzje.

### 4. Łączenie napisów po treści (model tłumaczy oba teksty i porównuje): 6 na 10

- **Pomysł:** darmowy model dostaje klatkę z ponumerowanymi odczytami i listę polskich napisów i mówi, co jest czym.
- **Wynik łączenia:** 132 trafne pary na 136. Działa pod jednym warunkiem: model musi najpierw przetłumaczyć każdy japoński tekst, a dopiero potem porównać. Bez tego kroku łączył z dużą pewnością także napisy z innej serii: odrzucił tylko 9 z 23 pułapek, a z tym krokiem 23 z 23.
- **Wynik wyglądu:** na tych samych 149 szyldach zmienił 16. Lepiej 11, bez różnicy 2, gorzej 3.
- **Dlaczego odpadło:** zmienia mało, zwykle jeden albo dwa szyldy na odcinek, a kosztuje do 4 minut.

### 5. Szyldy z innej ścieżki napisów w tym samym pliku: 6 na 10

- **Pomysł:** gdy polska ścieżka ma tylko podpisy na dole, wziąć położenie i styl szyldów z angielskiej.
- **Wynik:** w części kontrolnej (163 szyldy, 10 odcinków) 94 lepiej, 43 bez różnicy, 26 gorzej. Po dodatkowych regułach, na 62 szyldach: 31 lepiej, 28 bez różnicy, 3 gorzej.
- **Dlaczego odpadło:** 93% wstawionych szyldów to jedna seria. Na 109 odcinków zyskiwało 8, z dwóch serii.
- **Kiedy wrócić:** gdy trafi się druga seria, w której angielska ścieżka ma co najmniej 5 szyldów z miejscem na ekranie więcej niż polska. To najtańszy pomysł z całej listy i nie potrzebuje OCR.

### 6. Trzy sposoby po kolei: w miejscu, na tabliczce, obok

- **Pomysł:** gdy liter nie da się zakryć, postawić równą tabliczkę albo napis tuż obok japońskiego.
- **Wynik:** program zmieniał jeden napis na trzy (134 z 395), z tego 89 „obok”.
- **Dlaczego odpadło:** właściciel obejrzał osiem par i uznał, że nie wygląda to zachęcająco. Napis obok wygląda jak naklejka doklejona do obrazu.

### 7. Tylko w miejscu oryginału, z dobranym pismem: ostatnia i najlepsza wersja

- **Pomysł:** zakrywać tylko równe powierzchnie, a z obrazu zmierzyć kolor, grubość i rodzaj pisma.
- **Strojenie:** 30 odcinków z 11 serii. Zmienione 107 z 507 napisów, około trzech na odcinek. Kolor wyraźnie inny niż na ekranie miał w końcu 1 szyld.
- **Sprawdzian na nowych seriach, jedno uruchomienie na zamrożonym programie:** 26 odcinków, 11 serii, 166 napisów, zmienione 24, w pięciu seriach żaden.
- **Ocena w ciemno, sędzia nie wiedział, co jest nowe:** 11 lepszych, 13 gorszych. Próg to było co najmniej 20 lepszych i najwyżej jeden gorszy. Dziewięć z gorszych to ta sama plansza zapowiedzi, ale liczona raz też nie ratuje wyniku: 11 do 5.
- **Najczęstsze wady:** pismo niepasujące do oryginału (cienkie, książkowe albo odręczne na oficjalnej planszy), za ciasne wiersze, skasowane kolorowe logo serii, plamy i resztki liter, napis w miejscu innego zdania.
- **Najczęstsze powody odmowy:** krawędź albo wzór pod literami (41), litery wychodzą poza równą powierzchnię (26), obraz się rusza (21).

### 8. Szyldy po angielsku na ekranie

- **Pytanie właściciela:** tekst na ekranie bywa też angielski, nie tylko japoński.
- **Wynik:** w 82 odcinkach jest 8 polskich napisów, którym na ekranie odpowiada tekst łacińskimi literami. Program rozpoznał 7, nie wstawił żadnego: polskie słowo jest 2 do 2,5 raza dłuższe, pod literami jest rysunek albo szyld pojawia się później niż napis.
- **Uboczny wniosek:** dopisanie angielskich wierszy do wspólnego zapytania psuło japońskie pary (42 stracone z 1088). O angielskie trzeba pytać osobno.
- Reszta angielskiego na ekranie to nazwy marek, nicki i nazwiska. Mają zostać.

### 9. Plansze z tytułem odcinka na wzór fansuberów

- **Pomysł:** nie zakrywać niczego. Numer odcinka nad japońskim tytułem, polski tytuł tuż pod nim, cienkim pismem w kolorze oryginału. Tak robi grupa Shisha.
- **Wynik:** OneOCR znalazł tytuł na wszystkich 8 planszach serii porównawczej, a układ wyszedł prawie taki sam jak u Shishy. Taka plansza jest w około 69 ze 109 odcinków, a w około 60 z sześciu serii układ coś zmienia.
- **Dlaczego odpadło:** właściciel porównał obrazy i wolał dzisiejsze. Ktoś włożył już pracę w ustawienie tych plansz i to widać.
- **Co z tego zostało:** numer odcinka na ekranie ma być cyfrą, a słowem tylko dla lektora.

### 10. Efekty do piosenek w openingach i endingach

- **Pomysł:** animowane litery w rytm śpiewu, trzy style (fajerwerki, kryształ, kwiaty), kolory z obrazu, tekst i czasy sylab z bazy Karaoke Mugen, poetycki przekład osobnym poleceniem.
- **Wynik:** technicznie działa. Klatka 1080p rysuje się w 2 do 4,5 ms, cała piosenka to 14 do 18 tys. zdarzeń i 4,5 do 6,3 MB. Sędzia widzący nieruchome klatki stawiał je wyżej niż wzorce fansuberów.
- **Ocena właściciela na filmie:** za duże, brzydkie, za dużo efektów, niedopasowane do obrazu. Same efekty ładne, kolory do dopracowania.
- **Wniosek:** ocena modelu na nieruchomych klatkach nie przewidziała oceny człowieka na filmie.
- **Stan:** kod czeka na gałęzi `feat/opening-songs`. Baza ma tekst do około 73% openingów i endingów z biblioteki.

## Jak robią to ludzie

Policzone na 543 plikach i 10 792 szyldach grupy Shisha:

- 948 różnych krojów, często japońskich z dorobionymi polskimi literami. Najwięcej szeryfowych, potem prostych i odręcznych.
- 68% szyldów ma własny kolor, 61% nie ma obrysu, 85% jest lekko rozmyte (zwykle o 1 piksel), cień ma 6%.
- 27% jest obróconych, 7% ma perspektywę, 26% maskę.
- 90% szyldów to jeden wiersz.
- Pismo pionowe obracają o 90 stopni w mniej niż 1% szyldów. Zwykle piszą poziomo obok albo na dole.
- W serii, którą porównaliśmy klatka po klatce, nie zakrywali japońskiego ani razu, używali dwóch krojów i zawsze białych liter. Tłumaczą krócej, więc tekst łatwiej się mieści.

## Co umiemy zmierzyć

Te części działają i można ich użyć ponownie:

- **Miejsce i kąt:** OneOCR oddaje cztery rogi każdego wiersza i słowa. Widzi japoński w 88% chwil, w których tłumacz postawił szyld.
- **Równa powierzchnia pod literami:** rozlewanie od brzegu tekstu po podobnych pikselach. Gradient przechodzi, krawędź zatrzymuje. Litery są dziurami.
- **Kolor liter i obrysu:** osiem barw wycinka, wygrywa ta, która tworzy zwarte kreski i odcina się od tła. Mylił się, gdy oryginał ledwie widać.
- **Rodzaj pisma:** ten sam tekst narysowany zwykłym gotykiem jest miarką, a mierzy się kontrast kresek, krzywiznę, końce i zmienność. Sam pomiar trafiał w 37 z 49 pewnych przypadków, słowo od modelu w 36 z 55, a zgoda obu w 23 z 25. Zgoda zdarza się przy 45% szyldów.
- **Ruch:** równy przesuw szyldu z kadrem da się oddać `\move`. Z 86 szyldów uznanych za ruchome nieruchomych było 16, głównie powoli rozjaśnianych albo drżących o 1 do 3 pikseli.
- **Czas:** polski napis może pojawić się, rozjaśnić i zniknąć razem z oryginałem, co do klatki.

## Pułapki

- Plik ASS z nagłówkiem `YCbCr Matrix: TV.601` ma w mpv lekko inny odcień. Kolor zakrycia trzeba przeliczyć w drugą stronę, inaczej widać łatę.
- Perspektywa przez `\frx` i `\fry` wygląda inaczej zależnie od rozdzielczości filmu. Pewniejszy jest rysunek z obrysów czcionki.
- Znak obok tekstu (strzałka, krzyżyk, wielokropek) łatwo zakryć razem z literami.
- Gdy szyld i tytuł mają podobną liczbę znaków, wielkość bierze się z niewłaściwego wiersza.
- Segoe Print, Georgia, Palatino i Comic Sans są z Windows albo Office i nie wolno ich dołączać do programu. Kandydaci na darmowe zamienniki: Gentium Book Plus, Patrick Hand, Kalam, Comic Neue, Baloo 2. Nie sprawdzone.
- Ocena z nieruchomej klatki nie wykryje migania, spóźnienia ani łaty przy ruchu kamery.
- Pokazywanie właścicielowi wybranych, udanych przykładów zawyża obraz. Zawsze dołącz pomyłki i liczbę szyldów, których program nie ruszył.
- Próg zmieniony po obejrzeniu wyniku niczego nie dowodzi. Ustal go przed uruchomieniem.

## Gotowe narzędzia

Stan na 25 grudnia 2026, na podstawie opisów i kodu, bez uruchamiania:

- [anime-typeset](https://github.com/sh1guchi/anime-typeset) (MIT): najbliżej celu. Zakrywa tłem odtworzonym z filmu, śledzi ruch, mierzy kreski, oddaje ASS. Decyzje na każdym szyldzie podejmuje płatny agent, projekt ma kilka dni historii.
- [YuzuMarker.FontDetection](https://github.com/JeffersonQin/YuzuMarker.FontDetection) (MIT): zgaduje japońską czcionkę z obrazu, około 49% trafności na danych autora.
- [arch1t3cht-Aegisub-Scripts](https://github.com/TypesettingTools/arch1t3cht-Aegisub-Scripts) (MIT) i [Aegisub-Motion](https://github.com/TypesettingTools/Aegisub-Motion): matematyka perspektywy i ruchu, ale do pracy ręcznej w Aegisubie.
- [manga-image-translator](https://github.com/zyddnys/manga-image-translator) i [BallonsTranslator](https://github.com/dmMaze/BallonsTranslator) (GPL-3.0): to samo zadanie na nieruchomych stronach mangi, bez wideo i ASS.
- [Subtitle Edit](https://github.com/SubtitleEdit/subtitleedit) (MIT): do szyldów ma tylko narzędzia ręczne.

## Czemu nie wyszło

1. **Większość pracy jest już zrobiona.** Oficjalne wydania tłumaczą prawie każdy ważny ekran, więc program porównuje się z dobrą robotą człowieka, a nie z pustym miejscem.
2. **Łatwych miejsc jest mało.** Równe tło, brak ruchu i tekst, który się mieści, trafiają się naraz w jednym szyldzie na pięć do siedmiu.
3. **Błąd kosztuje więcej, niż daje zysk.** Dobrze wstawionego szyldu widz nie zauważa, a plamę albo złe pismo widzi od razu.
4. **Pomiar nie zastępuje oka.** Program trafia w grubość i kolor, ale nie w charakter pisma i nie wie, że logo serii ma zostać.

## Gdyby wracać

Warunek powrotu: słowo właściciela oraz jedno z dwojga, seria bez zrobionych szyldów albo model, który tanio ogląda gotowy obraz i poprawia sam siebie.

1. **Najpierw próba nr 5** na nowej serii: bez OCR, szyldy z innej ścieżki pliku, przekład silnikiem właściciela.
2. **Potem pętla z oceną obrazu:** program wstawia szyld, model ogląda klatkę przed i po i odrzuca gorsze. Tego nie próbowaliśmy. Ostatnia próba odrzucała tylko na podstawie pomiarów.
3. **Zakres na start:** tabliczki, dymki, okna czatu i telefon na równym tle, z wyłączeniem logo serii i ozdobnych plansz.
4. **Pismo:** domyślnie proste. Inne tylko wtedy, gdy pomiar i model się zgadzają.
5. **Ocena:** nowe serie, próg ustalony wcześniej, ocena w ciemno na krótkich filmach, a nie na klatkach, i dopiero potem właściciel.

## Gdzie leżą materiały

Materiały mają cudze teksty, klatki i czcionki, więc nie są w repozytorium. Leżą na komputerze właściciela w `workspace/.quality/typesetting/` (ignorowane przez gita): raport, skrypty, wyniki i obrazy każdej próby. Spis jest w tamtejszym `README.md`.
