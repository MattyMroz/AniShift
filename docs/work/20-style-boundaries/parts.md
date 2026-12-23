# Szyldy z wielu części

Stan: kod gotowy na gałęzi `fix/sign-parts`, czeka na recenzję i ocenę właściciela na obrazach. Uzupełnia [specification.md](specification.md); zasadę przyjął właściciel 2026-12-23.

## Cel

Szyld, który w źródle ma kilka części w różnych stylach (nagłówek, nick, wypowiedź, podpis), po tłumaczeniu ma te same części, w tej samej kolejności i każdą w swoim stylu. Nick nigdy nie skleja się z wypowiedzią, a kolor nigdy nie stoi na przypadkowym słowie.

## Powód

Przed zmianą program wysyłał cały szyld jako jeden ciąg i umiał oznaczyć w nim najwyżej dwa zakresy stylu (`_MAX_MARKED_BOUNDARIES` w `text.py`). Szyld z większą liczbą zmian tracił znaczniki, a style trafiały na słowa według pozycji. Przykład: „The World's Strongest Witch” S01E12, 19:02 (wątek z forum) i 1:25 (plakat).

## Nazwy

- **Część**: kolejne linie źródła (`\N`), które razem niosą jedną treść i jeden styl początku linii.
- **Szyld wieloczęściowy**: szyld, który ma co najmniej dwie części według zasad niżej.

## Zasady

- **C1.** Nowa część zaczyna się na początku linii źródła, gdy ta linia wygląda inaczej niż koniec poprzedniej (kolor, rozmiar, grubość, kursywa, krój) i nie dokańcza poprzedniego zdania.
- **C2.** Zmiana stylu na początku linii **nie zawsze** zaczyna nową część. Zdanie, które biegnie dalej przez złamanie linii, zostaje jedną częścią, a jego wyróżnione słowa idą dotychczasowymi znacznikami. O tym, czy zdanie biegnie dalej, decyduje kilka sygnałów naraz (zakończenie poprzedniej linii, wielka litera, pusta linia między nimi, zmiana całej linii albo tylko jej początku), ważonych jako mało, średnio, dużo, bez jednego ostrego progu.
- **C3.** Pusta linia źródła rozdziela części także przy tym samym stylu i zostaje na swoim miejscu.
- **C4.** Kolejne linie tego samego stylu to jedna część: tłumaczy się je razem i łamie od nowa. Linie, które w źródle są osobnymi krótkimi pozycjami listy (menu, spis nazw), zostają osobnymi liniami.
- **C5.** Każda część jest tłumaczona osobno, a tłumacz widzi cały szyld, więc odmiana i nazwy zgadzają się między częściami.
- **C6.** Część zachowuje swoje tagi z początku linii. Wyróżnione słowo w środku części idzie dotychczasowymi znacznikami, w granicach jednej części.
- **C7.** Kolejność i liczba części są takie jak w źródle, a koloru nie zgaduje się po pozycji. Program wykrywa trzy rzeczy: brak rekordu części i przekład z samych znaczników (pyta model ponownie), część bez widocznego tekstu (zostawia jej tekst źródłowy) i inną liczbę części (cały tekst dostaje styl pierwszej). W dwóch ostatnich `sign_parts_lost` rośnie o liczbę części bez własnego przekładu (przy innej liczbie części o wszystkie) i powstaje wpis w logu. Nie wykrywa treści przesuniętej przez model z jednej części do sąsiedniej, gdy obie mają tekst.
- **C8.** Gdy tekst nie mieści się w ramce albo ekranie, cały szyld zmniejsza się równo i zachowuje proporcje rozmiarów części.
- **C9.** Dialogi, tytuły z literami w różnych kolorach (gradient), karaoke, rysunki i szyldy jednoczęściowe zostają bajt w bajt jak dziś.
- **C10.** Lektor czyta to, co dziś; podział na części nie zmienia wyboru ani kolejności czytania.

## Przykład

```text
Konoha discussion thread          niebieski     → część 1
Posts (1,032)                     szary         → część 2
(pusta linia)
Her detective outfit, ... smile...  szary       → część 3, trzy linie razem
Everything about her is ...
Konoha is so precious...
Anon Knight                       zielony       → część 4
Calling her smug expression ...   szary         → część 5, trzy linie razem
Anon Night                        zielony       → część 6
Exactly. The gap is amazing. ...  szary         → część 7
Anon Hurrah                       zielony       → część 8
```

## Jak to działa

- Podział liczy `sign_parts` w `anishift/services/subtitles/parts.py`.
- Każda część jest osobnym, kolejnym rekordem `[N]` dla modelu, a nie kawałkiem jednego rekordu z podziałami wierszy. Kontrakt numerów wykrywa zgubiony rekord i prosi o niego ponownie, a Google i DeepL dostają ten sam podział. Części jednego szyldu idą zawsze w jednym zapytaniu, także gdy ustawiony jest limit linii (`translation_batch_size`): paczka kończy się przed szyldem, a szyld dłuższy od limitu idzie w całości. Wyjątek: odpowiedź, która przekroczyła limit długości modelu, choć zapytanie miało sam szyld, dzieli go na pół. Prompt mówi jednym zdaniem i jednym przykładem, że sąsiednie rekordy mogą być jednym szyldem.
- Część powtarza się tylko razem z całym szyldem (`DisplayedLine.identity`), bo ta sama rola nad dwoma imionami ma dwa przekłady. Szyldy jednoczęściowe i dialog łączą się jak przedtem.
- Przekład szyldu wraca jako części rozdzielone znakiem nowej linii. Gdy liczba części się nie zgadza, cały tekst dostaje styl pierwszej części, log ostrzega, a podsumowanie układu liczy `sign_parts_lost`. Szyldy złożone z części liczy `signs_in_parts`.
- Każda część układa się osobno przy jednej wspólnej skali. Jej wiersz może być tak szeroki jak najszerszy wiersz szyldu.
- W szyldach z wielu części zastępuje to wymagania W8, W9 i W13 ze specyfikacji. Obowiązują one dalej w szyldach, w których zdanie biegnie przez zmianę stylu.

### Sygnały z C2 i C4

| Sygnał | Za osobną częścią | Za jednym zdaniem |
| --- | --- | --- |
| pusta linia | zawsze | |
| punktor, myślnik albo numer na początku | prawie rozstrzyga | |
| etykieta z dwukropkiem na początku | dużo | |
| inny styl na całej linii | średnio | |
| koniec poprzedniej linii na `.` `!` `?` `:` przy innym stylu | średnio | |
| ten sam styl, a następne słowo zmieściłoby się w najszerszym wierszu (autor złamał celowo) | do średnio | |
| wielka litera na początku zwykłego zdania | mało | |
| ten sam styl, a linia z wielką literą nie ma wcięcia, które mają inne linie bloku | dużo | |
| przecinek, łącznik, `'s` albo słowo, którym zdanie się nie kończy (`the`, `of`, `and`) | | prawie rozstrzyga |
| słowo, którym zdanie może się kończyć (`in`, `to`, `with`), pisane małą literą | | średnio |
| mała litera na początku | | przy innym stylu mało albo średnio, przy tym samym dużo |
| ten sam styl po linii zakończonej na `that` | | prawie rozstrzyga |
| wyróżniony tylko początek linii | | średnio |
| ten sam styl po zakończonym zdaniu (akapit) | | prawie rozstrzyga |
| następne słowo nie zmieściłoby się (wiersz zawinęła szerokość) | | mało, a w akapicie do średnio |

Wielkość liter waży mniej, gdy cały blok jest pisany tak samo: same małe litery, wersaliki albo tytuł z wielkich liter. Szerokość ma stopień od 85% do 100% najszerszego wiersza i jest uśredniona po bloku, więc jeden pełny wiersz w liście jeszcze niczego nie przesądza.

Przy remisie wygrywa osobna część: sklejenie gubi granicę dwóch treści, a nazwa w dwóch częściach tylko trzyma kolejność słów.

## Przypadki brzegowe z korpusu

Materiał: 103 angielskie ścieżki z `workspace/ready` i 183 pliki z `workspace/.quality/dataset_ass`. Szyldów wieloczęściowych jest 310, w tym 217 w odcinkach właściciela (powtórzony szyld liczony raz na plik).

| Przypadek | Wynik | Dlaczego |
| --- | --- | --- |
| wypowiedź małą literą pod nickiem w innym kolorze | dwie części | zmiana całej linii waży tyle co mała litera, a remis rozdziela |
| linia kończy się przecinkiem, następna ma inny kolor | jedna część, jak dotąd | zdanie biegnie dalej |
| tytuł złamany po „a”, „of”, „and”, „with” w różnych rozmiarach | jedna część | słowo łączące na końcu linii |
| nazwa z dwóch słów, każde w innym kolorze | dwie części | nic w tekście nie mówi, że to jedna nazwa; kolejność słów zostaje angielska |
| jedno zdanie przecięte pustymi liniami (napis nad i pod oryginałem) | dwie części według C3 | model tłumaczy sąsiednie rekordy razem, a oba wiersze zostają na swoich miejscach; próba dała dobry wynik |
| etykieta w kolorze i treść, linia po linii | każda linia osobno | linie zbudowane tak samo to pozycje listy |
| akapit złamany przed wielką literą w środku zdania | jedna część | poprzednia linia wypełnia szerokość akapitu |
| krótka lista w jednym stylu pod nagłówkiem | każda pozycja osobno | C4 |
| wcięcie twardymi spacjami na początku części | wcięcie zostaje | C6 |
| ten sam szyld najpierw w jednym stylu, potem z podświetlonym słowem | oba zdarzenia mają te same wiersze | serię tego samego tekstu układa się raz |
| pogrubiony numer i zwykły tekst w jednej linii | jeden wiersz | zmiana stylu wewnątrz linii nie wymusza podziału |
| szyld wieloczęściowy, w którym jedno słowo ma litery w różnych kolorach | jak dotąd, sklejony | C9 zostawia gradienty bez zmian; w korpusie są 2 takie szyldy |
| lista w jednym stylu bez nagłówka | jak dotąd | szyld jednoczęściowy (C9) |
| trzy krótkie wiadomości małą literą pod nagłówkiem | każda osobno | mała litera nic nie mówi, gdy cały blok jest nią pisany |
| zdanie wersalikami złamane szerokością i zakończone kropką | jedna część | następne słowa się nie mieściły, a kropka stoi dopiero na końcu |
| lista haseł w akapicie, dalsze wiersze hasła wcięte | każde hasło osobno | autor sam oznaczył wcięciem, co jest ciągiem dalszym |
| podpis w innym kolorze pod „I know that” | dwie części | `that` łączy tylko wiersze w jednym stylu |

### Czego nie da się rozstrzygnąć bez psucia innych

- **Nazwa z pojedynczych słów w osobnych wierszach** (`164`, 17:05): wygląda tak samo jak lista jednowyrazowych pozycji. Wychodzą osobne części.
- **Tytuł z wielkich liter złamany szerokością, bez kropki na końcu**: wygląda tak samo jak dwa stanowiska jedno pod drugim (`042`, 12:06). Wychodzą osobne części.
- **Tytuł z wyróżnionym ostatnim słowem wiersza** (`198`, 11:09): wygląda tak samo jak nick z szarym czasem i wypowiedź pod nim (`071`, 11:22). Wychodzą osobne części.
- **Zdanie, w którym osobny wiersz to jedno wyróżnione słowo w nawiasie** (`160`, 4:18): słowo zostaje przy zdaniu, a wiersz po nim jest osobno, tak jak wypowiedź pod jednowyrazowym nickiem.
- **Lista haseł w akapicie w jednym stylu, bez wcięć**: nowe hasło po kropce wygląda tak samo jak następne zdanie wypowiedzi z przykładu wyżej. Zostaje jednym akapitem; treść nie ginie, bo zdania mają kropki.

## Do decyzji właściciela

- **C8 i dawne uzgodnienie z 20.10.** Szyld z pustymi liniami zmniejszał dotąd tylko szerokość, żeby bloki nie zmieniały miejsca. Teraz zmniejsza się w obu osiach, jak mówi C8, więc dolne bloki mogą się minimalnie przesunąć.
- **C9 i gradient w szyldzie wieloczęściowym.** Propozycja: dzielić taki szyld na części, a litery gradientu rozkładać tylko wewnątrz jego części.

## Wyniki

- **Korpus.** Ta sama podstawiona odpowiedź modelu przed zmianą i po niej, 286 plików, 125 164 zdarzenia: 345 zdarzeń to szyldy wieloczęściowe, żaden nie zgubił części. Poza nimi zmieniło się 19 zdarzeń: 13 rysunków, czyli teł rosnących razem z tekstem szyldu, i 6 szyldów pokazanych obok wieloczęściowego. Z tych 6 dwa odzyskały pełny rozmiar, a cztery zmniejszyły się razem z sąsiadem w tym samym stylu (dwa o 1 punkt procentowy). Reszta jest bajt w bajt taka sama.
- **Prawdziwy model.** Bezpośrednie Gemini, 217 szyldów wieloczęściowych z 46 odcinków z sąsiednimi liniami: żadna część nie zginęła i żaden znacznik nie odpadł. Po recenzji powtórzono próbę na 5 odcinkach z wątkiem, plakatem, dedykacjami, plakietkami i zmienionym podziałem.
- **Podział a jakość przekładu.** Ten sam szyld wysłany w całości i w częściach do `gemini-3.5-flash-lite`: podtytuł serialu zostawał po angielsku w 13 z 15 prób w częściach, a w całości w 4 z 15; po dodaniu przykładu do promptu w 6 z 15. Sam tytuł zostaje po angielsku albo jest zmyślony w obu wariantach. Rola nad kobiecym imieniem ma rodzaj żeński w 6 z 6 prób w obu wariantach dla „służącej”, a w 0 z 6 w obu dla „rycerza”.
- **Obrazy.** Oryginał, dziś i po poprawce dla każdego takiego szyldu powstały poza repozytorium, bo to cudze kadry.

## Warunki przyjęcia

- [x] Wątek z forum i plakat mają po tłumaczeniu części w stylach ze źródła, bez sklejeń.
- [x] Każdy szyld wieloczęściowy z prawdziwych odcinków właściciela jest na obrazie: oryginał, dziś, po poprawce.
- [x] Wszystkie inne linie korpusu wychodzą identycznie jak przed zmianą (wyjątek: sąsiednie szyldy z sekcji „Wyniki”).
- [x] Próba na prawdziwym modelu przez darmowe Gemini, nie przez OpenRouter.
- [x] Nowa instrukcja dla modelu nie pogarsza zwykłych dialogów: dwa całe odcinki starą i nową instrukcją, każda dwa razy, `gemini-3.5-flash`. Różnice między instrukcjami są takie same jak między dwiema próbami tej samej instrukcji, a zgubionych znaczników, pustych linii i obcych rodzajów nie przybyło.
- [x] Niezależna recenzja bez poważnych uwag, trzy rundy.
