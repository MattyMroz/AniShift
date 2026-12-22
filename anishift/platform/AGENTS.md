# platform

Kod zależny od systemu: wykrycie OS i ścieżki binarek (`binaries.py`), blokada jednej instancji procesu (`process_lock.py`), lokalny kanał sterowania rezydenta (`local_control.py`), zadanie Windows przy logowaniu (`autostart.py`), klucze Web UI w ustawieniach qBittorrenta (`qbittorrent_config.py`), szukanie zainstalowanego programu (`installed.py`), zawężanie prywatnego katalogu do bieżącego konta (`private_dir.py`) i szyfrowanie bajtów kluczem konta Windows (`protected.py`). `__init__.py` niczego nie importuje, a `RecycleResult` żyje w `recycle_worker.py`: proces pomocniczy Kosza startuje bez loggera i Rich (~85 ms zamiast ~260 ms); nie dokładaj tam importów z `anishift.utils`.

## Pułapki

- `child_processes.py` przypisuje proces rezydenta Windows do Job Object: narzędzia
  potomne kończą się także po nagłym zabiciu właściciela. Prywatny qBittorrent i panel
  są uruchamiane z jawnym breakaway. Nie zamykaj uchwytu joba ręcznie w żywym rezydencie.
- `write_managed_profile` disables qBittorrent update checks only in the private profile; updates arrive through the `anishift setup` manifest.
- `ManagedQBittorrent` dowodzi własności przez PID, czas utworzenia, własną binarkę
  i katalog profilu potwierdzony w API. GUI przejęte przez użytkownika blokuje automatyczne
  zamknięcie. Zwolnienie ukończonego torrenta zachowuje media (`deleteFiles=false`).
- `finish_transfers()` zatrzymuje ukończone seedy, ale zamyka klienta tylko wtedy, gdy każdy jego
  wpis ma hash w `state.released` z `process.json`. Sam `progress=1` nie wystarcza: owner może
  jeszcze sprawdzać i publikować kompletny transfer. Nowe przyjęcie po zamknięciu startuje klienta
  ponownie przez `download_scope`. `qbittorrent_process.py`
- `ManagedQBittorrent.released_hashes()` reads and validates only the existing `process.json`,
  under the manager thread lock but never the process lock: on Windows an unlocked read and the
  `_save` replace fail each other with `PermissionError`.
  Do not replace it with `_load()`: that path can initialize the profile and change ACLs.
  New download admission invalidates the matching release receipt.
- Metadata admission refuses existing client entries and requires persisted hash ownership;
  `download_scope` refuses to claim a foreign hash already present in the private client.
  `select_files` serializes a complete saved union under the manager lock, requires stopped state
  and the expected staging path/map, reads back all-zero then selected priorities, and never resumes.
  Validate a nonempty matching file map before attempting stop, so premature selection cannot halt metadata acquisition.
  The owner remains responsible for durable revisions and refusing stale workers before this boundary.
- `recycle.py` runs one bounded native helper per set operation (`recycle_session`/`restore_session`): one JSON line
  per file, isolation (`recycle_worker._isolate`: parent watch + private desktop) once per process, every answer still bounded by
  `RECYCLE_TIMEOUT_S` and must echo the requested `path`; a lost, late or foreign answer kills the helper and later steps refuse without a retry. `restore_worker.py` resolves the exact saved receipt
  inside the virtual Recycle Bin, moves it through Shell to recorded same-volume staging and
  publishes by checked file handle without replacement. Keep parent/path/identity guards;
  never use global Shell Undo or rename raw bin files. `FILE_RENAME_INFO.FileName` needs a
  terminating WCHAR outside `FileNameLength`; uncertain staging stays recorded for explicit recovery.
- Odczyt transferów prywatnego GUI pozostaje dostępny po ręcznym przejęciu; mutacje nadal
  wymagają własności. Zamknięcie przejętego klienta nie jest awarią startu i nie uruchamia go ponownie.
- `tray.py` ładuje oryginalną maskotkę z pakietowego `app.ico` bez importowania frontendu.
  The v4 callback carries the event in the low word of `lParam` and the icon ID in the high word,
  never a notification ID. Balloons are serialized; only a shown balloon in an uninterrupted
  click-consumed lifecycle may select its owner-validated result. Timeout, hide or lost lifecycle
  revokes targeting for the icon lifetime. Icon activation still opens Home; notification clicks
  request Library navigation. `open_path` opens Library results after caller validation.
  Delivery failures retire only the active balloon; later offers remain eligible even while
  targeting is revoked. Failed submissions are never retried; retiring a balloon cancels its timer.
- `DirectoryWatch` zakłada pierwszy odczyt `ReadDirectoryChangesW` przed uruchomieniem wątku.
  Oczekiwanie jest blokujące, a stop używa osobnego zdarzenia; przed zamknięciem uchwytów
  anuluje i rozlicza overlapped I/O. Pusty bufor oznacza overflow i pełne uzgodnienie, nie brak
  zmian. Niewspierany nośnik przechodzi w jawny `polling`. `directory_watch.py`
- qBittorrent nadpisuje `%APPDATA%\qBittorrent\qBittorrent.ini` przy wyjściu, więc `enable_web_ui` odmawia,
  dopóki proces działa (`tasklist`), a przed zapisem kopiuje plik do `qBittorrent.ini.anishift.bak`. Dopisuje
  wyłącznie BRAKUJĄCE klucze na końcu sekcji `[Preferences]`, zachowując CRLF/LF i każdą inną linię bez zmian.
  `qbittorrent_config.py`
- qBittorrent 5 nie uruchomi Web UI bez hasła, nawet przy `WebUI\LocalHostAuth=false`, więc zapis dokłada
  `WebUI\Password_PBKDF2` (PBKDF2-HMAC-SHA512, 100 000 iteracji, 64 B, `"@ByteArray(salt:hash)"`). Hasło wraca
  z `enable_web_ui` TYLKO wtedy, gdy powstało teraz; nie trafia ani do logu, ani do pliku jawnym tekstem.
  `qbittorrent_config.py`
- `is_running()` dekoduje odpowiedź `tasklist` jako UTF-8 z `errors="replace"`, nie stroną `oem` jak
  `autostart.py`: dopasowywany jest wyłącznie ASCII-owy `"qbittorrent.exe"`, a kodek `oem` nie istnieje poza
  Windows, gdzie biegną testy CI. `qbittorrent_config.py`

- `ProcessLock` trzyma uchwyt przez cały czas życia procesu; plik blokady zostaje po zakończeniu i jego
  istnienie NIE oznacza zajętej blokady. Sprawdzaj przez nieblokujące `acquire()`. `process_lock.py`
- Kanał sterowania to `\\.\pipe\anishift-<12 hex
  z sha256 katalogu stanu>`, poza nim `<state_dir>/control.sock`. Nigdy TCP i nigdy `send`/`recv`
  (pickle) — wyłącznie `send_bytes`/`recv_bytes` z JSON i limitem `MAX_FRAME_BYTES`; `recv_bytes`
  z limitem podnosi `OSError` i psuje połączenie, więc ramka ponad limit kończy je bez odpowiedzi.
  Dlatego odpowiedź ponad limit idzie w kilku ramkach (`_split_frame`): zapowiedź `{"v", "parts": N}`,
  potem N kawałków jednego JSON-a pod jednym `_send_lock`; `ControlClient._receive` skleja je przed
  dekodowaniem. Żądanie i zdarzenie ponad limit nadal są odrzucane przed wysłaniem. `local_control.py`
- `PipeListener.accept()` blokuje na `WaitForMultipleObjects(..., INFINITE)`, więc `close()` budzi
  wątek accept własnym połączeniem do siebie; samo zamknięcie listenera go nie odblokuje.
  `local_control.py`
- `ipc.Listener` powstaje BEZ `authkey`: klucza dowodzi wątek danego połączenia
  (`deliver_challenge`/`answer_challenge` z terminem `HANDSHAKE_TIMEOUT_S` pilnowanym przez
  `threading.Timer` zamykający połączenie). Klient milczący albo rozłączony psuje wtedy tylko swój
  wątek, a nie pętlę accept. Po stronie klienta `ipc.Client` idzie na wątek pomocniczy, bo
  `PipeClient` sam ponawia `WaitNamedPipe` i żaden timer go nie przerwie. `local_control.py`
- `instance.json` NIE dowodzi działania rezydenta — dowodem jest udane połączenie i odpowiedź na
  `status`. Plik powstaje dopiero PO zdobyciu `resident.lock`, więc przegrany wyścig go nie dotyka.
  `local_control.py`, `cli/watch.py`
- Klucz `control.key` powstaje przez `os.open(..., O_CREAT|O_EXCL|O_WRONLY, 0o600)`, a na Windows
  dodatkowo `icacls /inheritance:r /grant:r "<konto>:F"`; nieudany `icacls` to warning, nie awaria.
  Klucza nie ma w logach ani w komunikatach. `local_control.py`
- Rozgałęzienie po systemie idzie przez `is_windows()`, nie przez `sys.platform`, żeby test mógł
  wymusić obie ścieżki; wyjątkiem jest alias `ChannelConnection`, bo `PipeConnection` istnieje w
  typeshed tylko na win32. `local_control.py`
- Wolny subskrybent nie rośnie w nieskończoność: `_EventOutbox` trzyma ostatnie zdarzenie per
  (zdarzenie, `run_id`, `task_id`/`group_id`), więc `state_changed` scala się do jednej pozycji,
  a przy `MAX_OUTBOX_EVENTS` pierwszy wylatuje wpis nieterminalny. Gdy wszystkie są terminalne,
  usuwany jest najstarszy; pełny stan odtwarza snapshot. Nadmiarowe połączenie dostaje `REFUSED`.
  `local_control.py`
- Serwer przypisuje `session_id` połączenia, którego klient nie może podać w JSON. Odpowiedzi
  obsługuje osobny wątek z ograniczoną kolejką, więc wolny podgląd nie blokuje odczytu EOF
  i zwolnienia rezerwacji przez `on_disconnect`. `local_control.py`
- Episode events coalesce by event type, batch `command_id` and episode key, not the absent run/task IDs.
  Terminal episode results and batch completion remain recoverable through the batch receipt when an
  outbox evicts them. `local_control.py`
- `resident_command()` to `watch_command()` z dopiskiem `resident`, więc obie drogi startu mają
  jedno źródło ścieżki `pythonw.exe`. `autostart.py`
- `autostart.py` zarządza wyłącznie zadaniem `AniShift Watch`. Rejestruje je z pliku XML
  (`schtasks /Create /XML`: LogonTrigger i Principal bieżącego konta, InteractiveToken,
  LeastPrivilege), bo `schtasks /SC ONLOGON` odmawia zwykłemu użytkownikowi. Stan czyta z
  `/Query /XML` (`Settings/Enabled`), a nie z lokalizowanej kolumny CSV; brak zadania rozpoznaje
  po niezerowym `/Query`, nie po tekście błędu. Wyjście `schtasks` dekoduje stroną `oem` z
  `errors="replace"` (polski Windows pisze cp852). Poza Windows odmawia; `enable` od razu
  uruchamia zadanie. `autostart.py`

- `FFMPEG`/`FFPROBE` dzielą podkatalog `"ffmpeg"`, `MKVEXTRACT`/`MKVMERGE` dzielą `"mkvtoolnix"` — jeden podfolder trzyma po dwie binarki. `binaries.py`
- Niepusty plik w `external/bin/` ma pierwszeństwo; fallback `shutil.which` działa tylko poza
  Windows. Plik 0 B nie jest gotową binarką w żadnym źródle. `binaries.py`
- `external_bin_root` pochodzi z `anishift/paths.py`. `bundled_binary_path` dokłada katalog narzędzia z `TOOL_DIR` i nazwę właściwą dla systemu; instalator i zarządca procesu korzystają z tego samego układu. `binaries.py`

## Konwencje

- `is_windows()` istnieje, by wołający NIE rozgałęziali sami po OS przy doborze rozszerzenia i fallbacku PATH. `binaries.py`
- Rozszerzenie `.exe` doklejane tylko na Windows przez `_exe_name`; gdzie indziej goły stem. `binaries.py`
- `BinaryNotFoundError` dziedziczy po `FatalError` i podnosi się z pełnym `ErrorContext` (`ErrorCode.BINARY_NOT_FOUND`). `binaries.py`
- Komunikat naprawczy `require_binary` różni się per OS: poza Windows dokleja podpowiedź o ręcznym dorzuceniu binarki do `external/bin/<tool>`. `binaries.py`
- `external/bin/<tool>/` jest gitignored, pobierane przez `anishift setup`. `binaries.py`
- `settings_path()` odmawia poza Windows i bez `%APPDATA%`; `installed_executable()` sprawdza `%ProgramFiles%`,
  `%ProgramFiles(x86)%` i `%LOCALAPPDATA%\Programs`, a dopiero na końcu `PATH`. Instalacji nie wykonuje —
  doctor podpowiada `winget install qBittorrent.qBittorrent`. `qbittorrent_config.py`
- `find_installed(locations, stem)` to jedyne szukanie zainstalowanego programu: pary (zmienna środowiska,
  ścieżka względna) po kolei, potem `shutil.which(stem)`. Testy patchują `installed.which`, nie moduł wołającego.
  `installed.py`
- `restrict_directory(root)` to jedyne zawężenie prywatnego katalogu (profil qBittorrenta, profil przeglądarki):
  `icacls /inheritance:r /grant:r <konto>:(OI)(CI)F`, poza Windows `chmod 0o700`. Katalog musi istnieć. Każda porażka
  (brak `USERNAME`/`SYSTEMROOT`, niezerowy kod, brak `icacls`, timeout) to `PrivateDirectoryError`; wołający mapuje
  go na własny błąd domeny z `from`. Plikowy wariant w `local_control.py` jest osobny (tylko ostrzega). `private_dir.py`
- `protect(data)` i `unprotect(data)` szyfrują małe sekrety przez DPAPI bieżącego konta; dane uszkodzone, z innego
  konta albo wywołanie poza Windows to `ProtectedDataError`, nigdy jawny tekst. Rozgałęzia je `sys.platform`, bo
  `ctypes.WinDLL` istnieje w typeshed tylko na win32. `protected.py`
