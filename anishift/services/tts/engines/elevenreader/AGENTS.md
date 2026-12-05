# Silnik ElevenReader

Silnik dokumentowy: wgrywa dokument do ElevenReadera, nagrywa strumień w Chrome, sprawdza po słowach, czy serwer
przeczytał każdą część, dogrywa części z brakującymi słowami i zwraca jedno nagranie MP3 z czasami części. Wszystko,
co zależy od programu (błędy, teksty dla użytkownika, platforma, dekodowanie MP3, typy dokumentu, nazwa programu,
powierzchnia silnika wobec reszty programu), jest wyłącznie w `host.py`. Pozostałe pliki tego katalogu nie importują
niczego spoza katalogu poza biblioteką standardową i Playwright; zmiana w nich jest zmianą silnika, nie programu.

## Moduły

- `host.py`: jedyne miejsce zależne od programu. Daje błędy i `ErrorContext`, teksty podpowiedzi (`*_HINT`,
  `CLEANUP_WARNING`), `NAME` (nazwa pliku dokumentu, katalogów tymczasowych i wątku), anulowanie, `ProcessLock`,
  `restrict_directory`, `find_installed`, zapis `session.json`, cięcie ramek MP3, regułę pauzy z przenośnego
  `utils/pauses.py` (`frame_levels`, `server_frame_times`, `best_pause`, `silent_cut`), `mono_pcm` (MP3 → mono PCM
  16 kHz; każdy błąd dekodowania jako `OSError`),
  typy dokumentu (`DocumentPart`, `DocumentSynthesisRequest`, `PartTiming`, `DocumentResult` i `document_result`),
  `engine_config` (z czego powstaje `ElevenReaderConfig`), `check_request`, `keeps_tags` oraz `EngineSurface`, klasę
  bazową silnika z tym, czego program wymaga od silnika poza wspólnymi metodami.
- `config.py`, `constants.py`, `types.py`, `service.py` (silnik, `document_text`) i `api_backend.py` (karta
  Playwright: `ReaderPage`, konto, sesja, logowanie, wylogowanie, mapowanie błędów dostawcy).
- `redo.py`: porównanie słów (`read_parts`), czasy części (`timings`), bloki dogrywania
  (`redo_blocks`) i sklejanie (`splice`).
- `browser.py` (proces Chrome i CDP: `ChromeSession(root, headless=…)`, `open_window`), `hub.py` (`ReaderHub`: własne
  Chrome dla każdego nagrania, wspólne sprzątanie konta profilu), `recorder.py` (czyste ramki WebSocket → MP3 i czasy
  znaków, testowane bez przeglądarki).

## Wykrywanie i dogrywanie

- Tekst ze strumienia to metadane do podświetlania i nie jest deterministyczny; celem jest dźwięk. `read_parts`
  porównuje naraz wszystkie słowa dokumentu (`[^\W_]+`, małe litery; interpunkcja, odstępy i wielkość liter się nie
  liczą) ze słowami strumienia (bez znaczników `<break>`) przez `difflib.SequenceMatcher` bez `autojunk`. Połączenie
  lub rozdzielenie linii przez serwer nie jest różnicą. Słowo brakujące albo inne oznacza część jako brakującą
  (`missing`); słowo dodane przez serwer trafia tylko do logu. Każda różnica idzie do logu (`ElevenReader streamed other words than the parts`) z numerem części i słowami obu wersji; to jedyny wyjątek od zakazu tekstu w logach.
- Zakres części w tekście strumienia biegnie od jej pierwszego do ostatniego słowa wraz z interpunkcją do najbliższej
  pauzy albo spacji; część bez słów dostaje akapit bez słów między sąsiadami. Część poza zakresem, z odwróconym czasem
  albo dotykająca cichej porcji dostaje pusty `PartTiming`. Inna liczba znaków niż `char_count` tylko ostrzega.
- `ElevenReaderConfig.redo` (`Redo`, bez wartości domyślnej): `LINE` nagrywa złą część samą, `PARAGRAPH` razem z
  częścią przed i po niej jako jeden dokument, który zastępuje wszystkie trzy. Bloki stykające się lub nachodzące
  łączą się w jeden. Każdy blok nagrywa się raz; dogranie z brakującym słowem albo błędem nie jest wklejane i nie ma
  kolejnych ponowień, a jego części są w wyniku jako `incomplete`. Trwały błąd dogrania (`FatalError`: logowanie,
  App Check, kredyty, głos) kończy dogrywanie: reszta bloków nie jest nagrywana, a `ErrorContext` tego błędu wraca
  jako `incomplete_cause`, żeby niepełne części dostały jego kod i podpowiedź. Anulowanie w dogrywaniu też je kończy,
  bez `incomplete_cause`: silnik zwraca wynik z tym, co ma, a o anulowaniu decyduje wywołujący po swoim tokenie. Nigdy nie nagrywa się całego dokumentu od nowa po
  odebraniu dźwięku.
- Sklejanie (`splice`) tnie w ciszy wykrytej w dźwięku (`best_pause` między częścią przed i po szwie, w niej
  `silent_cut`), a nie według czasów serwera. Błąd odczytu lub dekodowania (`OSError`, także z `mono_pcm`) albo
  brak pauzy zostawia nagranie bez wklejenia, a części bloku trafiają do `incomplete`. `ValueError` i
  `IndexError` przy sklejaniu to błąd w kodzie: idą do logu jako błąd z tracebackiem, a wynikiem zostaje pierwsze
  nagranie, bo po odebraniu dźwięku dokumentu nigdy nie nagrywa się od nowa. Dogranie zaczyna się tyle przed pierwszą głośną ramką (`NOISE_DBFS`), ile pauzy
  ucięto po stronie nagrania głównego, i kończy tyle po ostatniej; blok na początku albo końcu dokumentu bierze
  dogranie od jego początku albo do końca. Brak pauzy przy szwie: blok nie jest wklejany. Tekst i czasy znaków
  wynikowego nagrania powstają z odcinków obu nagrań przesuniętych na nową oś.

## Pliki nagrań

- Każda próba ma własny plik `<nazwa>.take<n>.mp3` obok `request.recording` (nazwa to nazwa nagrania do `.mp3`,
  `open("xb")`), także pobranie (`download_document`). Wynik trafia do `request.recording`, który nie może zawierać
  danych (pusty plik zastępczy jest dozwolony), więc żadne nagranie nie jest nadpisywane.
- Obok każdej próby i wyniku leży `<nazwa>.stream.txt` z tekstem, który przysłał serwer.
- Dźwięk próby znika dopiero, gdy nie jest potrzebny wynikowi: dogranie niewklejane (błąd albo brak słów) od razu,
  a próba główna i wklejone dogrania po zapisie wyniku i jego `stream.txt`. Po wyniku zostają tylko
  `request.recording` i jego `stream.txt`. Błąd albo anulowanie przed wynikiem zostawia próby; sprząta je wywołujący.
- Gdy wgrany dokument dał już dźwięk, każdy błąd próby poza anulowaniem (zastój `STALL_S`, odmowa App Check, błąd
  Playwright, błąd zapisu, prośba strony o inną prędkość, `deadline_s` o jeden takt `POLL_S` przed końcem) kończy ją
  z tym, co przyszło, a brakujące części idą do dogrania; silnik nie zgłasza wtedy błędu, więc wywołujący nie nagrywa
  całości od nowa. Bez dźwięku te same zdarzenia są błędem próby. Strumień, który od początku był Eleven v2, zawsze
  jest błędem. Rejestrator przestaje zapisywać, gdy strona poprosi o inną prędkość po dźwięku
  (`off_speed_after_speech`).

## Gospodarz (`hub.py`)

- `ReaderHub.acquire(profile_root, …)` w konstruktorze silnika, `release()` w `close()`; rejestr procesu pod
  `threading.Lock`, licznik referencji = żywe silniki. Gospodarz ma własny wątek `<NAME>-elevenreader` (daemon) i
  pętlę asyncio; na niej żyją `ChromeSession`, karty, `AccountCleanup` i każdy zapis `session.json`. Silniki z różnych
  pętli zlecają całą próbę przez `record` i nie dotykają Playwright.
- Nowy gospodarz profilu, którego poprzedni jeszcze się zamyka, czeka w swoim wątku na koniec poprzedniego, a
  `load_cleanup` wczytuje po zajęciu `hub.lock`; ostatni `release` sprząta konto w nowej karcie żywego Chrome (gdy żadne nie żyje,
  a jest co sprzątać, startuje headless na profilu), zapisuje, ostrzega (`CLEANUP_WARNING`), zamyka Chrome i kończy
  wątek.
- Próba: bramka głosu (poza terminem, pod anulowaniem; inny głos czeka na koniec aktywnych, kolejka po bilecie bez
  głodzenia; najwyżej `MAX_PARALLEL_DOCUMENTS` prób naraz) → termin `deadline_s` → blokada startu: najniższe wolne
  gniazdo, jego Chrome (start, gdy nie żyje), karta, `require_signed_in`, zaległe dokumenty, upload,
  `prepare_account`, Play; blokadę zwalnia `attempt.started()` po pierwszym adresie strumienia albo po
  `START_TIMEOUT_S` → nagrywanie równolegle → `_leave`. Każde dogranie to osobna próba.
- Gniazdo to jeden proces Chrome, bo w jednym Chrome nowe Play urywa grający strumień. Gniazdo 0 działa na profilu,
  gniazda 1 i dalej na kopiach w `<root>/tmp/<n>` (`copy_root`). Kopie (`Local State` i `Default` bez pamięci
  podręcznych, `copy_profile`) powstają tuż przed startem Chrome gniazda 0, pod blokadą profilu, dla każdego gniazda
  bez trwającej próby, bo Chrome trzyma `Cookies` zablokowane; Chrome tych gniazd jest wtedy zamykane. Kopia
  dziedziczy logowanie i przepustkę App Check. Ostatni `release` zamyka wszystkie Chrome i usuwa `tmp/`.
- Gospodarz trzyma `hub.lock` (`hub_lock_file`) od pierwszego otwarcia karty do końca zamknięcia, także gdy żadne
  jego Chrome nie żyje, bo jego dokumenty w toku i kopie żyją dłużej niż Chrome gniazda 0. Dopiero z nią wczytuje
  `load_cleanup`, zapisuje `session.json`, kopiuje, sprząta przy zamknięciu i usuwa kopie; bez niej próba dostaje
  `busy_error()`, a zamknięcie niczego nie rusza.
- Kopia ma własną blokadę (`claim_profile` na `<root>/tmp/<n>`), bo drugi proces programu na tym samym profilu może
  na niej nagrywać: odświeżenie zajętej kopii to `busy_error()`, a usuwanie ją pomija. Wylogowana kopia to błąd
  przejściowy i nie zapisuje `signed_in` w `session.json`; zapisuje go tylko gniazdo 0.
- Anulowanie wywołującego i anulowanie zadania silnika przechodzą przez osobne anulowanie próby (`_until_done`);
  silnik wraca dopiero po końcu `_leave` tej próby. Postęp dokumentu wraca na pętlę silnika (`_reported_here`).

## Granice

- Na poziomie modułu Playwright importuje tylko `browser.py`. `api_backend.py` ładuje go leniwie, a `hub.py` w
  `headless_session`.
- `find_chrome`, `profile_dir`, `session_file` i `lock_file` leżą w `config.py`, żeby diagnostyka nie ładowała
  Playwright.
- `ChromeSession` startuje Chrome z `--user-data-dir=<root>/chrome-profile` (Chrome 136+ ignoruje CDP dla domyślnego
  profilu) na wolnym porcie i dołącza `connect_over_cdp`; skrypt prędkości strony tylko przy `headless=True`. Każde
  Chrome profilu (`_PROFILE_ARGS`) dostaje `--no-proxy-server`, bo wykrywanie proxy (WPAD) zabiera ok. 6 s na start.
  Chrome z oknem kończy pracę z ostatnią kartą, więc puste karty startu `new_page` zamyka dopiero po otwarciu
  pierwszej własnej karty.
  `close` najpierw prosi Chrome o wyjście przez CDP (sama prośba ma limit 10 s) i czeka do 10 s; `terminate` i `kill`
  są zapasem. Chrome zapisuje ciasteczka z opóźnieniem do ok. 30 s, więc twarde zabicie zaraz po zalogowaniu gubi
  sesję.
- `claim_profile` to jedyna droga zajęcia profilu (`ChromeSession.start`, `sign_in`): `ProcessLock` na `chrome.lock`
  i `chrome-profile/lockfile`, który Chrome na Windows trzyma otwarty; nieusuwalny `lockfile` = zajęty. Zajęty →
  `busy_error()` z `host.py`; w `sign_in` i `await_sign_in` → `SignInOutcome.BUSY`, w `sign_out` →
  `SignOutOutcome.BUSY`.
- `sign_in` otwiera przez `open_window` zwykłe, odłączone Chrome na bibliotece, bez CDP i bez czekania.
  `await_sign_in` zajmuje `hub.lock` (zajęty → `SignInOutcome.BUSY`), otwiera sterowane okno, czeka do
  `SIGN_IN_TIMEOUT_S` na zalogowanie i sprząta konto. `sign_out`
  usuwa tylko ciasteczka `SITE_COOKIE_DOMAIN` i dane originu `SITE_ORIGIN` (CDP `Storage.clearDataForOrigin` przez
  sesję świeżej karty) i zapisuje `signed_in: false`.
- `ReaderPage` jest jedynym miejscem z selektorami i wywołaniami Playwright. Każdy błąd Playwright idzie przez
  `map_playwright_error` z `from None`, bo komunikat Playwright potrafi zawierać adres z `read_id`.

## Konto i sprzątanie

- `resolve_voice` przyjmuje alias, id głosu z `VOICES` albo 20-znakowe id dowolnego głosu biblioteki ElevenLabs.
- Głos i tempo 1x ustawia `user_config` konta tokenem strony (`prepare_account`) przed otwarciem dokumentu; głos
  `None` (pobieranie z głosem konta) zostawia głos. Wpis przywrócenia powstaje przed zapisem i nie jest nadpisywany,
  dopóki poprzedni nie wykona się.
- Każda próba ma własny `AccountCleanup` wgrań; gospodarz ma wspólny (`restore` i dokumenty zakończonych prób).
  `session.json` zapisuje sumę obu. Próba usuwa w `_leave` swoje dokumenty, a ostatnia otwarta karta przywraca
  ustawienia. Każdy krok ma własny limit i `_cleanup_step` łapie każdy wyjątek. Trwała porażka: ostrzeżenie
  `CLEANUP_WARNING` z krokami.
- `upload` zapisuje `DocumentTrace` (czasy zegarowe, skróty SHA-256 możliwych tytułów) przed „Upload”, a `read_id`
  przed walidacją `char_count`/tokenu. Upload bez `read_id` szuka się w pierwszej stronie `GET reads`
  (`from_user_import`, `text/plain`, okno czasu ±300 s, skrót tytułu); jeden kandydat → `DELETE`, kilku → nic.
- Błąd próby zamyka jej kartę. Po anulowaniu, timeoucie i niedostępności `_leave` zamyka też Chrome jej gniazda, a
  następna próba w tym gnieździe startuje nowe.

## Pułapki

- Karty albo okna jednego Chrome grają naraz jeden strumień: Play w drugiej urywa pierwszy („stream broke off”).
  Osobne procesy Chrome na kopiach profilu nagrały 3 i 4 dokumenty naraz bez urwań (start razem i co 10 s), stąd
  `MAX_PARALLEL_DOCUMENTS` = 4; więcej nie sprawdzono.
- Brak retry w transporcie. Ponowne otwarcie dokumentu z Play (do `PLAY_ATTEMPTS`, gdy przez `START_TIMEOUT_S` nie
  przyszedł dźwięk) i pętla dołączania do CDP to czynności jednej próby; ponowienia próby robi wywołujący.
- Firebase App Check potrafi odrzucić profil (`APP_CHECK_REFUSAL` w konsoli); `raise_if_refused` kończy próbę trwałym
  `TtsAuthError` przed dźwiękiem, a po dźwięku kończy ją z tym, co przyszło.
- Przepustkę App Check (IndexedDB `APP_CHECK_DATABASE`/`APP_CHECK_STORE`, ważna 7 dni) SDK odnawia w połowie
  ważności, a odnowienie w headless Chrome kończy się 403 i blokadą na dobę. Dlatego `ReaderHub._open_page` w
  gnieździe 0, gdy `app_check_due` (brak `app_check_renewed_at` w `session.json` albo starszy niż
  `APP_CHECK_RENEW_S`), pod blokadą startu: zamyka Chrome gniazda 0, czyści przepustkę w headless, zamyka go, pokazuje `hidden_window`
  (zwykłe Chrome bez CDP na osobnym pulpicie Windows `<NAME>-renewal`, którego użytkownik nie widzi;
  `APP_CHECK_WINDOW_S`, zamknięcie przez `WM_CLOSE` do okien tego pulpitu, zapasem `TerminateProcess`), startuje headless
  i sprawdza, że przepustka jest nowsza niż start odnowienia; inaczej trwały `TtsAuthError` (`RENEWAL_MESSAGE`).
  Kartę sprawdzenia dostaje próba, bo zamknięcie ostatniej karty kończy Chrome z oknem (EDP). Okna odnowienia nie wolno sterować przez CDP ani zmieniać UA headless.
- `request.deadline_s` (`within_deadline`) jest jedynym górnym limitem próby; pętla nagrywania kończy próbę takt
  przed nim (`ReaderAttempt.deadline_at`), więc po dźwięku zostaje to, co przyszło. Bez dźwięku albo gdy limit minie
  w trakcie kroku strony, próba kończy się `TtsTimeoutError` (przejściowy).
- Token, `read_id` i adres WebSocketu nie trafiają do logów, wyjątków ani plików.
- Część pusta po neutralizacji, równa `LINE_SEPARATOR` albo z `<break` to `TtsInputError` z `validate_part`.
- `request.tags` (gdy `keeps_tags`) przepuszcza nawiasy kwadratowe do serwera jako znaczniki v4.
- Błąd zapisu nagrania (`OSError`) zatrzymuje `StreamRecorder`; `_record` rzuca `TtsClipValidationError`.
- Prośba strony o prędkość ≠ 1 przed dźwiękiem oznacza model v2 → błąd przejściowy.
- `download_document` odmawia dokumentu, który strona wznawia od środka (`start_position` > 0 → `TtsInputError`).
- Serwer potrafi oddać porcję z tekstem prawie bez dźwięku (`SILENT_CHUNK_MIN_LETTERS`,
  `SILENT_CHUNK_MS_PER_LETTER`); części na niej dostają pusty `PartTiming`, a ponowny odczyt robi wywołujący.
