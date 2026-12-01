---
kind: review
status: done
updated: 2026-12-01
---

# Przegląd krytyczny, runda 1

Recenzent: niezależny agent Opus z samym kontraktem właściciela i dokumentami, bez uzasadnień autora. Werdykt
pierwszej wersji: FAIL (algorytm w dwóch ścieżkach nadpisywał zmiany właściciela, `config/lists/` poza `.gitignore`,
D-02 i D-03 postawione nieuczciwie). Autor sprawdził w źródle znaleziska 1, 3, 4, 8 i 13 (`git check-ignore`,
`automation.py` `_receipt` i `_SLOW_KINDS`, `http_requests.py` rozstaw AniList, introspekcja
`UserOptions.disabledListActivity`) przed poprawkami.

| Nr | Waga | Znalezisko | Rozstrzygnięcie |
|---|---|---|---|
| 1 | krytyczne | jedna baza `synced` przy dwóch kolejkach cofa zmiany, gdy AniList jest wstrzymany albo wyłączony | przyjęte: stan znany osobno dla każdego serwisu, aktualizowany tylko z pełnego odczytu tego serwisu albo jego potwierdzenia; serwis nieaktywny nie jest źródłem zmian; ponowne włączenie przez tryb lustra (spec: model danych, W-11a, W-37; plan: algorytm, krok 9) |
| 2 | krytyczne | pierwsza synchronizacja przywraca na MAL usunięte wpisy i nadpisuje nowsze wartości AniList | przyjęte: pierwsza synchronizacja tylko MAL → AniList, zero zapisów na MAL; nowsze na AniList i tylko na AniList trafiają do rozbieżności (W-9, W-10); kopia MAL przez eksport przed pierwszym zapisem z AniShift (plan, etap 3) |
| 3 | krytyczne | `config/lists/` nie jest w `.gitignore`, repozytorium publiczne | przyjęte: wpis w `.gitignore` i `git check-ignore` w etapie 1 (S-1, plan). Nieścisłość root `AGENTS.md` („config/ … gitignored”) zgłoszona poza tym workstreamem |
| 4 | poważne | każdy zapis listy na AniList tworzy publiczną aktywność | przyjęte: nowa decyzja D-06 (aktywność i skala ocen), próba zapisu w etapie 0 na tytule spoza listy, po wyłączeniu aktywności |
| 5 | poważne | korekta licznika D-03 za późno i za wąsko, bez kosztu zmiany zwyczaju | przyjęte: D-03 przed pierwszym zapisem na MAL, skrypt na początku etapu 3, zakres oglądam/wstrzymane/porzucone, koszt zwyczaju i argument „za wczesne ukończenie” w D-03 |
| 6 | poważne | D-02 zaniża ryzyko (dane mediów, IP, konto) | przyjęte: D-02 opisuje pełny zasięg; dane wiersza, okładki i statystyki Listy z MAL, więc AniList służy tylko do zapisu listy; rekomendacja warunkowa „A, jeśli akceptujesz najgorszy skutek; inaczej B” |
| 7 | poważne | kolejka wysyłana bez sprawdzenia nadpisuje nowszą zmianę z telefonu | przyjęte: odświeżenie najpierw czyta, pozycja, która przeczekała odświeżenie, przechodzi przez D-04; postęp nie spada po cichu (W-32, W-32b, plan: krok 2) |
| 8 | poważne | brak trwałych receipt, błędny wzorzec `_SUBSCRIPTION_KINDS` | przyjęte: receipt list w stanie list, zapisywane razem ze skutkiem; wzorzec przekazania `_SLOW_KINDS` i udział w `_drained` |
| 9 | poważne | stan list w kilku plikach zapisywanych osobno | przyjęte: jeden `state.json` (kolejka, receipt, stan znany, powiązania); osobno tylko odtwarzalne `rows.json` i `tokens.bin` |
| 10 | poważne | niepełny odczyt wygląda jak usunięcie | przyjęte: W-32a, stronicowanie do końca, deduplikacja, odczyt z błędem odrzucony w całości |
| 11 | poważne | klucz wpisu zmienia się po dopisaniu `idMal` | przyjęte: stały klucz `mal:`/`al:`, jawne połączenie; W-28 mówi, co dzieje się bez `idMal` |
| 12 | poważne | W-38 nie mówi, który numer odcinka | przyjęte: numer w obrębie wpisu AniList, zestaw bez niego nie dostaje akcji; ustalenie źródła na początku etapu 5 |
| 13 | poważne | `RequestControl` nie ma budżetu ani priorytetu; aliasy nie pomagają; zły szacunek czasu | przyjęte: budżet minutowy z priorytetem katalogu i przerwa po 403 MAL jako nowy mechanizm etapu 1 z testem; szacunki poprawione (T-2, Q-3); aliasy tylko jako pomiar |
| 14 | poważne | brak dodawania mangi, obniżone priorytety, statystyki tytułu z AniList zamiast MAL | przyjęte: wyszukiwarka MAL w Liście dla anime, mangi i manhwy (W-28, W-51 M), W-47 i W-48 M, statystyki tytułu z MAL (W-49) |
| 15 | poważne | Ctrl+Z po usunięciu gubi pola niezarządzane | przyjęte: usunięcie czeka do końca sesji panelu, Ctrl+Z je anuluje, pytanie mówi, co przepadnie (W-27) |
| 16 | drobne | S-5 przeczy `anilist_token(token)`; redakcja Client ID, kodu, weryfikatora | przyjęte: S-5 przepisane, S-6 |
| 17 | drobne | I-6 przeczy odświeżeniu przy starcie i ponowieniom w tle | przyjęte: wszystko tylko przy podłączonym panelu (I-6, W-21) |
| 18 | drobne | `localhost` może iść na `::1` | przyjęte: S-3 i etap 0 (najpierw `127.0.0.1`, inaczej nasłuch na obu) |
| 19 | drobne | O-1 uzasadnione czasami kodowania z innego rozmiaru | przyjęte: O-1 podaje jeden slot obrazu i rozmiar komórki |
| 20 | drobne | sprzątanie okładek kasowałoby okładki Listy | przyjęte: okładki MAL pod własną nazwą, zbiór chroniony podaje `ListOwner` |
| 21 | drobne | drzewo pomija `cli/watch.py`, `bootstrap.py`, `.gitignore` | przyjęte: drzewo i kontekst etapu 1 uzupełnione |
| 22 | drobne | 13 decyzji to za dużo dla właściciela | przyjęte: D-01–D-09 dla właściciela, T-1–T-4 przyjęte domyślnie |
| 23 | drobne | W-42 bez projektu przejścia do szkicu | przyjęte: przejście do zakładki Anime i parametr pierwszego odcinka w `_open_draft` (W-42, etap 5) |
| 24 | drobne | W-7 nie mówi o kolejce po zmianie konta; konto zapisane dwa razy | przyjęte: W-7 z liczbą traconych pozycji; konto raz w `state.json` |
| 25 | drobne | W-25 niejednoznaczne, „średnia którego serwisu”, brak pliku przeglądu | przyjęte: W-25 i W-15 poprawione; ten plik |

## Runda 2

Ten sam recenzent, tylko poprawki z rundy 1 (commit `cb0be8e1`). Werdykt: FAIL dla algorytmu w planie. Zamknięte w
całości znaleziska rundy 1: 3, 8–14, 16, 19, 21–25; częściowo: 1, 2, 5, 6, 7, 15, 17, 20 (przez N1–N14 niżej). Starych
identyfikatorów (D-10–D-13, `synced`, `list_restore`) nie było. Plik stanu list nazywa się teraz `lists.json`, nie
`state.json`, jak w tabeli rundy 1 (N10).

| Nr | Waga | Znalezisko | Rozstrzygnięcie |
|---|---|---|---|
| N1 | krytyczne | D-04 rozstrzygane osobno dla każdego serwisu: zmiana offline wysłana do AniList mimo nowszej zmiany na MAL zostawia trwałą, cichą rozbieżność; zmiana w MAL przy pozycji tylko dla AniList nie pasuje do żadnego kroku | przyjęte: D-04 dla całego wpisu (kandydaci to wszystkie pozycje kolejki i wszystkie zmiany w serwisach), wygrany idzie do obu, przegrane znikają ze wszystkich kolejek (plan: tryb bieżący, kroki 1–5; spec W-32c); testy obu przypadków w etapie 4 |
| N2 | poważne | stan znany po zapisie: „wysłane” kontra „przyjęte” | przyjęte: jedna zasada stanu znanego w planie, `k_X` z odpowiedzi serwisu po tym samym przeliczeniu co odczyt; research §9.16 |
| N3 | poważne | wygasły token kontra tryb lustra; los kolejki przy wylogowaniu | przyjęte: wstrzymanie nigdy nie uruchamia trybu lustra, kolejka wychodzi zwykłą synchronizacją po ponownym zalogowaniu; wylogowanie pyta z liczbą traconych pozycji (W-5, W-11a, plan: kolejka) |
| N4 | poważne | przerwana pierwsza synchronizacja | przyjęte: `mirror.pending_keys` w `lists.json`, wznowienie jako tryb lustra (plan: tryb lustra, krok 5; W-11a), test przerwania |
| N5 | poważne | „+” wysyła wartość bezwzględną ze starego widoku | przyjęte: operacje względne (`progress_step`, `progress_at_least`) liczone od świeżej wartości i odczyt jednego wpisu przed zmianą przy odczycie starszym niż 5 minut (W-22, plan: przepływ i IPC) |
| N6 | poważne | fałszywe zdanie w D-02 A o wolumenie AniList i „tylko zapis” | przyjęte: D-02 A podaje pełny odczyt list przy każdym odświeżeniu, zapisy i wyjątek wpisów `al:`; plan: akapit „Wolumen AniList” |
| N7 | drobne | brak definicji „podłączonego panelu”; Ustawienia poza `panel_attach` | przyjęte: „sesja interaktywna” (Panel albo Ustawienia z poleceniem `list_*`/`accounts_*`), zdarzenia sesji przekazywane `ListOwner` (I-6, K-4, plan: przepływ). Wysyłka zostaje związana z sesją, bo zasada „bezczynny rezydent nie pracuje” (application/AGENTS.md) i I-6 |
| N8 | drobne | przyjęte usunięcie nie kasuje stanu znanego; czekające usunięcie po odświeżeniu | przyjęte: przyjęte usunięcie usuwa `k_X`, czekające usunięcie ukryte i nie jest rozbieżnością, dodanie tytułu anuluje usunięcie (W-27, plan: krok 7, IPC) |
| N9 | drobne | czas zmiany pozycji przeniesionej z drugiego serwisu | przyjęte: `changed_at` = czas wygranego kandydata (plan: krok 3) |
| N10 | drobne | `config/lists/state.json` myli się z `config/watch/state.json` | przyjęte: plik nazywa się `lists.json`, pełne ścieżki w planie |
| N11 | drobne | okładki MAL: host, klucze liczbowe AniList w całym łańcuchu, SIXEL | przyjęte: ogólny klucz okładki w całym łańcuchu naraz, host CDN MAL z tymi samymi zabezpieczeniami, pobiera owner w puli I/O, pomiar rozmiaru SIXEL w etapie 2; `cli/interactive/covers.py` w drzewie |
| N12 | drobne | research §9 bez nowych prób etapu 0 | przyjęte: §9.4 poprawione, dodane §9.12–§9.16 |
| N13 | drobne | zapis próbny AniList bez warunku D-02 A; N = 0 w skrypcie D-03; brak eksportu AniList przed lustrem | przyjęte: etap 0 działanie 4, etap 3 działanie 2, etap 4 warunek wejścia |
| N14 | drobne | wpisy `al:` w trybie lustra; przeniesienie kolejki przy połączeniu `al:` → `mal:`; spadek postępu wstrzymany czy wysłany | przyjęte: znane wpisy `al:` nie są rozbieżnością (tryb lustra, krok 4), połączenie w jednym zapisie z kolejką i receipt (krok 9), spadek postępu wysłany z komunikatem (W-32b) |

Poprawki N1–N14 sprawdziła runda 3 ([round-3.md](round-3.md)), a jej poprawki runda 4 ([round-4.md](round-4.md)).
