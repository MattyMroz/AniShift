# Runda 4 krytyka — poprawki rundy 3 (commit 3db3b52f)

Recenzent: świeży Opus, tylko odczyt, 2026-12-01. Werdykt: **FAIL** (1 poważne, 7 drobnych). Tryb bieżący po P1–P3 i P5 wytrzymał zadane scenariusze (zmiana offline + usunięcie na telefonie, dwa „+” przed wysłaniem, brak sieci, edycja w obu serwisach, pętle zapisów). Ścieżki względne do tego katalogu.

## Stan znalezisk rundy 3

- Zamknięte: P2, P3, P5, D1, D2, D5, D6, D7.
- Częściowo: P1 (tryb lustra: N-A, `only_in`: N-G), P4 (N-B), D3 (N-A), D4 (N-C, N-D).

## Nowe znaleziska (otwarte)

- **N-A (poważne):** tryb lustra przy powrocie MAL i przy ponownym włączeniu AniList liczy plan tylko z pełnych odczytów (`plan.md:445-453`), bez czekających pozycji kolejki i bez rozbieżności. Skutki: niewysłana zmiana właściciela z czasu nieobecności MAL zostaje nadpisana wartością z MAL bez komunikatu D-04; wpis usunięty w AniShift albo będący w rozbieżności D-05 zostaje dodany na AniList (wbrew `specification.md:120-125` i W-11a `:165-168`); plan nie jest liczony od nowa przy `list_mirror_start`. Minimalna poprawka: czekająca pozycja jest wartością serwisu z `changed_at`; zatwierdzenie liczy plan od nowa; wpisy w rozbieżności i usunięte w czasie nieobecności nie dostają dodania, tylko trafiają do rozbieżności; testy na każdy przypadek.
- **N-B:** pozycje lustra po odświeżeniu albo restarcie nie mają drogi wyjścia (`plan.md:512-513` mówi tylko o kroku 4 trybu bieżącego) — dopisać „albo po kroku 3 trybu lustra”.
- **N-C:** K-4 i I-6 obiecują wysyłkę przy otwarciu Panelu albo Ustawień, a plan wysyła dopiero po odświeżeniu Listy — początek sesji z czekającymi pozycjami ma uruchamiać odświeżenie albo zmienić brzmienie.
- **N-D:** `held_by_session` zostaje po awarii albo restarcie rezydenta — `ListOwner` przy starcie czyści identyfikatory sesji, których już nie ma; test.
- **N-E:** `restore` przywraca pozycje `held` ze starym `changed_at`; krok 4 nie mówi, czy obejmuje pozycje `held`.
- **N-F:** Ctrl+Z albo `list_add` po usunięciu gubi niewysłaną zmianę sprzed usunięcia; „wartość wpisu” vs „stan znany” do ujednolicenia (`plan.md:396-398`, W-27).
- **N-G:** krok 2 nie wyklucza serwisu z `links.only_in` jako źródła (`plan.md:482-484`).
- **N-H:** README nie wymieniało rund 3–4; `round-1.md:67` „Trzeciej rundy nie było” jest nieaktualne.

## Decyzja prowadzącego (2026-12-01)

Poprawki N-A–N-G czekają na decyzje właściciela D-01–D-03: tryb lustra istnieje tylko przy D-02 A (synchronizacja z AniList). Przy D-02 B (lista tylko na MAL) N-A, N-B i N-G znikają razem z trybem lustra. Po decyzjach: poprawki i runda 5 na samych poprawkach, przed etapem 0.
