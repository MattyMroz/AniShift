# setup

Pobieranie, weryfikacja SHA256 i instalacja zewnętrznych binarek z manifestu `external/bin_hashes.json`, plus health-checki.

## Pliki

- `installer.py` — download, weryfikacja SHA256, atomowa instalacja
- `manifest.py` — wczytanie i walidacja manifestu `external/bin_hashes.json`
- `doctor.py` — synchroniczne health-checki (lista `CheckResult`); `check_elevenreader` dostaje silnik z
  `load_user_settings()` i nie uruchamia przeglądarki: brak Chrome FAIL, brak profilu albo ostatnie „nie zalogowano”
  WARN, inny silnik SKIP; zaległe sprzątanie konta w `session.json` daje WARN przy każdym silniku
- `fonts.py` — `install_fonts`: klon (`gh repo clone`) albo aktualizacja (`git fetch` pod limitem sieci, potem lokalne `git merge --ff-only`) prywatnego repo `MattyMroz/fonts` w `external/fonts/`; pusta czcionka dialogów dostaje `video/ITC Officina Sans Std PL - Bold.ttf`; bez dostępu do repo wynik `skipped`, nigdy błąd

## Pułapki

- Off-Windows `ensure_resource` dla `kind=="binary"` to cichy no-op — polega na fallbacku PATH w `binaries.py`. `installer.py`
- Off-Windows `run_setup` oznacza binarki jako `unavailable` („install via your OS package manager"), nie instaluje. `installer.py`
- `_resource_for` mapuje binarkę na zasób po `Path(member.dest).name` z odciętym `.exe` — nazwa pliku docelowego MUSI równać się `Binary.value`, inaczej binarka nie zostanie znaleziona. `installer.py`
- `is_installed` uznaje plik o rozmiarze 0 bajtów za brakujący — pusty artefakt wymusza reinstalację. `installer.py`
- Przerwany download (`cancelled`) NIE jest błędem instalacji — raportowany jako „will retry on next start" i ponawiany przy następnym starcie. `installer.py`
- `check_api_keys` bez skonfigurowanych kluczy zwraca `WARN`, nigdy `FAIL` — brak kluczy nie oblewa doktora. `doctor.py`
- `_live_chunks` czyta `iter_raw()` bez rozmiaru kawałka, bo z rozmiarem serwer sączący po bajcie nie oddaje sterowania i pobieranie wisi mimo limitu 30 s na odczyt. `installer.py`
- `gh` i `git` nie dostają potoku na wyjście, tylko plik, bo ich procesy potomne trzymają potok otwarty po zabiciu głównego procesu i limit czasu nie działa. `fonts.py::_run_contained`
- `gh` i `git` biegną pod pomocnikiem, który woła `contain_children()`, bo sam `kill()` zostawia ich procesy potomne; śmierć pomocnika kończy całe drzewo. `fonts.py`
- Pomocnik startuje na Windowsie z `sys._base_executable`, bo `python.exe` środowiska wirtualnego, ubity limitem na starcie, zostawia wstrzymany proces potomny. `fonts.py::_run_contained`
- `git fetch` ma `--prune`, bo bez niego gałąź usunięta na serwerze zostaje w klonie, `git merge` nie ma nic do zrobienia, a wynik mówi „gotowe” bez aktualizacji. `fonts.py::_update`
- Folder roboczy klonu zakłada `git`, nie `TemporaryDirectory`, bo ten zawęża prawa dostępu, a gotowy klon by je zachował. `fonts.py::_clone`
- Błędu certyfikatu szukasz w `__cause__` i w `__context__`, bo httpcore zgłasza swój błąd przez `from None`. `installer.py::_untrusted_certificate`

## Konwencje

- Path-traversal sprawdzany dwukrotnie: przy ładowaniu manifestu (`_parse_member`) i po `resolve()` w `extract_members`. `manifest.py`, `installer.py`
- Download i ekstrakcja używają `TemporaryDirectory` na woluminie `dest_root`.
  Dopiero po SHA256 pliki trafiają do celów przez atomowe `Path.replace`, bez
  wcześniejszego unlink sprawnej binarki. Atomowość dotyczy każdego pliku,
  nie transakcji obejmującej cały zasób. `installer.py::install_resource`
- Ponawia tylko `run_setup` (`_download_repeatedly`), a `ensure_binary` i `ensure_resource` mają jedną próbę, bo rezydent trzyma przy nich blokadę klienta torrentów, z ponawianiem 134 s zamiast 30 s przy milczącej sieci. `installer.py`
- Ponawiany jest tylko błąd przejściowy (`_is_transient`: zerwane połączenie, limit czasu, 408, 429 i każdy kod od 500, także 618 magazynu GitHuba po wygaśnięciu odnośnika), a każda próba zaczyna od adresu z manifestu i od zera. Zła suma daje jedno ponowne pobranie. `installer.py`
- Nie używasz tu `NETWORK_RETRY` z `utils/_retry.py`, bo ponawia błędy dysku, nie zna zerwanej odpowiedzi (`RemoteProtocolError`) i nie słucha `cancel`; zamiast tego `RETRY_WAITS_S`, wspólne dla `installer.py` i `fonts.py`.
- Klon czcionek powstaje w `external/fonts-*.tmp` i trafia do `external/fonts/` dopiero cały, bo katalog z `.git` uchodzi za gotowy klon. `fonts.py::_clone`
- `wait(..., timeout=_WAIT_POLL_SECONDS)` w pętli zamiast blokującego `wait` — by Ctrl+C był responsywny na Windows. `installer.py`
- `size_bytes` odrzuca `bool` osobnym `isinstance(..., bool)` (bool jest podtypem int). `manifest.py`
- `sha256` z manifestu wymuszany na lowercase przy parsowaniu. `manifest.py`
- `_MAX_PARALLEL=2` — równoległe pobieranie ograniczone do 2 zasobów naraz. `installer.py`

## Decyzje

- Doctor to jeden płaski, synchroniczny moduł (bez `doctor_checks/`, bez async). `doctor.py`
- `source` w manifeście to tagged union po `source.type`; dziś tylko `url`, nowe źródło dodaje literal + fetcher, nie nową strukturę. `manifest.py`
- Dwa wejścia instalacyjne: `ensure_binary`/`ensure_resource` (leniwe, jedna binarka, rzuca) vs `run_setup` (bulk, równolegle, błędy jako wpisy raportu, nigdy nie crashuje). `installer.py`
- `ensure_binary` jest wspólnym leniwym wejściem przygotowania narzędzi. Produkcyjne
  discovery używa `show_progress=False`, żeby instalator nie tworzył drugiego
  renderera. Opcjonalne `progress` dostaje przyrost bajtów, a `cancel` jest callable
  zwracającym bool; setup nie importuje warstwy application. `installer.py`
- Manifest obsługuje `zip`, surowy plik, `7z` i `nsis`. Prywatny qBittorrent jest wyciągany
  ze zweryfikowanej dystrybucji przez własne narzędzia 7-Zip, bez uruchamiania instalatora
  systemowego. Binarki i helpery pozostają w `external/bin/`. `manifest.py`, `installer.py`
