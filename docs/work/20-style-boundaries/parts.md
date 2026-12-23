# Szyldy z wielu części

Stan: w toku. Uzupełnia [specification.md](specification.md); zasadę przyjął właściciel 2026-12-23.

## Cel

Szyld, który w źródle ma kilka części w różnych stylach (nagłówek, nick, wypowiedź, podpis), po tłumaczeniu ma te same części, w tej samej kolejności i każdą w swoim stylu. Nick nigdy nie skleja się z wypowiedzią, a kolor nigdy nie stoi na przypadkowym słowie.

## Powód

Program wysyła cały szyld jako jeden ciąg i umie oznaczyć w nim najwyżej dwa zakresy stylu (`_MAX_MARKED_BOUNDARIES` w `text.py`). Szyld z większą liczbą zmian traci znaczniki, a style trafiają na słowa według pozycji. Przykład: „The World's Strongest Witch” S01E12, 19:02 (wątek z forum) i 1:25 (plakat).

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
- **C7.** Kolejność i liczba części są takie jak w źródle. Gdy model zgubi, sklei albo doda część, program to wykrywa, a wynik i powód stoją w logu i w podsumowaniu układu; nigdy nie zgaduje koloru po pozycji w szyldzie wieloczęściowym.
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

## Warunki przyjęcia

- [ ] Wątek z forum i plakat mają po tłumaczeniu części w stylach ze źródła, bez sklejeń.
- [ ] Każdy szyld wieloczęściowy z prawdziwych odcinków właściciela jest na obrazie: oryginał, dziś, po poprawce.
- [ ] Wszystkie inne linie korpusu wychodzą identycznie jak przed zmianą.
- [ ] Próba na prawdziwym modelu przez darmowe Gemini, nie przez OpenRouter.
- [ ] Niezależna recenzja bez poważnych uwag.
