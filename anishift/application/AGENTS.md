# application

Czysta warstwa produktu i use case'ów współdzielona przez CLI i testy.

## Kierunek zależności

- `artifacts.py`, `control.py`, `intents.py`, `planning.py`, `selection.py` i `planner.py` nie importują I/O,
  `anishift.services`, `anishift.config` ani CLI.
- Kontrolowane I/O należy do `discovery.py`, `inspection.py`, `publisher.py`, `sessions.py`, `watch_state.py`,
  handlerów, fasady `service.py` i `acquisition.py`. `acquisition.py` używa wstrzykniętych protokołów
  `TorrentSource`/`TitleCatalog`/`TorrentClient`; typy z `services.torrents`/`services.catalog` importuje tylko pod
  `TYPE_CHECKING`, poza czystymi `season_hint`/`strip_season`, adapterem referencji Nyaa i rekonstrukcją `Release`
  dla jawnego ponowienia. `library.py` importuje tylko czyste funkcje `services.torrents.names` dla `library_label`
  i `series_title`. Decyzje produktowe zostają w plannerze; staging publikuje `scheduler_runtime.py`.
- Rdzeń nazwy pobranego odcinka składa wyłącznie `library.episode_file_stem` (`products.episode_stem`) z faktów
  `AcquisitionService.episode_name`, raz przy rezerwacji publikacji na puli transferów; nazwy z torrenta nie nazywają
  zestawu z kluczem odcinka, a zarezerwowana nazwa się nie zmienia. Odcinek bez nazwy czeka w stagingu: tytuł, z którego
  nic nie zostaje, zgłasza się od razu, a milczenie katalogu po `NAME_NOTICE_S` to jedna awaria wszystkich czekających
  odcinków, do pierwszej odpowiedzi (`_report_unnamed`).
- Nazwy trwałych produktów pochodzą wyłącznie z `products.py`; nikt inny nie zapisuje literałów `.pl`, `.spoken.pl`,
  `.displayed.pl`, `.pl.mkv`, `.pl.mp4` ani `.m4a`.
- CLI używa publicznej fasady `anishift.application`, nie wewnętrznych helperów I/O ani schedulera.
- Oczekiwany konflikt wejścia to `PlanProblem`; `PlanningError` oznacza uszkodzony kontrakt albo graf.

## Owner i stan rezydenta

- `AutomationOwner` (`automation.py`) jest jedynym autorem `WatchState`: wątek `anishift-owner` zdejmuje polecenia z
  kolejki, `preview` idzie na pulę `anishift-owner-io` (`set_auto` nie czeka na skan). Pętla śpi na kolejce bez
  timeoutu — bezczynny rezydent nie pracuje.
- Polecenie mutujące zapisuje stan RAZEM z `CommandReceipt` PRZED pozytywną odpowiedzią; nieudany zapis to `INTERNAL`
  bez skutku, powtórzony `command_id` zwraca zapisany wynik. `start` zapisuje `ProcessingRequest` z receipt przed
  `submit_plan`; późniejsza awaria daje `FAILED`, a ponowienie ten sam `run_id`.
- `RunJournal` zapisuje pozostały graf i potwierdzenia publikacji; niepewne operacje zdalne po przerwaniu (awaria,
  zabicie procesu) wymagają jawnego wznowienia, bez automatycznego powtarzania opłat. Wyjątek: task przerwany przez
  zamknięcie rezydenta kończy się po anulowaniu, więc nie jest niepewny i wznawia się sam (przerwane wywołanie płatne
  idzie od nowa). Gdy zapis `interrupted` zawiedzie, znak `inflight` zostaje i obowiązuje jawne wznowienie.
- Plan nie niesie ustawień. Każdy task czyta je w chwili startu: koordynator przy wysłaniu bierze jeden snapshot
  `run_settings()`, liczy z niego klucz zasobu (`scheduler_contracts.resource_key`), limit i znak `inflight`
  (`is_remote`), a handler dostaje ten snapshot; task w toku kończy na swoim, każdy nierozpoczęty bierze bieżące,
  także w trwającym runie. Zmiana preferencji w `AppService` budzi koordynatora (`refresh`).
- Zlecenie, którego każdy nieudany task ma kod z `control.TEMPORARY_FAILURES`, owner przy włączonym Auto powtarza sam
  po 10, 30 i 60 minutach (`with_planned_retry`, `planned_retry`). Plan stoi w `ProcessingRequest.problem`, a zużyte
  powtórki to `attempts - generation`: jawny start zrównuje oba pola, powtórka podnosi tylko `attempts`, a wznowienie
  po przerwaniu żadnego (liczbę przerwań niesie zdanie `with_interruptions`). Powiadomienie o niepowodzeniu wychodzi z
  `_record_completion`, gdy powtórki nie ma.
- Grupa należy do ostatniego zlecenia na liście `WatchState.requests`, które ją wymienia. Miejsce pilnuje tylko
  `record_request`: powtórka, wznowienie i koniec zostawiają zlecenie na miejscu, jawny start przesuwa je na koniec,
  ale nie za nowsze zlecenie, które wzięło jego ukończoną grupę. Nie porównuj `accepted_at`, bo powtórka go odnawia.
- Powtórka bierze tylko grupy nieudane, bez nowszego zlecenia i z tymi samymi plikami (`_resume_scope`). Grupa
  ukończona zostaje w zleceniu, ale gdy zniknęła, traci dowody plików w dzienniku i nie wchodzi do planu
  koordynatora. Porzucony plan powiadamia, gdy pliki nieudanej grupy nadal istnieją.
- Odmowa zapisu stanu na końcu runu wraca przez `_retry_save`; do udanego zapisu run zostaje w `_pending`.
- Nieudany odczyt biblioteki oddaje swoje pliki następnemu (`_return_changes`), a wyjątek przy automatycznym starcie
  jednej grupy nie przerywa pętli ownera ani pozostałych grup.
- Awaria, która wstrzymuje wszystkie odcinki naraz, daje jedno powiadomienie (`_report_outage`): biblioteka albo
  narzędzia po trzecim nieudanym odczycie z rzędu, klient po `CLIENT_OUTAGE_NOTICE_S` nieudanych odczytów przy
  przyjętych pobraniach, brak klucza usługi albo głosu od razu. Klucz z `_OUTAGES` stoi w `notified` do pierwszego
  udanego odczytu, a przy usłudze do uzupełnienia ustawienia albo zmiany silnika, więc restart w trakcie awarii go nie
  powtarza.
- `ToolsUnavailableError` znaczy, że zawiodło narzędzie, nie plik: FFmpeg albo MKVToolNix nie dało się pobrać ani
  uruchomić. Krok z `BINARY_NOT_FOUND` czeka na samoczynną powtórkę, a owner od razu czyta bibliotekę ponownie, bo ten
  odczyt instaluje brakujące narzędzie; w czasie awarii narzędzi powtórka, której następny krok ich potrzebuje, stoi i
  nie zużywa prób. Awarię kończy tylko pełny odczyt, nie odczyt samego `ready/`.
- Brak klucza usługi albo głosu ElevenLabs to blokujący `PlanProblem` (`SERVICE_PROBLEMS`, z
  `RunSettingsSnapshot.service_problems`), więc odmowa przychodzi przed płatnym krokiem. Zlecenie niedokończone czeka wtedy jako `PAUSED` albo na swojej powtórce
  (`_held_runs`) i rusza samo po `reload_settings`.
- Problem usługi (klucz, głos) dopisuje `_with_service_problems` dopiero do gotowego grafu i tylko dla kroków, których dziennik
  nie ma w `done` (`replan(done=...)`, `planning.finished_steps`), bo odmowa za krok już opłacony zatrzymywała pracę.
- Wznowienie, którego nowy plan jest zablokowany, nie zapisuje dziennika: `journal.persist()` z takim planem kasuje
  listę `done`, czyli opłacone kroki, i zlecenia nie da się już dokończyć.
- Wideo, które Auto wzięłoby, gdyby miało napisy, i któremu brakuje zamówionego produktu, daje jedno zbiorcze
  powiadomienie po `SUBTITLE_NOTICE_S` bez kolejnego takiego pliku; czas liczy się od nowa, bo kopiowanie trwa.
- Ponowienie (P) i wznowienie po restarcie to jedna droga: `AppService.replan` planuje zapisane intencje
  niedokończonych grup na bieżących ustawieniach (tylko z plików przyjętych w checkpoincie; grupa skończona zostaje z
  checkpointu), a `RunJournal.rebase` (`recovery.rebase_plan`) zostawia z listy `done` checkpointu tylko krok, który
  świeży plan ma identyczny (bez `depends_on`) i którego wejścia są źródłami albo wynikami zostawionych kroków. Nagranie
  z manifestem, którego nie da się odczytać, a potrzebuje go pozostały krok, nie jest gotowe i powstaje od nowa. Bez
  zmiany ustawień wynik równa się dziennikowi; zmiana profilu audio robi od nowa MIX i dalej, zmiana języka extract i
  dalej, zmiana modelu czy silnika niczego gotowego nie unieważnia. `_admit` rebazuje dziennik ponownie z
  `_Preview.fresh`, a `STALE_PREVIEW` porównuje tylko taski. Zmiana ustawienia kształtującego graf
  (`audio_output_profile`, priorytety języków) przy `reload_settings` pauzuje aktywne runy (`pause_run`): taski w toku
  kończą, run kończy się `PAUSED` i wraca przez tę samą drogę.
- Rezerwacje należą do sesji klientów jednej instancji: owner porzuca je przy wczytaniu stanu (także gdy zapis
  sprzątania zawiedzie) i po rozłączeniu panelu, które unieważnia też podglądy.
- Zdarzenia plików scalają się w jednym powiadomieniu; ponad 4096 ścieżek zastępuje pełne uzgodnienie. Inspekcja w
  puli I/O, decyzja o Auto po stabilizacji. Zmiana źródeł lub produktów unieważnia podgląd grupy; aktualność
  sprawdza `source_fingerprint` (kilka `stat`), nie pełny `discover()`.
- Sygnał zakończenia omija zapis receipt i zawsze zaczyna drain, nawet gdy zapis stanu zawodzi. Pętla kończy się
  dopiero przy `_drained` (brak aktywnych runów, nierozliczonych zleceń, dopuszczeń pobrań i wyników z puli I/O);
  samo `active_run_ids()` nie wystarcza, bo run znika z rejestru fasady przed zapisem stanu końcowego.
- `shutdown` zamyka dopuszczanie tasków i przerywa aktywne: `drain` anuluje osobny token każdego wysłanego taska
  (rodzicem jest token runu), handler kończy się jak przy anulowaniu, task dostaje `CANCELLED` „Interrupted by
  shutdown”, a cały run `paused` → `RequestState.PAUSED`, wznawiany sam przy następnym starcie. Przerwanie czyści znak
  `inflight` w `RunJournal` (`interrupted`), więc recovery nie uznaje go za niepewną operację zdalną. Task, który mimo
  przerwania zwrócił wynik, jest zatwierdzany normalnie; gotowy wynik nie przepada. Anulowanie
  użytkownika (X) anuluje token runu i zostaje `CANCELLED` (blokuje Auto); `pause_runs` niczego nie przerywa. Staging
  zatrzymanych runów jest chroniony przed cleanup. `scheduler.py`, `recovery.py`, `service.py`, `sessions.py`
- `ProcessingRequest` zachowuje `GroupIntent` i `RebuildRequest`, nie ustawienia; stare zlecenia bez `intents` się
  wczytują. Ścieżkę produktu lektora daje plan z dziennika (profil zmiksowanej narracji). `ACCEPTED` może obejmować
  wykonujące się taski; aktywność dowodzą publiczne zdarzenia postępu, `run_progress` ma też próby terminalne.
- `recipe_update` zmienia tylko zwalidowaną różnicę i zapisuje receipt z `WatchState.recipes`. Video to `AutoPreset`,
  subs dziedziczy po video, cover po audiobook. Podgląd utrwala preferencje receptury z planem; dopuszczenie i
  recovery nie przepisują starszego planu bieżącymi preferencjami.
- `AutomationPolicy.effective_auto`: globalne wyłączenie wygrywa, inaczej najbliższy jawny wyjątek katalogu w górę do
  roota (`""`). Rezerwację kluczuje `group_id` (`fingerprint` tylko unieważnia podgląd), marker ręcznej obsługi —
  `(group_id, source_fingerprint)`, więc publikacja produktu nie unieważnia decyzji użytkownika. `control.py`
- Pauza (`auto_enabled == False`) blokuje powtórki i automatyczne dopuszczenie przez `set_background_admission`, nigdy
  `pause_runs`; pracy użytkownika nie odrzuca (Start, Ręczny, ponowienie, ponowne pobranie, D). Pobranie jest ręczne,
  gdy `AcquisitionConfirmation.manual` dowodzi pochodzenia USER bez subskrypcji albo jawnego ponowienia; ręczne
  transfery, partie, metadane, selekcja i publikacja trwają w pauzie, a ich pliki idą z `explicit=True`,
  `automatic=False`. Sam priorytet USER świeżego pliku nie zwalnia z pauzy. Wznowienie zachowuje deduplikację i
  restartuje tylko automatyczne transfery wstrzymane pauzą.
- Klasyfikacja ponowienia należy do ownera: wznowienie zachowuje cały zakres, lokalna przebudowa idzie do Ręcznego,
  ponowne pobranie zapisuje skorelowany zamiar przed wysłaniem. `AcquisitionConfirmation` zachowuje tylko
  zweryfikowane liczbowe ID Nyaa i oryginalny tytuł; URL odtwarza `services/torrents/nyaa.py`.
- `WatchStateStore` zapisuje atomowo (`state.json.tmp` + `fsync`, czytelny `state.json` zostaje dowiązaniem twardym
  `.bak`, kopią bajtów tylko bez dowiązań, potem `replace`); hooki testów na `os.link` reagują tylko na dowiązania publikacji, nie na `state.json*`.
  Pola pydantic kodują `encode_view`/`decode_view` z buforowanym adapterem; `TypeAdapter` na wywołanie kosztuje ~1 ms.
  Uszkodzony JSON, nieznany klucz i nieobsługiwana wersja dają `ConfigError`, nigdy pusty stan; brak pliku to stan
  domyślny. Produkt czyta tylko `WATCH_STATE_SCHEMA_VERSION`; inna wersja to `ConfigError` z poleceniem
  jednorazowego skryptu migracji. Kod produktu nie migruje starych schematów: nowe pole to podbicie
  `WATCH_STATE_SCHEMA_VERSION`, walidator i jednorazowy skrypt w `scripts/tmp/`, który przenosi dane właściciela.
  Trwałe ścieżki przechodzą `require_relative_paths`. Nie usuwaj dowodów recovery (downgrade). Testy:
  `test_watch_state.py`.

## Lista MyAnimeList

- `mal_list/` należy do rezydenta: `MalList` jest jedynym autorem kopii i kolejki, a `ListCommands` tłumaczy
  polecenia `list_*`. Panel (`cli/interactive/mal_list.py`) i `anishift list` pytają przez IPC i nie czytają jej
  plików.
- Nowe pole tytułu MAL podbija `ListCopy.schema_version`: starą kopię rezydent czyta z MAL od nowa. Wersja kolejki
  zostaje, bo zmian w niej nie da się odtworzyć, więc nowe pole musi mieć wartość domyślną.
- Polecenia `list_change_many`, `list_add_many` i `list_remove_many` zapisują kolejkę raz: jeden zły wpis odrzuca całość
  i jest nazwany w `details["mal_id"]`. Odpowiedź `ListChanged` niesie wpisy przed zmianą i po niej, z których panel
  cofa zmianę.
- Regułę statusu (`+` wznawia, ostatni odcinek kończy, `−` z Obejrzanych wraca do Oglądam) trzyma tylko
  `mal_list/rules.py`; panel liczy z niej to, co pokazuje przed odpowiedzią.
- Zmiana, która nie jest wartością podaną wprost, niesie warunek (`rules.queued`): `+` i „obejrzane” tylko podnoszą liczbę
  (`Edit.at_least`), a `−`, cofnięcie i dodanie tytułu działają tylko na stanie, który widział właściciel (`Edit.guarded`),
  bo bez warunku panel z listą sprzed kilku minut kasował to, co właściciel zmienił na telefonie. Warunek sprawdza tylko
  `merge.compared`. „Obejrzane” po czekającym usunięciu działa jak dodanie tytułu, bo porównanie liczby z wpisem, który
  miał zniknąć, po cichu gubiło usunięcie.
- Ukrycie tytułu spoza listy niesie `outside` w `list_remove_many`: gdy wpis jest już na liście, polecenie odpada, bo
  zwykłe usunięcie skasowałoby to, co telefon dodał przed chwilą.
- Co AniShift pobrał i subskrybuje, owner podaje liście jednym `MalList.follow(local_entries(...))` przy publikacji stanu;
  lista tylko to pokazuje i nigdy nie zmienia przez to wpisów. `local_entries` (`mal_list/local.py`) trzyma numery
  odcinków w obrębie wpisu AniList, bo sezon i numer z Biblioteki to numeracja serii; Biblioteka niesie ten sam numer
  w `LibrarySet.entry_episode` (brak = plik dodany ręcznie).
- Pary numerów AniList i MyAnimeList zna tylko `mal_list/ids.py` (`config/mal/ids.json`), a pyta o nie ARM. Pytania w tle
  idą na wątku listy po czekających zmianach i ogłaszają się raz na serię (`_read_facts`); pytanie wywołane klawiszem
  (`list_pair`, `list_watched`) biegnie na wątku połączenia z terminem `_KEY_WAIT_S`, żeby wstrzymana kolejka nie trzymała
  klawisza. Nieudane pytanie idzie na koniec (`_failed_facts`), a parę starszą niż 30 dni rezydent sprawdza w tle ponownie.
- Tytuł spoza listy to `ListRow` z `listed=None`: dokłada go `_outside` dopiero po pierwszym odczycie listy, bo wcześniej
  każdy pobrany tytuł wyglądałby na brakujący. Usunięcie wpisu, także na stronie MAL, stawia znacznik `Ids.hidden`, a
  `hide=False` w `list_remove_many` (cofnięcie dodania albo ukrycia) go zdejmuje. Znaczniki należą do konta i znikają z
  jego zmianą.
- Nowe polecenie, które zmienia listę, dopisujesz do `_CHANGE_KINDS`, bo tylko one zapamiętują odpowiedź i powtórzone
  nie liczą się drugi raz.

## Biblioteka, gotowe wyniki i historia

- Powiadomienie o wyniku wynika z zapisanego ukończenia i pochodzenia, nigdy z samego `GROUP_FINISHED`; `notified`
  chroni jednokrotną ofertę. Callbacki sprawdzają bieżące potwierdzenia i tożsamość plików, nigdy Historię; nie
  czekają na blokadę discovery fasady na wątku ownera.
- `history.py` to nieautorytatywny JSONL ownera (30 dni); awarie nie zmieniają dopuszczenia, deduplikacji ani
  recovery. Naprawiany jest tylko urwany ogon; uszkodzony środek daje odmowę odczytu Historii.
- `project_library` pokazuje każdy zestaw w `ready/` (z podfolderami) z produktem głównym (`main_product`): bez
  rekordu jako zestaw o `set_id` = `group_id` grupy, a zestaw z rekordem przeniesiony lub przemianowany w `ready/`
  (`_moved_sets`) pod `set_id` rekordu, dopasowany po rozmiarze i mtime potwierdzonego wyniku głównego. Wynik główny
  takich zestawów stoi na końcu `files`, bo Del rzutuje zestaw przed każdym plikiem, a bez niego zestawu nie widać.
- `ReadyStore` przenosi grupę do `ready/` wyłącznym dowiązaniem i usunięciem starej nazwy na tym samym woluminie; znany
  torrent musi wcześniej zwolnić pliki, blokada relokacji chroni oba ID grupy przed Auto. Nie przenoś plików z renderera.
- Odcinek wiąże z pobranym zestawem `downloaded_episodes` (`EpisodeAssignment.group_id` = `ReadyGroup.set_id`).
  `LibrarySet.series/season/episode/anilist_id/entry_title/title_source` dokłada `name_series` przy emisji, nigdy w
  zapisanym stanie. Seria to łańcuch `PREQUEL`/`SEQUEL` z jednego zbiorczego `library_graph` (po 50 ID, najwyżej 4 rundy)
  i czystego `library_series`; daje nazwę serii i numer sezonu, a `entry_title` to tytuł wpisu (sezonu), pod którym
  Biblioteka grupuje zestawy. Wiersze Przetwarzania (`_download_materials`, zlecenie grupy z `ready_groups`) niosą
  `anilist_id/series/entry_title/season/episode` z tego samego `episode_entry`; `library_entries` obejmuje każde
  zamówione pobranie, także w toku, więc seria jest znana przed gotowym wynikiem. Zestaw ręczny (`hand_key`) owner szuka raz
  (`recognize`: dokładnie jeden kandydat z aliasem równym tytułowi z nazwy w tym samym sezonie, żaden
  remake z rokiem ani wpis o mniejszej liczbie odcinków); inaczej zostaje `name`. Wynik (wpis albo brak dopasowania)
  trafia do `recognition.json` obok `state.json` (`load_recognized`/`save_recognized`, zły plik = pusta pamięć), który
  owner czyta w konstruktorze. Nowe tytuły idą aliasowanym zapytaniem (`search_many`, najwyżej `SEARCH_BUDGET` aliasów
  razem ze skróconymi powtórkami, bo każdy alias kosztuje punkt limitu AniList 30/min) na własnym wątku
  `anishift-owner-recognition` (nie w puli I/O, na której czeka usuwanie i Ctrl+Z) po końcu przerwy AniList
  (`RequestControl.cooling`). Tytuł spoza budżetu albo z nieudanego zapytania nie wraca w wyniku i niczego nie
  zapisuje; owner szuka go w następnym wyszukiwaniu, najwcześniej `RECOGNITION_RETRY_S` po poprzednim. Serie i okładki żyją tylko w pamięci ownera. Okładki (`_request_covers`) pobiera owner w
  puli I/O do katalogu podanego przez `run_resident(cover_dir=...)`; bez katalogu (testy) okładek nie ma. Snapshot
  `covers` to ID z plikiem w cache. Przed pierwszą pełną inwentaryzacją (`_library`) owner publikuje każdą okładkę
  z dysku (odczyt przy starcie `serve`), potem tylko te z `_cover_entries`. Pobiera i trzyma tylko `_cover_entries`:
  zestawy Biblioteki, które panel pokazuje (`_shown`, ta sama reguła co `_status`) albo Ctrl+Z przywróci
  (`restorable_deletions`), wiersze Przetwarzania, subskrypcje, wyniki wyszukiwania sesji; nigdy samą historię
  pobrań. Po tej inwentaryzacji i przy każdym tytule, który z nich wypadł, jedyny sprząta `config/covers/` w puli I/O
  (`prune_covers`: jpg spoza zbioru, `.six` bez jpg albo innej `COVER_ENCODING`, ich `.tmp`; skasowany `.tmp` zwalnia
  ID do ponownego pobrania; plik, którego nie dało się usunąć, czeka na następne sprzątanie), a po każdym udanym
  sprzątaniu sprawdza zbiór ponownie, bo mógł się zmienić w trakcie.
  Testy: `test_library_series.py`.
- Usuwanie z Biblioteki pomija pobranie tylko w `COMPLETE` z receipt managera dowodzącym zwolnienia (odczyt w puli
  I/O, ponowne sprawdzenie przed przyjęciem). Undo zapisuje przyjęcie `PendingDeletion.restore` i start każdego
  pliku przed skutkami natywnymi; `DeletionRestore.unsettled` chroni nierozstrzygnięte skutki po restarcie.
  `recycler`/`restorer` to fabryki sesji: jeden proces pomocniczy na zestaw. Jeden zapis na plik: wynik poprzedniego
  pliku idzie razem ze znakiem `inflight` następnego, przed jego skutkiem; wynik ostatniego ma osobny zapis, a
  przerwanie pętli zapisuje wynik, który już zapadł. Awaria między skutkiem a tym zapisem zostawia plik `inflight`,
  czyli niepewny po restarcie. Polecenia usuwania i każdy krok rzutują tylko swój zestaw
  (`_projected_set`), nie całą Bibliotekę. Zdarzenia plików zestawu w toku czekają na jego rozliczenie
  (`_operation_files`), które zgłasza je ponownie. Koniec usuwania i przywracania rzutuje Bibliotekę z
  `library_inventory()` przed publikacją, więc wiersz znika i wraca w tej samej klatce. Test liczby zapisów:
  `test_library_undo.py`.
- Usuwanie przerywa tylko zmiana tego zestawu (`DeletionStop` w `deletions.py`), z wpisem w logu i polem `problem`
  usunięcia. Folder z `modified_paths` nie oznacza zmiany plików w nim, bo system zgłasza go po każdym zabranym pliku;
  pełny przegląd i inne pobrania też nie przerywają, bo przed każdym plikiem owner czyta jego tożsamość z dysku.
- Kosz i polecenia usuwania mają własne pule (`_recycle_pool`, `_deletion_pool`), bo wolny Kosz albo sieć w `_pool`
  zatrzymywały odpowiedź na następne Del.
- Odmowę Kosza ponawia tylko powód `recycle_held` (plik otwarty w innym programie, bez skutku); wyniku niepewnego nigdy.
- Ctrl+Z cofa najnowsze Del swojej zakładki (`owner_actions.latest_action`): pliki przywraca, a anulowane pobranie
  zamawia ponownie z zapisanego wyboru przez `_admit_episode`; anulowane zlecenie oddaje panelowi do P (`retry_groups`).
  Kolejność usunięć i anulowań daje kolejność `command_receipts`. Próba cofnięcia anulowania zapisuje `UNDONE_BATCH` także
  po odmowie, więc następne Ctrl+Z idzie dalej wstecz dopiero po podaniu powodu.
- Ctrl+Z jest wielopoziomowe i cofa całe Del naraz: `latest_deletions` bierze najnowsze usunięcie do przywrócenia i
  każde inne do przywrócenia z tej samej partii. Partię (`DELETION_BATCH`) panel wysyła z każdym `deletion_start`
  jednego Del, a owner zapisuje ją w wyniku receipt tego polecenia (`deletion_batches`), nie w `PendingDeletion`, więc
  `state.json` nie zmienia schematu; usunięcie bez partii jest partią jednoelementową. Jedno `deletion_undo` zapisuje
  zamiar przywrócenia wszystkich usunięć partii jednym zapisem i odmawia w całości, gdy któreś ma konflikt; każde
  przywraca osobny proces pomocniczy. Pomijane są usunięcia już przywrócone (`restore.completed`), niewysłane do Kosza
  i te, których plik zniknął z Kosza (`restore_gone`: odmowa `restore_receipt_missing`, `RestoreOutcome.gone`; taki plik nie trzyma
  `unsettled`, bo worker odmawia przed jakimkolwiek skutkiem), więc nieprzywrócona reszta partii wraca przy następnym
  Ctrl+Z, a potem kolejne `deletion_undo` cofają poprzednie partie.
  Historia obejmuje jedno uruchomienie rezydenta: start ownera i każdy `_save` przycinają `control.retain_deletions`
  do usunięć tej instancji (`instance_id`), przejętych (`_adopted_deletions`: cała partia, którą Ctrl+Z cofnąłby tuż przed
  startem, i każde, którego przywracanie ta instancja zaczęła) oraz nierozliczonych: wykonywanych, przywracanych lub
  ponawialnych, ze skutkiem `inflight`/`uncertain` albo z nierozstrzygniętym przywracaniem. Innych sekcji nie
  przycinaj: zlecenia wskazują potwierdzenia produktów i blokady Auto, pobrania chronią deduplikację, receipt niosą
  fakty partii i idempotencję.

## Pobieranie odcinków

- Anulowanie właściciela to `requested_action=cancel` z `action_id` obecnym w `command_receipts`
  (`cancelled_transfers`); automat zamyka próby tym samym działaniem bez receipt. Cel subskrypcji dostaje wtedy powód
  `OWNER_CANCELLED`, przez który żadne sprawdzenie go nie szuka, dopóki jawne zamówienie nie ustawi `MANUAL`.
- Po anulowaniu właściciela pliki ze stagingu tej operacji i niedokończonej publikacji idą do Kosza (`recycle_staging`),
  nigdy trwale; pliki próby zamkniętej przez automat zostają. Nazwa z workspace idzie tylko ze stemplem naszej kopii, a
  plik, który został, dostaje wiersz `cancelled_left` (`_cancelled_names`), bo Auto go nie zaczyna (`_file_origin`).
- Komplet plików w workspace zapisuje `_hand_off` bez względu na `requested_action`, bo publikacja jest faktem, którego
  późniejsze anulowanie nie cofa; bez tego zapisu pliki zostawały bez wiersza.
- Pobrania nieudane przed anulowaniem wymienia receipt (`FAILED_BEFORE`), a Ctrl+Z je pomija.
- To, co zostało na dysku, zbiera `_left_files`, a `_tell_left_files` wysyła jedno powiadomienie, gdy skończy się ostatnie
  usuwanie; zatrzymane usunięcie trafia tam tylko bez podłączonego panelu.
- Kontrola po pobraniu subskrypcji (`_check_episode`) odrzuca wydanie z werdyktem napisów `none` (brak ścieżek tekstowych
  albo same szyldy, także niepewnie) przed nazwaniem pliku, również w trybie `record_only`; subskrypcja bierze następne
  wydanie w budżecie prób, właściciel dostaje toast. Rolę ścieżki liczy jedna reguła `selection.subtitle_role`;
  pominięta kontrola (brak sondy lub binarki) nigdy nie odrzuca.
- `episode_identity.py` posiada zamrożoną klasyfikację tożsamości; `episode_selection.py` jej czysty builder wejścia,
  projekcje, fakty wydań i ranking. Produkcja przekazuje tylko `target` i `candidate`; cel buduj z pełnego
  `FranchiseGraph` i surowych odcinków ani.zip, nigdy z wyświetlanej franczyzy. Zmiana klasyfikacji: minimalny
  przypadek w `tests/fixtures/acquisition/identity-regressions.json` i procedura
  `docs/work/08-acquisition/plans/07-episode-identity-integration.md` §10.6; zmiana golden wymaga niezależnego review. Nigdy nie zamieniaj
  wyjątku programistycznego w niepewny werdykt.
- `AcquisitionService.franchise/episodes/offer` to odczyty katalogu przez IPC ownera, bez przyjęcia i receipt; awaria
  harmonogramu zachowuje mapowanie z ostrzeżeniem. Reguły sugestii: `test_episode_selection.py`, `test_acquisition.py`.
- Tytuł odcinka to wyłącznie `ListedEpisode.title` z `AcquisitionService.episodes()`: tylko tam `fill_episode_titles`
  dokłada angielskie tytuły TVmaze (pamięć rezydenta, nigdy mapowanie, `raw_episodes`, `state.json` ani H1);
  `read_listing` i automat nie pytają TVmaze.
- `admit_episode` to synchroniczna bramka: jeden zapis `ADMITTED` z receipt, bez skutków w qB; wysyłkę przejmuje
  cykl transferów. Nowy klucz dołącza do jedynego aktywnego transferu selektywnego swojego hasha, po
  `COMPLETE`/`FAILED` dostaje nową operację. Przed ponownym dodaniem hasha zwolnij poprzedni wpis klienta.
- Konflikt liczy `control.episode_conflict`. `download` nie ma klucza odcinka (brak nazwy pliku przed przyjęciem),
  dostaje `LegacyScope(ID, numer lokalny)`; offset odejmuje się tylko od surowego numeru bez sezonu.
- `episode_download` zapisuje receipt partii przed odczytem źródeł, każde przyjęcie ma własny receipt; restart
  oznacza niedokończone partie jako przerwane. Autorytatywne są trwałe receipt, nie zdarzenie `episode_batch`. Pola
  `reason` zostają `str`, bo historyczne receipt mogą mieć dowolną wartość. `episode_commands.py`
- Oferta: jedna na sesję katalogu, praca w `_active_io`, rewizje trzyma owner. `episode_choose` wybiera przez
  `offer_id/revision/info_hash/path`; zmiana reprezentanta, oceny, konfliktu lub potwierdzeń daje `offer_changed`,
  same seedy i jakość nie. Jawny wybór niepewnego/niezgodnego wymaga osobnego potwierdzenia.
- `episode_states` nie mutuje stanu. `episode_file_choose` czyta świeżą mapę plików, sprawdza rewizję i dokładne
  index/path/size, zapisuje wybór z receipt przed selekcją i po odczycie sprawdza receipt znów na wątku ownera.
  Sprawdzaj rewizję selekcji i przypisanie, nie całe potwierdzenie (sam znacznik czasu nie unieważnia).
- Wybór pliku w `transfers.py`: najpierw liczba plików zgodnych na pełnych ścieżkach (więcej niż jeden = pusta
  selekcja), potem dokładna nazwa, potem jedyny zgodny; `fileIdx` źródła nigdy nie wybiera. Wideo odcinków liczy
  jedno `episode_identity.episode_video_count`, dodatki rozpoznaje `is_extra_path`; towarzyszące wymagają tego
  samego katalogu i stemu. Próba subskrypcji odrzucona przez `metadata_check` zapisuje `EpisodeAssignment.stopped`.
- Cykl selektywny (`AcquisitionService.selective`): `ADMITTED` → trwałe `PENDING_SEND` → `add_metadata` → `ACCEPTED`
  (wyjątek add → `UNCERTAIN`). `UNCERTAIN` młodszy niż `UNCONFIRMED_WINDOW_S` owner dalej uzgadnia z klientem: torrent
  na liście → `ACCEPTED`, `SEND_ABSENCE_S` udanych odczytów bez niego → `FAILED`; odczyt, który zawiódł, zaczyna ten
  czas od nowa. Torrent, który pojawi się do `LATE_SEND_WINDOW_S` po zamknięciu, owner przejmuje, a gdy odcinek ma już
  nowsze żywe zamówienie, zgłasza go raz (`_settle_late_send`); gdy nikt na niego nie czeka (subskrypcja wstrzymana albo
  usunięta), zostaje tylko log. Przypisania z podniesionym `selection_revision` zapisuj PRZED `select_files`;
  `_apply_selection` odrzuca mapę o innej rewizji. Start wymaga potwierdzonej selekcji, niepustego zestawu, stanu
  stop i braku żądanego stop/cancel; wynik workera scala się tylko przy niezmienionym `_selection_basis`, a
  `_may_settle` odrzuca go po stop/cancel z rundy.
- Przed KAŻDYM startem i resume selektywnym owner czyta klienta na świeżo (`_mismatched`: `save_path`, mapa
  index/path/size, priorytety vs `wanted_files`) — cache inspektora nie wystarcza; niezgodność daje
  `_SELECTION_MISMATCH`. Tuż przed startem znów `_may_start_selection`; resume chroni `_mark_sent`.
- qBittorrent gubi priorytety przy wyłączeniu: start ownera i pierwsza udana runda po nieudanej
  (`_recheck_selections`) oznaczają potwierdzone `ACCEPTED` jako `_unverified` i naprawiają przez
  `_apply_selection(restoring=True)` + zwykły start (pauza nadal blokuje nieręczne). Zgubioną selekcję owner
  zatrzymuje od razu, także w stanie przejściowym (`checkingResumeData`), bo po sprawdzeniu klient pobiera z
  zapisanymi priorytetami, czasem całą paczkę. Klient potrafi też po starcie skończyć transfer bez żadnego chcianego
  pliku (`amount_left == 0`, `progress < 1`), choć jego API pokazuje selekcję: `_wants_nothing` łapie to po
  `START_SETTLE_S`, `_restore_wanted` nakłada selekcję i startuje ponownie, a po `_WANTED_RESTORES` próbach tej samej
  rewizji zgłasza `_SELECTION_MISMATCH`.
- Rekord selektywny nie przechodzi w `COMPLETE`, dopóki selekcja nie jest zastosowana i każde przypisanie nie ma
  `handed_off`. Timeout metadanych liczy się w pamięci na próbę; jawne resume zaczyna nową (`restart_idle`). Resume
  bez potwierdzonej selekcji nie wysyła `resume`. `PENDING_SEND` uzgadnia się bez ponownego add, tak jak `UNCERTAIN`.
  Pauza zatrzymuje tylko nieręczne z `applied_revision > 0`. Testy: `test_selective_lifecycle.py`.
- Błąd wyboru plików, inspekcji i publikacji ponawia `StepRetries` według `external_retry_budget` i `retry_delays_s`,
  dopiero potem zapisuje `problem`. Próbę subskrypcji zamyka tylko problem o stałej treści z `_DEAD_PROBLEMS` albo
  `_PUBLICATION_STOPS`; surowy komunikat w `problem` zostawiłby odcinek w miejscu na zawsze.
- Usterka komputera albo klienta nie zamyka próby, bo następne wydanie trafi na to samo: publikacja z problemem z
  `_PUBLICATION_WAITS` wraca co `PUBLICATION_RETRY_S`, a milczący klient (`client_unreachable`) i lokalny `OSError`
  nie zużywają prób selekcji i mają osobne powody powiadomienia. `OSError` bez `errno` przy publikacji rzuca tylko nasz
  kod dla zmienionego pliku, więc to wina wydania.
- Zatrzymanie zamówionego odcinka ogłasza jedno miejsce: `_save` porównuje stan przed i po (`_stop_notices`), więc nowa
  ścieżka tylko zapisuje `problem`, a rekordy sprzed startu nie dają powiadomień.
- Potwierdzony transfer nieobecny w udanym odczycie klienta → `FAILED` `removed_from_client`; `TransferInspector`
  wymaga trzech kolejnych udanych odczytów bez hasha. `protected_assignments` współdzielą konflikty i status;
  usunięcie zwalnia tylko przyjęcia bez publikacji. Obecność hasha w kliencie znaczy `ACCEPTED`, nie kompletność.
- `AcquisitionConfirmation` zapisuje się przed add; niepewne przekazanie blokuje ponowne dodanie hasha i innej wersji
  numeru, zwykłe dopuszczenie chroni każdy zapisany hash. Usunięcie subskrypcji nie usuwa potwierdzenia.
- `acquisition_staging.py` wylicza `tmp/.acquisition/<operation_id>/data` i sprawdza dowiązania przed I/O; nie
  przyjmuje pracy ani nie startuje treści — publikację i cleanup rozstrzyga owner.
- Publikacja selektywna zapisuje zweryfikowane prywatne kopie przed wyłącznymi dowiązaniami do roota. Cleanup wymaga
  zwolnienia przez managera i zgodnej tożsamości oraz skrótu; niedowiedzione oryginały zostają w stagingu, dowody
  kompaktuj dopiero po potwierdzonym braku katalogu operacji, usuwaj tylko pliki manifestu i puste katalogi.
  Ponowienie relokacji ma osobny termin `_ready_retry_at`, nie `_transfers_at`. Testy: `test_selective_publication.py`.

## Katalog wydań i subskrypcje

- Numer odcinka aplikacji to `choice.episode`, nigdy `choice.name.episode`: `read_episode` interpretuje nazwę w
  `SeasonContext`. `season_context` liczy sezony, nie wpisy (`PrequelEntry.cour` podnosi offset, nie indeks).
- `catalog_releases` rozdziela `hidden`, `excluded` i `filtered`; klucz grupy daje `normalize_series`, kolejność grup
  jedno źródło `order_groups` — ekran jej nie powtarza. `matches_title` porównuje zbiory `title_forms`.
- `search_title` ma budżet `MAX_REQUESTS` w żądaniach HTTP (`MAX_GROUP_QUERIES`, `MAX_EPISODE_SPAN`); scalanie po
  `info_hash` casefold, pierwszy wygrywa. Testy: `test_acquisition.py`, `tests/integration/test_search_pipeline.py`.
- Samodzielny 1. sezon bez S/E w ani.zip (`_first_season`) dostaje `first_season_numbering`; sugestią może być tylko
  wydanie zgodne (`EpisodeOffer.derived_numbering`).
- Późniejszy sezon, który TheTVDB liczy dalej w sezonie 1 (`S01E45`), rozpoznaje wyłącznie `own_season` z sezonem z
  `named_season` (tytuły wpisu, także `synonyms`). Cel H1 dostaje sezon wydań i numer lokalny (`S04E09`), zachowuje
  numer absolutny i parę TheTVDB jako drugą poprawną numerację (`COUNTED_NUMBERING`), bo część wydań pisze `S01E45`.
- Nazwa pliku, lista odcinków, Przetwarzanie i Biblioteka pokazują taki wpis tym samym sezonem i numerem lokalnym
  (`S04E09`). Bez zapisanego mapowania (skończona subskrypcja, pojedyncze pobranie) sezon potwierdza zamówienie
  (`OWN_SEASON` w celu H1), a po jego skróceniu nazwa pliku (`_name_numbering`).
- `AniZipMapping` zapisany w subskrypcji i `ListingRead.mapping` zostają surowe, bo zmiana `seasonNumber` między
  odczytami daje `CATALOG_CONFLICT`; numer lokalny nakładasz dopiero na listę odcinków i cel.
- Danych z `as_of`/`catalog_as_of` (kopia z czasu awarii AniList) nie zapamiętujesz jako świeżych i nie utrwalasz z nich
  punktu odcięcia, wycofania celu, statusu katalogu ani końca przeglądu.
- `SeasonContext.index` nie dowodzi numeru sezonu, bo „Part 2” w angielskim tytule 2. sezonu zaniża go o jeden.
- `suggestion` nigdy nie bierze niepewnego wiersza z innym numerem odcinka w nazwie (`RankedCandidate.other_episode`).
- Subskrypcje żyją w `WatchState.subscriptions`; wiersze, limit `MAX_SUBSCRIPTIONS`, kolejność, cele i terminy mają
  jedno źródło `subscription_targets.py`. Nieobsługiwany rodzaj `subscription*` to `UNKNOWN_COMMAND`; mutacja zapisuje
  receipt ze stanem. Fazę celu (emisja, wydanie, PL, brak pewnego wydania, wstrzymanie, wyczerpanie) liczy tylko
  `_target_phase` ownera; wiersz listy niesie `due_state`/`due_reason` z `_episode_status` swojego odcinka, więc
  stan tego odcinka na liście i w widoku odcinka jest ten sam. Stany całej subskrypcji (problem, wstrzymanie,
  `review_pending`, brak terminu) mają na liście pierwszeństwo przed stanem odcinka. Sprawdzenie biegnie w puli I/O, jedno na subskrypcję, z izolacją
  wyjątków; pamięci źródeł są w procesie (restart je czyści). Wybór robi czysty `subscription_choice.choose`.
- `checked_at` zmienia tylko udane sprawdzenie; niedostępność źródeł lub wyjątek jednego celu nie przerywa rundy.
  „Pobierz teraz” (`PolishSkip`) rozlicza tylko snapshot rundy — zegar ani `checked_at` nie dowodzą obsługi prośby.
  Tryb cienia (`subscription_shadow`) tylko proponuje. Każdy `_save` rozlicza cele (`settle_target`); cel spełnia
  dopiero `handed_off`. Próba zatrzymana po metadanych nie wyczerpuje celu; próg podnosi tylko martwa próba. Kontrola
  pobrania (`download_verification.py`) biegnie przed nazwaniem plików, `media_probe` daje `AppService.media_probe`
  (CLI nie importuje `services`). Testy: `test_subscription_owner.py`, `test_subscription_scenarios.py`.
- Powiadomienia subskrypcji mają jeden kanał: trwały `WatchState.notified`, wpis `escalation` w `decisions.jsonl` i
  `_publish_notification`. Klucz trafia do `notified` w tym samym zapisie, publikacja po udanym zapisie. Polskie
  zdania składa jedno `episode_commands.notice_text`. Rejestr decyzji nie zawiera nazw ani URL-i.
- Stara subskrypcja nie ma zdalnego ponowienia z Historii (`legacy_subscription_retry`). Ręczne `download` zapisuje
  receipt i hashe przed wysłaniem.
- `RequestControl` opakowuje wspólny transport HTTP: liczy wywołania, współdzieli odczyty i blokady dostawców; trwałe
  terminy zapisuje owner, callback cooldownu tylko kolejkuje zapis (cooldown po końcu pętli zostaje w pamięci).
  Transport zamyka `cli/watch.py`. `services/http_requests.py`

## Workspace, planowanie i wykonanie

- Discovery skanuje rekurencyjnie, pomija `tmp/` pod rootem, pliki/katalogi od kropki i dowiązania. ID grup i
  artefaktów tylko z normalizowanych ścieżek względnych (katalog + stem; plik w roocie ma płaskie ID); nie używaj
  `hash()` ani losowego UUID. `watch.py` deleguje dostępność źródła do `platform/directory_watch.py`.
- `AppService.discover()` jest serializowane (`_discover_lock`), oczekiwanie sprawdza anulowanie. `WorkspaceInspector`
  trzyma cache niezmienionych grup — nie dodawaj cache w UI; równoległa inspekcja zachowuje kolejność discovery.
  Produkcyjne `discover()` cicho instaluje brakujące narzędzia przez callback z `bootstrap.py` (MKV: MKVToolNix i
  FFmpeg; MP4, audio, audiobook i okładka: FFmpeg; inny TXT i napisy: nic); konstruktory i renderer nie pobierają plików.
- Polecenie IPC `discover` idzie stronami (`workspace_page`, najwyżej pół ramki grup) z rewizją całego workspace;
  owner koduje workspace raz na wersję (`encode_workspace`), a `ResidentSession.discover` składa tylko strony jednej
  rewizji i czyta od nowa najwyżej 3 razy. Nie wracaj do jednej ramki: odpowiedź rośnie z biblioteką.
- `SOURCE` ma `planned_destination == path`, `INTERMEDIATE` nie ma trwałego celu, `DURABLE` dostaje cel przed
  wykonaniem. `AUTO` nie zawiera ręcznych ID; `MANUAL` wskazuje artefakt albo osadzoną ścieżkę, nigdy oba.
- `ExecutionPlan.tasks` w porządku `stable_topological_order()` (grupa `2` przed `10`); każdy artefakt ma jednego
  producenta, plan nie zawiera `MISSING` bez producenta. Worker dostaje `ArtifactSnapshot` i zwraca `TaskResult`;
  mutowalny store zostaje prywatny. `ABSENT` jest poprawne tylko dla nieźródłowego `DISPLAYED_PL` bez ścieżki runtime.
  Samo `DISPLAYED_PL` z obcego SRT albo z obcego źródła z wyjściem SRT planner od razu tworzy jako `ABSENT`
  (ostrzeżenie `displayed_cues_absent`), bo kosztowałoby przekład całego pliku; z lektorem, `FULL_PL` albo polskim
  źródłem bez wymuszonego tłumaczenia rozstrzyga split w runtime, jak w ASS. ABSENT w planie daje notkę w `RunResult`.
- Auto z audio i napisami z jednego MKV planuje jeden `EXTRACT_TRACKS` (jeden `mkvextract --gui-mode`, każdy
  `#GUI#progress` bez uśredniania). LLM równolegle dokładnie do `llm_max_concurrency` — scheduler nie przycina drugi
  raz; TTS jeden plik naraz, poza silnikiem dokumentowym: dla niego `tts_group_jobs` (`_run_settings_snapshot`) to
  `concurrency` profilu głosu, czyli tyle odcinków nagrywa się naraz w całym rezydencie.
- `RunServices` (`runtime.py`) buduje usługi runu leniwie, przy starcie taska, i dzieli je między taski o równej
  konfiguracji (z sekretami czytanymi przy starcie): `TtsConfig → TtsService`, tak samo tłumaczenie, audio i
  kompozycja; zamyka je koniec runu. Dzięki temu limit kart ElevenReadera i `tts_request_concurrency` się nie mnożą.
- Ślad ustawień w produkcie pośrednim pochodzi z kroku, który go zrobił: manifest TTS zapisuje tempo i przyspieszenie
  każdego szyldu (`speed_up_percent`), a MIX czyta je z manifestu; ASS niesie `font_files` czcionki dialogów,
  którą go ułożono (split i publikacja przekazują je dalej),
  a kompozycja dołącza je obok czcionki z ustawień (serwis zostawia tylko użyte). Split przy lektorze zawsze
  pisze kandydatów szyldów; TTS czyta `sign_narration` przy starcie, więc tryb szyldów nie zmienia grafu.
- TTS w `runtime.py`: jeden `FfmpegClipService` jest walidatorem, assemblerem i splitterem `TtsService`. Wiedza
  „silnik czyta dokumentem” pochodzi tylko z `is_document_engine` rejestru TTS: daje `reads_document` handlera
  (łączenie kwestii urwanych i wszystkie kandydaty szyldów w batchu kwestii, czyli jeden dokument na odcinek; silniki
  „kwestia po kwestii” dostają drugi batch tylko z szyldami osiągalnymi po ułożeniu kwestii) i przebieg dokumentu w
  `_tts_config` (współbieżność z profilu jak dla innych silników, bez `asyncio.timeout` schedulera, bo silnik sam
  pilnuje terminu i sprzątania konta; dłuższy `shutdown_deadline_s`). `split_clip` dekoduje nagranie z jawnym `-f mp3`
  (obce bajty na początku zmylą rozpoznanie formatu), czasy ramek bierze z `utils.mp3_frames`, regułę cięcia z
  `utils/pauses.py`; granice bez pauzy idą do logu jako ostrzeżenie z liczbą. Nieudane cięcie albo zły klip
  dokumentu to trwały `TtsRecordingSplitError` jego linii, bez nagrywania dokumentu od nowa. `tts_clips.py`
- `build_narration_manifest` ocenia każdą kwestię osobno, nie status batcha: kwestia bez klipu kończy zadanie
  `ExecutionError` z kodem, treścią i sugestią `SpeechBatchResult.failure` (panel pokazuje tylko
  `context.message`, więc sugestia jest też w treści), szyld bez klipu (pominięty albo nieudany) wypada z manifestu z ostrzeżeniem z liczbą i grupami w
  metadanych `signs_unrecorded`, w obu ścieżkach. `tts_handler.py`
- Szyld, który nie mieści się w żadnej pauzie, `select_signs` przyspiesza razem z całą jego serią (odczyty jednej pauzy
  rozdzielone ciszą do `SIGN_RUN_GAP_MS`) o najmniejszy wspólny pełny procent, ale tylko wtedy, gdy dokończenie reszty
  bez nowego przyspieszania nadal czyta wszystko, co czyta przebieg z 0%. O miejscu decyduje zmierzona długość
  gotowego klipu z FFmpeg, nie wyliczona, bo `atempo` i przycięcie ciszy nie skracają nagrania dokładnie o tyle;
  FFmpeg rusza dopiero dla procentu, który pasuje z wyliczenia. Wagę szyldu liczysz z długości przed przyspieszeniem,
  bo inaczej limit zmieniałby to, które szyldy są ważne. `sign_narration.py`
- Sesję ElevenReadera panel czyta, odświeża i czyści przez fasadę (`elevenreader_session`, `elevenreader_sign_in`,
  `elevenreader_sign_out`);
  logowanie tylko otwiera zwykłe okno Chrome i od razu wraca, a wylogowanie blokuje wątek wołający na start
  niewidocznego Chrome, usunięcie danych ElevenReadera i jego zamknięcie. `service.py`
- `GraphCoordinator` przyjmuje wiele kontekstów (`RunRequest` → `RunHandle`); wspólne są tylko kolejki gotowych
  tasków per rodzina zasobu (`planning.resource_family`), executory per klucz zasobu i `settings_provider()`. Błąd
  pętli anuluje wszystkie konteksty przed joinem. Kolejka `(rank, sequence, task_index, run_id, task_id)`, USER przed
  BACKGROUND, wysłanych per klucz zasobu najwyżej `worker_limit`. Porządek przekazywania wyników
  (`processing_order_policy`) czyta przy przyjęciu runu.
  `RunRequest.automatic` podporządkowuje plik wyjątkowi Auto katalogu; `BACKGROUND` zawsze. Wątek
  `anishift-coordinator` żyje tylko przy zleceniach, bez pollingu (licznik `wakeups`). Blokada docelowego produktu
  odkłada ponowienie `replace` bez usypiania całej koordynacji.
- `AppService`: `submit_plan` nie blokuje, `execute` = `submit_plan(...).result()`, druga praca nad grupą to
  `RunConflictError`; sesję zamyka wątek bez prefiksu `anishift-` (zarezerwowanego dla pul). `execute()` po
  przerwaniu anuluje i CZEKA na domknięcie kontekstu; `_finish_run` zawsze zamyka handler i sesję i rozwiązuje
  `RunHandle` (nierozwiązany wiesza `execute`). `reload_preferences()` pod `_run_lock`. `service.py`

## Testy

```bash
uv run pytest tests/application -v
```
