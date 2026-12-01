# Runda 3 krytyka — poprawki N1–N14 (commit e8f79fd0)

Recenzent: świeży Opus, tylko odczyt, 2026-12-01. Werdykt: **FAIL** (0 krytycznych, 5 poważnych, 7 drobnych). Ścieżki względne do `docs/work/25-mal-anilist-lists/`.

## Stan N1–N14

| Nr | Stan | Dowód / brak |
|---|---|---|
| N1 | częściowo | Reguła całego wpisu poprawna (`plan.md:411-419`, W-32c `specification.md:214-216`); zostały P1, P2, P5, D1, D2. |
| N2 | częściowo | Stan znany z odpowiedzi zamyka pętlę zapisów, ale daje trwały cichy rozjazd (P2); test etapu 4 „brak przepisywania” (`plan.md:698-699`) go utrwala. |
| N3 | częściowo | Brak pola w `lists.json` odróżniającego wylogowanie od wstrzymania; spec↔plan niespójne przy wyłączeniu (D3). |
| N4 | częściowo | `mirror.pending_keys` jest, ale tryb lustra może utknąć na zawsze (P4). |
| N5 | częściowo | Podstawa operacji względnej niejednoznaczna; odczyt jednego wpisu omija N1 (P3). |
| N6 | częściowo | D-02 A nie mówi o pierwszej synchronizacji (setki zapisów, T-2) ani o częstotliwości odświeżeń; dolna granica zapytań to co najmniej 3, nie 2. |
| N7 | częściowo | Ślady starego pojęcia: `plan.md:448`, `plan.md:468`; sprzeczności w D4. |
| N8 | częściowo | Udział czekającego usunięcia w kandydatach nieokreślony (P1); nie wiadomo, jakie wartości ma wpis, gdy `list_add` anuluje czekające usunięcie. |
| N9 | zamknięte | `plan.md:417-418`. |
| N10 | zamknięte | `plan.md:59, 172, 491, 582, 591`. |
| N11 | częściowo | Sprzeczne stare brzmienie: `plan.md:261`, `plan.md:620-621`; stary cache: D5. |
| N12 | częściowo | §9.12–§9.16 dodane, ale nie są warunkiem wyjścia etapu 0; nowe zapytania bez punktu w §9 (D6). |
| N13 | zamknięte | `plan.md:531-532, 648-650, 682-685`. |
| N14 | zamknięte | `plan.md:404-405, 429-430`, `specification.md:211-213`. |

## Nowe znaleziska

### P1 (poważne): wpis usunięty poza AniShift wraca przez kolejkę
Krok 3 trybu bieżącego (`plan.md:417-419`) wysyła wygraną wartość do każdego serwisu, którego wartość „jest inna”; brak wpisu w pełnym odczycie liczy się jak „inna wartość”, a krok 7 (D-05) stoi po kroku 3. Scenariusz: zmiana offline w kolejce → na telefonie usunięcie wpisu z MAL → pozycja MAL wygrywa → PATCH tworzy wpis od nowa + rozbieżność D-05. Te same przyczyny: `links.only_in` (W-35) dodaje wpis w drugim serwisie przy każdej zmianie; czekające usunięcie (`values | delete`, `held_by_session`) nie ma `updated_at` w D-04; odczyt jednego wpisu nie mówi, co gdy wpisu nie ma.
Poprawka: brak wpisu w `r_X` albo w odczycie jednego wpisu nie jest wartością; pozycje kolejki dla X takiego wpisu idą do rozbieżności D-05; `only_in` wyłącza serwis z kroków 3 i 6; reguła dla kandydata typu delete.

### P2 (poważne): trwała, cicha rozbieżność wbrew W-32c
Tryb bieżący porównuje tylko `r_X` z `k_X` (`plan.md:413-414`), nigdy `r_MAL` z `r_AniList`. Rozjazd zostaje na zawsze, gdy serwis zapisze inną wartość niż wysłana (np. MAL sam zmienia status przy pełnym postępie §9.7, inne zaokrąglenie oceny) albo gdy pozycja zostanie trwale odrzucona w jednym serwisie (W-36, `plan.md:238`). Sprzeczne z W-32c (`specification.md:215-216`).
Poprawka: odpowiedź różna od wysłanej wartości albo trwałe odrzucenie → wpis do rozbieżności (bez ponownego zapisu).

### P3 (poważne): N5 gubi zmiany i omija N1
1. Ginące „+”: podstawa niejednoznaczna (kolejka czy serwis); próg 5 minut liczony od pełnego odczytu (`plan.md:225`), odczyt jednego wpisu go nie odnawia; drugie „+” przed wysłaniem pierwszego czyta stare 5 i wysyła znowu 6.
2. Różne wartości w dwóch serwisach: nie wiadomo, od której liczyć; odczyt jednego wpisu aktualizuje `k_X` (`plan.md:226-227`) z pominięciem kroków trybu bieżącego, więc zmiana z telefonu przestaje być kandydatem i może zostać nadpisana bez komunikatu D-04.
3. Brak sieci: brak ścieżki na nieudany odczyt przed zmianą (K-4); czekanie na odczyt (`plan.md:231`) przeczy W-29 („zmiana widoczna od razu”).
Poprawka: podstawa = czekająca pozycja kolejki, a bez niej wynik kroków 1–3 trybu bieżącego dla tego wpisu z odczytów jednego wpisu; nieudany odczyt = podstawa z `k_X`; widok panelu zmienia się od razu.

### P4 (poważne): tryb lustra może się nigdy nie skończyć
Klucz opuszcza `pending_keys` tylko po przyjętym zapisie (`plan.md:406-409`); trwałe odrzucenie (W-36) albo klucz, który przy wznowieniu staje się rozbieżnością, blokuje przejście do trybu bieżącego na zawsze. Nieokreślone: W-11a mówi „ten sam plan” (`specification.md:150-151`), a `pending_keys` trzyma same klucze; współgranie lustra z pozycjami kolejki; wpisy spoza `pending_keys` w odświeżeniu lustra (`plan.md:243`).
Poprawka: klucz wychodzi z `pending_keys` też przy trwałym odrzuceniu (z komunikatem) i przy przejściu do rozbieżności; napisać, że wartości liczą się od nowa; zapisy lustra idą zwykłą kolejką.

### P5 (poważne): specyfikacja opisuje stary algorytm sprzed N1
W-32 (`specification.md:200-207`) porównuje każdy serwis z jego stanem znanym i każe wysłać pozycję kolejki, gdy serwis jej nie zmienił — to dosłownie błąd N1; W-32c obok mówi coś przeciwnego.
Poprawka: przepisać W-32 na kandydatów całego wpisu albo usunąć ostatni punkt.

### Drobne
- D1: I-5 (`specification.md:300-301`) przeczy N1 i W-5 (przegrana pozycja znika; wylogowanie kasuje kolejkę) — uzupełnić inwariant.
- D2: D-04 A (`specification.md:443-450`) nie mówi, że reguła obejmuje cały wpis (zmiana oceny przegrywa ze zmianą postępu i ginie) — jedno zdanie albo scalanie pól.
- D3: `lists.json` (`plan.md:329-335`) bez pola wylogowanie vs wstrzymanie; uruchamiacze lustra (`plan.md:398`) pomijają ponowne zalogowanie po wylogowaniu (W-11a, W-5); potwierdzenie przy wyłączeniu (`plan.md:436-437`) bez pokrycia w W-37; skutek powrotu MAL w trybie lustra do opisania.
- D4: usunięcie „po zamknięciu sesji” (`plan.md:438`) vs I-6; K-4/I-6 „przy otwarciu Panelu albo Ustawień” vs sesja otwierana poleceniem `list_*`/`accounts_*` (`plan.md:213`).
- D5: stary cache okładek `<id>.jpg` zostanie na zawsze, bo `prune_covers` pomija nazwy spoza wzorca (`anishift/services/catalog/covers.py:22, 59`) — jednorazowy skrypt w `scripts/tmp/` albo jawne usunięcie.
- D6: warunek wyjścia etapu 0 (`plan.md:557`) pomija §9.16, §9.14, §9.12, §9.7; nowe zapytania jednego wpisu (MAL `GET /anime|manga/{id}?fields=my_list_status`, AniList `MediaList(userId, mediaId)`, także dla wpisu nieobecnego) bez punktu w §9 i etapie 0.
- D7: nieaktualne odwołania: `plan.md:501` (krok 7), `plan.md:500` (kroki 1–4), `plan.md:472` (zasada stanu znanego), `plan.md:420` (źródło „wartości pokazywanej w Liście”).

## Rozstrzygnięcia

Autor poprawek: wykonawca Opus, 2026-12-01. Numery linii według stanu po poprawkach. Spójność identyfikatorów
sprawdzona skryptem: każdy identyfikator W-, I-, D-, T-, K-, Q-, S-, Z-, O-, U- z `plan.md`, `research/api-and-sync.md`
i tego pliku istnieje w `specification.md`, każde odwołanie planu do research §9 ma punkt w §9.

| Nr | Co zmieniono | Gdzie |
|---|---|---|
| P1 | Brak wpisu w odczycie nie jest wartością (nie jest kandydatem ani „inną wartością”). Wpis znany w serwisie, którego odczyt go nie zawiera, idzie najpierw do rozbieżności D-05 dla całego wpisu, a jego pozycje kolejki w obu serwisach dostają stan `held` i czekają na `restore` albo `delete_other`; dotyczy też odczytu jednego wpisu. Serwisy wpisu wykluczają serwis z `links.only_in` we wszystkich krokach i w trybie lustra. Czekające usunięcie jest kandydatem D-04 jak każda zmiana: przegrane wraca wpis z komunikatem, wygrane trafia tylko do serwisów, w których wpis jest | spec: model danych (`Serwisy wpisu`, `Brak wpisu w serwisie`, `Rozbieżność`) 116–130, W-27 213, W-32 231; D-05 A 501; plan: oznaczenia 427–434, tryb bieżący kroki 1–4 474–494, `list_resolve` 402–408, kolejka `state` 350–351 |
| P2 | Wybrano kontrolę zgodności zamiast samej reakcji na odpowiedź zapisu, bo jedna reguła łapie też trwałe odrzucenie i każdą inną przyczynę rozjazdu: wpis obecny w obu pełnych odczytach, bez czekających pozycji, z różnymi wartościami trafia do rozbieżności „różne wartości” bez ponownego zapisu. Trwałe odrzucenie (W-36) zdejmuje pozycję i daje rozbieżność od razu. Test etapu 4 opisuje teraz rozbieżność przy następnym odświeżeniu zamiast samego „braku przepisywania” | spec W-32c 248, W-36 260; plan: przepływ 249–254, krok 7 498–502, edge cases 561, etap 4 testy 799–809 |
| P3 | Podstawa każdej zmiany (nie tylko względnej): a) czekające pozycje wpisu (wszystkie mają tę samą wartość), b) bez nich, gdy `read_at` wpisu ma ponad 5 minut, odczyt jednego wpisu i kroki 1–6 trybu bieżącego dla tego wpisu (zmiana z telefonu jest kandydatem, brak wpisu to D-05), c) bez sieci albo przy błędzie odczytu wartość z kopii. `read_at` w `KnownValue` odnawia też odczyt jednego wpisu i odpowiedź na zapis. `set` niesie tylko zmienione pola. Panel pokazuje wynik od razu (W-29), a odpowiedź z `base` podmienia go z komunikatem, gdy podstawa była inna | spec W-22 197, W-22a 199; plan: przepływ 222–244, model `read_at` 341–342, IPC `list_change` 393–395, UI 526–527, edge cases 551–556, etap 3 751–766 |
| P4 | Zapisy lustra idą zwykłą kolejką AniList zapisaną razem z `pending_keys`. Każde odświeżenie liczy wpisy planu od nowa ze świeżych odczytów (wartości, nie same klucze); wpis wychodzi z planu po przyjętym zapisie, trwałym odrzuceniu, gdy zapis przestał być potrzebny, gdy stał się rozbieżnością (nowsze na AniList, D-05) i po poleceniu właściciela na tym wpisie. Wpisy spoza planu idą w tym samym odświeżeniu trybem bieżącym. Plan trwa najwyżej tyle, co wstrzymanie AniList; wyłączenie, wylogowanie i zmiana konta go kasują | spec W-11b 169; plan: przepływ odświeżenia 263–264, tryb lustra kroki 1–4 441–469, edge cases 576–577, etap 4 790 |
| P5 | W-32 przepisane na algorytm całego wpisu: usunięcie poza AniShift przed kandydatami, kandydaci to pozycje kolejki i zmiany w serwisach, D-04 tylko przy różnych wartościach, wygrana do serwisów wpisu, przegrane znikają z komunikatem; usunięty ostatni punkt sprzeczny z N1 | spec W-32 231–246 |
| D1 | I-5 wymienia wszystkie drogi, którymi zmiana kończy się bez przyjęcia, każdą z komunikatem: przegrana D-04, odrzucenie, czekanie w D-05, jawna akcja właściciela; lifecycle pozycji w planie zgodny | spec I-5 339; plan lifecycle 209–211 |
| D2 | D-04 A mówi wprost, że reguła obejmuje cały wpis, z przykładem utraconej oceny z telefonu i zasięgiem tej straty (bez sieci, zmiany z ostatnich 5 minut). Decyzja zostaje u właściciela | spec D-04 A 490–495 |
| D3 | `lists.json` ma `services.<serwis>.{user_id, link}` zamiast `accounts`; `link` (`active`, `signed_out`, `disabled`) odróżnia powrót wymagający trybu lustra od wstrzymania. Uruchamiacze trybu lustra obejmują ponowne zalogowanie po wylogowaniu i zmianę konta obu serwisów. W-37 ma potwierdzenie z liczbą traconych pozycji. Opisany skutek powrotu MAL: plan MAL → AniList, zmiany z czasu nieobecności MAL to rozbieżności „nowsze na AniList”, zero zapisów na MAL | spec W-11a 163, W-37 263; plan: model 348, akapit `link` 367–373, tryb lustra 441, etap 4 794, edge cases 578 |
| D4 | Usunięcie po zamknięciu swojej sesji wychodzi w najbliższej sesji interaktywnej, nie po jej zamknięciu. Sesja interaktywna zaczyna się przy `panel_attach` Panelu albo przy `accounts_status`, które Ustawienia wysyłają przy otwarciu, więc I-6 i K-4 („przy otwarciu Panelu albo Ustawień”) zgadzają się z planem | spec W-27 213, I-6 343; plan: przepływ 215–219 i 246–248, kolejka 510–518, UI 528–529, etap 3 753–757 |
| D5 | Sprawdzono `covers.py:22, 59`: plik `.jpg` spoza wzorca jest pomijany. Wybrano regułę sprzątania zamiast skryptu w `scripts/tmp/`: `prune_covers` usuwa każdy `.jpg` spoza zbioru chronionych kluczy, także o nazwie spoza wzorca, tak jak dziś usuwa ładunki SIXEL spoza wzorca; to reguła katalogu cache, nie migracja, i nie wymaga kroku od właściciela. Test w etapie 2 | plan: model okładek 375–386, drzewo 284, impact scan 162, etap 2 718–720 i testy 725–726 |
| D6 | Nowy punkt research §9.17 (odczyt jednego wpisu w obu serwisach, także dla tytułu spoza listy, `updated_at`, koszt). Gate etapu 0 obejmuje §9 punkty 1–7, 9, 10, 12, 14, 16 i 17; punkty 8, 11, 13, 15 są pomiarem. Działanie 4 etapu 0 próbuje odczytu jednego wpisu | research §9.17 274; plan etap 0 632, gate 654 |
| D7 | Tabela zależności wskazuje kroki nowej numeracji (D-04: kroki 3–4, D-05: krok 1 i krok 3 trybu lustra); „krok 9” zastąpiony zasadą stanu znanego; „wartość pokazywana w Liście” zdefiniowana jako wartość wpisu (spec model danych, plan oznaczenia `v`) i użyta w kroku 5 | spec 110; plan 427–430, 495, 557, 596–597 |
| N6 | D-02 A podaje częstotliwość odświeżeń, co najmniej 3 zapytania na odświeżenie, odczyt wpisu przed zmianą i skalę pierwszej synchronizacji; akapit „Wolumen AniList” w planie tak samo | spec D-02 A 460–466; plan 268–271 |
| N7 | „Do końca sesji panelu” i „przy następnym podłączeniu panelu” zastąpione sesją interaktywną | plan 528–529, 549–550 |
| N8 | Wartości wpisu po anulowaniu czekającego usunięcia przez `list_add`: wartość sprzed usunięcia ze stanu znanego, status z `list_add` nie jest stosowany | spec W-27 213; plan IPC 396–398 |
| N11 | Stare brzmienie „nazwa okładki MAL obok okładek AniList” zastąpione ogólnym kluczem okładki w reuse, drzewie i etapie 2 | plan 82–83, 278, 718 |

Nie zamknięte tekstem: zachowanie odczytu jednego wpisu dla tytułu spoza listy (brak pola, `null` albo błąd) i to,
czy MAL sam zmienia status przy pełnym postępie, rozstrzyga dopiero próba etapu 0 (§9.7, §9.17); algorytm nie zależy
od wyniku, ale parser odpowiedzi tak. `reviews/round-1.md` kończy się zdaniem „Trzeciej rundy nie było”, które po tej
rundzie jest nieaktualne; plik był poza zakresem tej poprawki.
