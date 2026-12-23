# Mapa `anishift/application/automation.py` przed podziałem

Stan: `201f995a`. Liczby liczy `map.py` obok (`uv run --no-project --script map.py`), czytając z gita ten commit.

W trakcie badania `main` przeszedł na `ea732fe6` (lista MyAnimeList w rezydencie). Plik ma tam 11313 linii, o 21 więcej: parametr `mal_list`, nowa metoda `_start_mal_list`, przekierowanie komend `list*` w `handle()`, zamknięcie w `serve` i `_begin_shutdown`. Numery linii niżej dotyczą `201f995a`.

## 0. Rozkład pliku

- Całość: 11292 linie.
- Nagłówek (importy, stałe, typy), linie 1-1028: 1028.
- Metody `AutomationOwner`: 460 metod, 8656 linii.
- Funkcje modułowe: 906 linii (w tym 34 wspólne dla kilku obszarów, 226 linii).
- `_OwnerSink`: 10.
- Puste linie, nagłówki sekcji, linia `class`: 692.
- Suma: 11292. Nieprzypisanych metod: 0.

Przypisanie metody do obszaru to mój osąd (lista `RANGES` w `map.py`), liczby wynikają z niego mechanicznie.

## 1. Obszary

Format: metody / linie metod (+ linie funkcji modułowych używanych tylko przez obszar); zakresy; `pisze`; `czyta`. Pominięte jako infrastruktura: `_service _clock _store _queue _pool _instance_id` i blokady. "Pisze" obejmuje przypisanie, `self.x[k] =` i wywołanie metody zmieniającej (`add`, `pop`, `update`, `settle` itp.).

### Rdzeń: konstruktor, pętla, kanał, sesje, zdarzenia - 25 / 635
- 1032-1222, 1292-1322, 1366-1395, 1450-1522, 1626-1636, 1966-2215, 4495-4520, 9536-9567, 10107-10110, 10157-10158
- pisze: `__init__` tworzy wszystkie pola; poza nim m.in. `_panels _previews _episode_offers _ready_attempts _ready_parked _completion_parked _shutting_down`
- czyta: 38 pól (pętla czyta wszystkie terminy `_*_at`, `_drained` liczniki, `_release_session` sesje)
- `__init__` to 191 linii; `_perform` to jeden `match` kierujący do prawie wszystkich obszarów.

### Inspekcja plików i automatyczny przydział - 28 / 461
- 1224-1275, 1286-1290, 1524-1624, 1638-1964
- pisze: `_changed_paths _files_queued _fresh_sources _reconcile _watch_mode _inspecting _inspection_at _inspection_failures _inspected_journals _library _ledger _settle_at _recovering _recovery_started _active_io _file_version _group_versions _reconciled_version _deletion_dirty _probe_retries _probes_due _probes_spent _subtitles_missing _transfers`
- czyta: powyższe oraz `_state _previews _deleting _deletion_scopes _restart_requests _scan_interval_s _shutting_down`

### Status dla panelu - 16 / 533 (+10)
- 1277-1284, 2219-2746, 9845-9854
- pisze: `_completed_groups _stopped_tasks` (cache), `_run_events _run_views` (czyszczenie w `_progress_views`)
- czyta: 21 pól, żadnego wyłącznego: `_state _library _ready_library _ready_moves _ready_problems _restoring _deleting _transfers _transfers_problem _watch_mode _notification_problem _subscriptions_problem _subscriptions_revision _covers _series _shutting_down _failure_codes`

### Biblioteka: widok, usuwanie, przywracanie - 41 / 650 (+34)
- 2748-3419, 9569-9574, 10137-10146
- pisze: `_deleting _deletion_dirty _deletion_previews _deletion_retries _deletion_scopes _restoring _adopted_deletions _ready_groups _ready_library _active_io`
- czyta: oraz `_state _library _closed_sessions _file_version _group_versions _reconciled_version _recycler _restorer _series _recognized _shutting_down`

### Auto i pauza - 13 / 203 (+27)
- 3421-3635
- pisze: `_inspection_at _settle_at _recovering _step_retries _transfers _active_io`
- czyta: `_state _library _pending _inspecting _completion_inflight _ready_inflight _transfers_at _shutting_down`

### Rezerwacje, podgląd, start, receptury - 21 / 500 (+64)
- 3639-4107, 4451-4493, 10148-10155
- pisze: `_previews _discovered _source_checks _pending _run_groups _run_products _run_results _run_events _run_views _failure_codes _inspected_journals`
- czyta: oraz `_state _sessions _closed_sessions _file_version _group_versions _reconciled_version _shutting_down`

### Przebiegi: anulowanie, wyniki, polecenia lokalne - 10 / 229 (+38)
- 4109-4129, 4154-4227, 4350-4447, 9132-9173
- pisze: `_pending _run_groups _run_products _run_results _inspected_journals _ledger`
- czyta: oraz `_state _ready_groups _ready_inflight _ready_moves`

### Ponowienia prac i zapisu - 11 / 133
- 4131-4152, 4229-4348
- pisze: `_unsaved _unsaved_at _unsaved_rounds _work_retry_at _recovering _active_io`
- czyta: oraz `_state _library _failure_codes _shutting_down`

### Subskrypcje: polecenia i sprawdzanie - 28 / 623 (+139)
- 4522-5171
- pisze: `_subscription_checks _subscription_requests _subscription_retries _subscriptions_at _subscriptions_problem _catalog_outage _active_io`
- czyta: oraz `_state _admits _shutting_down`

### Subskrypcje: cele, domknięcia, eskalacje - 19 / 386 (+92)
- 5173-5576
- pisze: `_history`
- czyta: `_history _ready_library _state _transfers`

### Katalog/AniList, stare pobieranie, blokady dostawców - 13 / 205 (+21)
- 5578-5794
- pisze: `_catalog_reads _cover_urls _subscriptions_problem`
- czyta: oraz `_closed_sessions _state _shutting_down`

### Status odcinka - 19 / 333 (+20)
- 5800-5819, 5950-6279
- pisze: `_batches`
- czyta: `_batches _checking _unnamed _episode_offers _ready_problems _state`

### Oferta, wybór i przyjęcie odcinka - 35 / 690 (+40)
- 5796-5798, 5821-5948, 6281-6871
- pisze: `_episode_offers _active_io`
- czyta: `_episode_offers _closed_sessions _shutting_down _state`

### Transfery: klient i obserwacja - 34 / 498 (+60)
- 1397-1448, 6873-7203, 8229-8374
- pisze: `_transfers _transfers_at _transfers_delay _transfers_failure _transfers_inspecting _transfers_problem _unverified _client_silence _send_misses _action_attempts _ready_attempts _ready_parked _ready_retry_at _completion_parked _active_io`
- czyta: oraz `_state _panels _deleting _serving _shutting_down _ready_moves _ready_inflight _ready_exhausted`

### Transfery: wybór plików i start treści - 35 / 556 (+55)
- 7205-7794
- pisze: `_own_starts _wanted_restores _step_retries _transfers`
- czyta: oraz `_state _serving _shutting_down`

### Publikacja i sprawdzenie odcinka - 19 / 414 (+16)
- 7796-8227
- pisze: `_check_retries _checking _unnamed _step_retries`
- czyta: oraz `_media_probe _state`

### Sprzątanie po pobraniu - 8 / 145 (+20)
- 8376-8527
- pisze: `_completion_attempts _completion_done _completion_inflight _completion_parked _transfers_problem _active_io`
- czyta: oraz `_state _transfers_delay _shutting_down`

### Odtwarzanie przebiegów po restarcie - 7 / 144
- 8529-8678
- pisze: `_recovering _run_results _active_io`
- czyta: oraz `_library _inspected_journals _state _shutting_down`

### Przenoszenie do ready - 10 / 240 (+12)
- 8680-8928
- pisze: `_ready_moves _ready_inflight _ready_attempts _ready_exhausted _ready_parked _ready_problems _run_results _inspected_journals _completed_groups _stopped_tasks _active_io`
- czyta: oraz `_ready_store _library _state _transfers_delay _shutting_down`

### Akcje użytkownika na transferze - 9 / 193 (+14)
- 8930-9130
- pisze: `_action_attempts _step_retries _transfers`
- czyta: oraz `_state _serving _shutting_down`

### Ręczne ponowienie, ponowne pobranie, odmowy - 9 / 188
- 9357-9529, 10114-10135
- pisze: nic; czyta: `_state _shutting_down`

### Zapis stanu i pokwitowania - 3 / 49
- 9177-9222, 9531-9534
- pisze: `_state _subscriptions_revision`
- czyta: oraz `_adopted_deletions _deleting _deletion_retries _restoring`

### Historia operacji - 7 / 126
- 9224-9355
- pisze i czyta: `_history`; czyta `_state`

### Tytuły ręczne, okładki, serie - 20 / 249 (+3)
- 9576-9843
- pisze: `_recognized _recognizing _recognition_requested _recognition_retry_at _covers _covers_requested _covers_pruned _pruning_covers _series _series_requested _series_retry_at _catalog_outage _active_io`
- czyta: oraz `_cover_directory _cover_urls _recognition_retry_s _library _ready_library _state _shutting_down _stopping`

### Powiadomienia i zasobnik - 20 / 273 (+15)
- 1324-1364, 9856-10105
- pisze: `_notification_problem _notification_targets _panel_opening_at _pending_notification_target _pending_panel_open _active_io`
- czyta: oraz `_open_panel _panels _ready_library _run_results _run_views _series _state`

## 2. Sprzężenia

### Wywołania między obszarami (największe; "A->B: n (odwrotnie m)")
Liczone są miejsca `self.metoda` w kodzie, także przekazane jako callback.

- oferta/przyjęcie -> rdzeń: 29 (5); w większości `_on_owner`
- publikacja -> wybór plików: 24 (1); `_owned`, `_may_settle`
- biblioteka -> rdzeń: 21 (4)
- transfery klient -> rdzeń: 13 (9)
- oferta -> status odcinka: 11 (3)
- rdzeń -> start: 10 (8)
- biblioteka -> zapis: 10 (0)
- wybór plików -> klient: 10 (6)
- rdzeń -> inspekcja: 9 (2); rdzeń -> klient: 9 (13); rdzeń -> tytuły/okładki: 9 (4)
- subskrypcje -> cele: 8 (1)
- odtwarzanie -> rdzeń: 8 (0); odtwarzanie -> ponowienia: 5 (3)

### Na obszar, bez rdzenia i zapisu: wychodzące / przychodzące (w nawiasie liczba sąsiadów ze wszystkimi)
- tytuły/okładki/serie 2/1 (4)
- historia 3/1 (5)
- katalog 7/1 (7)
- akcje na transferze 7/1 (4)
- sprzątanie 5/7 (5)
- start 7/5 (10)
- ready 8/7 (10)
- przebiegi 9/6 (13)
- subskrypcje 11/5 (7); cele 7/11 (8)
- auto/pauza 11/6 (9)
- inspekcja 12/18 (14)
- powiadomienia 6/14 (14)
- status odcinka 12/18 (7)
- biblioteka 8/18 (12)
- publikacja 31/3 (5)
- transfery klient 25/34 (16); wybór plików 14/43 (10)

### Pola pisane przez więcej niż jeden obszar (bez `__init__`)
Pól poza infrastrukturą: 122.

- `_active_io`: pisze 13 obszarów (ręczny licznik zadań w puli; od niego zależy `_drained`, czyli koniec procesu)
- `_transfers`: 5 (inspekcja, pauza, akcje, klient, wybór)
- `_run_results`: 4 (ready, odtwarzanie, przebiegi, start)
- `_inspected_journals`: 4 (inspekcja, ready, przebiegi, start)
- `_recovering`: 4 (inspekcja, pauza, ponowienia, odtwarzanie)
- `_step_retries`: 4 (pauza, publikacja, akcje, wybór)
- `_ready_parked`, `_ready_attempts`: 3 (rdzeń, ready, klient)
- `_completion_parked`: 3 (sprzątanie, rdzeń, klient)
- `_settle_at`, `_inspection_at`: 3 (rdzeń, inspekcja, pauza)
- po 2: `_failure_codes _pending _run_views _run_events _transfers_problem _history _subscriptions_problem _previews _transfers_at _episode_offers _action_attempts _stopped_tasks _deletion_previews _run_products _subscriptions_at _deletion_dirty _catalog_outage _run_groups _completed_groups _ledger`

### Pola najbardziej wspólne (liczba obszarów, które ich używają)
`_state` 25, `_service` 21, `_shutting_down` 18, `_queue` 14, `_active_io` 13, `_pool` 12, `_store` 12, `_instance_id` 9, `_clock` 9, `_library` 8, `_transfers` 7, `_previews_lock` 6, `_run_results` 6.

## 3. Wątki i kolejność

### Kto gdzie biegnie
- Wątek `anishift-owner`: `serve` -> `_loop`. Kolejka `_queue` i 10 terminów (`_settle_at`, `_transfers_at`, `_inspection_at`, `_subscriptions_at`, `_ready_retry_at`, `_recognition_retry_at`, `_series_retry_at`, `_unsaved_at`, `_work_retry_at`, `_probes_due`).
- Pula `anishift-owner-io`, `IO_WORKERS = 2`, wspólna dla wszystkich. 17 celów `submit`: `_answer_slow`, `_prepare_client`, `_inspect_library`, `_inspect_transfers`, `_release_completed`, `_move_ready`, `_restore_runs`, `_restore_set`, `_recycle_set`, `_repeat_runs`, `_check_subscriptions`, `_run_episode_offer`, `_run_episode_batch`, `_read_covers`, `_remove_covers`, `_read_series`, `_refresh_notification_inventory`.
- Wolne komendy (`_SLOW_KINDS`, 19 rodzajów) wykonują `_answer` -> `_perform` na puli.
- Własne wątki: `wait` w `_watch_run` (jeden na przebieg), `_read_recognition`.
- Cudze wątki wchodzą przez: `handle` i `disconnect` (serwer połączeń), `tray_action` (pętla komunikatów Windows), `files_changed` (obserwator katalogu), `request_shutdown` (sygnał), `_publish_event` (scheduler przez `_OwnerSink`). `handle`, `disconnect`, `tray_action`, `request_shutdown` tylko wkładają do kolejki; `files_changed` i `_publish_event` dotykają pól pod blokadą.
- Statycznie osiągalne poza ownerem: 121 z 460 metod (pula 108). Najwięcej: wybór plików 24, start 12, klient 9, oferta 9, biblioteka 8, publikacja 8, akcje 7, katalog 6.

### Powrót na ownera
- `_on_owner(f)`: wkłada do kolejki i czeka na wynik. Wywołanie z samego wątku ownera zakleszczyłoby się.
- `_owned(f)`, `_may_settle`, `_record_sent`: to samo, ale przed `serve()` wołają wprost (gałąź używana przez testy).
- `_queue.put(callback)`: powrót bez czekania.
- Miejsca `_on_owner`/`_owned` według obszaru: wybór plików 19, oferta 17, publikacja 13, biblioteka 11, odtwarzanie 6, klient 5, katalog 5, subskrypcje 4, start 3, sprzątanie 2, akcje 2, ponowne pobranie 2.

### Blokady
- `_previews_lock` (21 metod; rdzeń, inspekcja, biblioteka, start, katalog, zapis): `_previews _sessions _closed_sessions _client_sessions _source_checks _catalog_reads _file_version _group_versions _reconciled_version _deleting _restoring _adopted_deletions _deletion_dirty _deletion_previews _deletion_retries _deletion_scopes`. To jedna blokada dla sesji, podglądów, wersji plików i usuwania.
- `_progress_lock` (10 metod; rdzeń, start, status, ponowienia, powiadomienia): `_run_views _run_events _failure_codes`.
- `_files_lock` (8 metod; tylko inspekcja): `_changed_paths _files_queued _fresh_sources _reconcile _watch_mode`.
- `_transfer_release_lock` (2 metody; wybór plików i sprzątanie): nie chroni pola, serializuje wysłanie do klienta z jego zwolnieniem.

### Zapisy poza ownerem bez żadnej blokady (największe ryzyko)
Lista ze statycznej analizy; nie sprawdziłem każdej pary pod kątem realnego wyścigu.

- `_transfers` (obiekt): `_inspect_transfers`, `_reserve_names`, `_resume_selection`, `_transfers_forget`, `files_changed`. `TransferInspector` ma własną blokadę dla postępu i migawki; `_files` i `forget` nie sprawdzałem.
- `_step_retries`: `_publish_episode`, `_refused_selection`, `_settle_step` na puli, a na ownerze `_resume_work` i `_transfer_command`. `StepRetries` to zwykły słownik bez blokady.
- `_own_starts`: 5 metod wyboru plików.
- `_wanted_restores`: `_restore_wanted`, `_wants_nothing`.
- `_check_retries`: `_check_episode`, `_identify`, `_skipped_check`.
- `_action_attempts`: `_perform_action`, `_refused_action`, `_settled_stop`; owner też pisze w `_record_transfers`.
- `_send_misses`: `_unseen_send`; owner pisze w `_note_transfers`.
- `_discovered`: `_discover_page` (wolna komenda; 2 wątki puli mogą wejść jednocześnie).

Te pola przed wyścigiem chroni kolejność, nie blokada: np. `_transfers_inspecting` dopuszcza jeden `_inspect_transfers` naraz. Podział, który doda drugi nadzór transferów albo rozdzieli flagę od danych, tę ochronę usunie.

## 4. Zapis stanu

`self._state` jest przypisywane w 4 miejscach: `__init__` (1079, 1221), `_commit` (9184, komendy nie zmieniające na trwałe), `_save` (9212). `state.json` zapisuje tylko `_save` przez `_store.save` (9207). Do nich prowadzi 61 wywołań `_save`/`_commit`/`_replace_acquisition`/`_store.save`:

- biblioteka 9: `_start_deletion _start_restore _begin_restore_file _finish_restore_file _save_restore_outcome _settle_restore _retry_deletion _begin_deletion_file _finish_deletion_file`
- wybór plików 7: `_report_waiting_step _replace_acquisition _begin_send _finish_send _lost_selection _record_mapping _confirm_selection`
- klient 6: `_reconcile_acquisitions _settle_late_send _record_transfers _report_unconfirmed`
- subskrypcje 4: `_commit_subscriptions _request_subscription_check _finish_subscription_check _admit_attempt`
- start 4: `_reserve _release _admit _update_recipe`
- publikacja 4: `_reopen_publication _reject_attempt _update_publication _started_selection`
- rdzeń 3: `__init__ _release_session _shutdown`
- inspekcja 3: `_report_source _report_outage _settle_outage`
- pauza 3: `_set_auto _finish_pause_restore _set_directory_auto`
- przebiegi 3: `_record_completion _accept_local_command _finish_local_command`
- oferta 3: `_choose_episode_file _save_batch _admit_episode`
- po 2: katalog (`_accept_download _save_provider_lock`), sprzątanie (`_released_completed _record_cleanup`), akcje (`_transfer_command _mark_sent`), zapis (`_commit _save`), powiadomienia (`_notify_failure _notify_ready_result`)
- po 1: ready (`_record_ready`), ponowne pobranie (`_accept_reacquire`)

`_save` to nie sam zapis. Po drodze woła `_settled_targets` (cele subskrypcji), `_pause_ownership` (pauza), `_stop_notices`/`_notify_stop` (powiadomienia), `_record_history` (historia), `_observe_subscriptions`, `_schedule_transfers`, `_schedule_work_retries` (ponowienia). Czyta też zbiory usuwania pod `_previews_lock`. To 6 obszarów wpiętych w każdy zapis.

Inne trwałe pliki: historia (`_history`), `decisions.jsonl` (`append_decision`), rozpoznane tytuły (`save_recognized`), dziennik ready (`_ready_store`), dzienniki przebiegów.

## 5. Testy dotykające prywatnych metod i pól

690 odwołań. Liczone: atrybut prywatny na wyrażeniu zawierającym `owner` oraz `setattr`/`patch.object` z nazwą. To przybliżenie od dołu (aliasy pod inną nazwą umykają).

Pliki: `test_automation` 145, `test_episode_commands` 97, `test_library_undo` 83, `test_subscription_owner` 80, `test_notification` 74, `test_selective_publication` 55, `test_selective_lifecycle` 40, `test_library_series` 35, `test_catalog_outage` 23, `test_subscription_scenarios` 23, `test_execution_handlers` 10, `test_subscription_attempts` 9, `test_anime_episodes` 6, `test_acquisition_decisions` 5, `test_service` 5.

Według obszaru:

- rdzeń 220, z czego `_on_owner` 216 (14 plików)
- pola używane przez wiele obszarów 208: m.in. `_deleting` 50, `_service` 15, `_active_io` 13, `_ready_problems` 11
- transfery klient 46 (`_inspect_transfers` 20, `_reserved_names` 16)
- zapis 42 (`_save`, 8 plików)
- inspekcja 28, powiadomienia 25, status 23, wybór plików 21, subskrypcje 14, biblioteka 10, sprzątanie 8, oferta 8, ready 7, ponowienia 6
- akcje 5, status odcinka 5, tytuły/okładki 5
- katalog 2, publikacja 2, odtwarzanie 2, cele subskrypcji 2, przebiegi 1
- historia 0, auto/pauza 0, start 0, ponowne pobranie 0

## 6. Częstość zmian

Ostatnie 40 commitów pliku do `201f995a`: od `77bddf2a` (2026-10-28) do `982f91ae` (2026-12-23). Obszarów na commit: mediana 2, największe 6, 10 i 14.

- commity na obszar: status 12, biblioteka 10, rdzeń 9, status odcinka 9, wybór plików 7, start 5, subskrypcje 4, inspekcja 4, powiadomienia 4, cele 4; tytuły/okładki, odtwarzanie, zapis, przebiegi, oferta po 3; publikacja, klient, pauza, ready po 2; akcje, ponowienia, katalog po 1; sprzątanie, historia, ponowne pobranie 0
- pary: biblioteka+status 6, rdzeń+status 4, rdzeń+tytuły 3, rdzeń+powiadomienia 3, rdzeń+start 3, inspekcja+przebiegi 3, odtwarzanie+start 3

Przypisanie po nakładaniu się hunków na metody w wersji z danego commita; 1 nazwa nie istnieje w bieżącym pliku.

## 7. Najtańsze cięcia

Kolejność według liczby sprzężeń. "Wejścia" to różne metody grupy wołane z zewnątrz, "wyjścia" to różne metody z zewnątrz wołane przez grupę.

1. **Historia operacji** (7 metod, 126 linii). 4 wywołania do środka (3 wejścia), 5 na zewnątrz (4 wyjścia: `_now`, `_succeeded_groups`, `_processing_name`, `_retry_proposal`). Pola: `_history` i `_state`. 0 zapisów stanu, 0 testów na prywatnych, 0 z 40 commitów. Uwagi: `_finish_subscription` też pisze do `_history`; `_history_action` (komenda `retry_prepare`) należy raczej do ponowień.
2. **Tytuły ręczne, okładki, serie** (20 metod, 249 linii). 10 do środka (6 wejść, z `_publish_state`, pętli i `serve`), 6 na zewnątrz (`_publish_state` 4, `_named`, `_processing_materials`). 7 pól wyłącznych z 21. 0 zapisów stanu, 5 odwołań w 1 pliku testów, 3 commity. Uwaga: wspólne pisane pola `_active_io` i `_catalog_outage`; własny wątek i 3 zadania puli, więc potrzebuje sposobu na powrót na ownera i na licznik zamykania.
3. **Katalog i stare pobieranie** (13 metod, 205 linii). 4 do środka (4 wejścia), 17 na zewnątrz (12 wyjść, w tym `_on_owner` 5). 0 pól wyłącznych, 6 wspólnych. 2 zapisy stanu, 2 testy, 1 commit. Tanie od strony wejść, droższe od strony wyjść.
4. **Status odcinka** (19 metod, 333 linie; ze statusem panelu 35 metod, 866 linii). Sam: 19 do środka (7 wejść), 12 na zewnątrz (9 wyjść), 0 zapisów stanu, 0 wspólnie pisanych pól, 1 pole wyłączne (`_batches`), biegnie tylko na ownerze, 5 testów. Koszt: 9 z 40 commitów, więc koliduje z bieżącą pracą. Razem ze statusem panelu: 33 do środka, 15 na zewnątrz i 4 wspólnie pisane pola.
5. **Subskrypcje z celami** (47 metod, 1009 linii). 13 do środka (10 wejść), 24 na zewnątrz (16 wyjść). 4 pola wyłączne z 13. 4 zapisy stanu, po 4 commity na każdą połówkę, 14+2 odwołań w testach, 4 metody na puli. Największy zysk linii przy umiarkowanym sprzężeniu. Przeszkoda: `_save` woła `_settled_targets` i `_observe_subscriptions`, a `subscription_targets.py` (752 linie) już trzyma czyste reguły.

### Czego nie ruszyć bez zmiany zasad wątków

- **Transfery** (klient + wybór + publikacja + akcje + sprzątanie): 105 metod, 1806 linii. Jako jedna grupa 33 wywołania do środka (18 wejść), 55 na zewnątrz (15 wyjść, z czego `_now` 12, `_publish_state` 11, `_save` 10), 12 pól wyłącznych z 33. Cięcie wewnątrz grupy jest drogie (publikacja -> wybór 24 wywołania). Biegną na puli, piszą 7 pól bez blokady i mają 41 miejsc powrotu na ownera (`_on_owner`/`_owned`).
- **Zapis (`_save`)**: 57 przychodzących wywołań (52 bez rdzenia) do `_commit`/`_save`/`_receipt`, plus 6 obszarów wpiętych w sam zapis. Każdy wydzielony obszar musi dostać drogę zapisu przez ownera.
- **Biblioteka (usuwanie/przywracanie)**: 650 linii, pola usuwania dzielą `_previews_lock` z sesjami i podglądami, `_save` czyta te zbiory, 11 wywołań `_on_owner`, `_deleting` ma 50 odwołań w testach.
- **`_active_io` i `_drained`**: każdy obszar z zadaniem w puli zwiększa i zmniejsza licznik ownera (13 piszących). Wydzielenie dowolnego z nich wymaga wspólnego sposobu "uruchom w puli i policz".

### Wzorce, które już są w repo

- `subscription_targets.py`, `catalog_outage.py` (85 linii): czyste reguły i mały stan poza klasą, owner zostaje jedynym piszącym.
- `mal_list/` (w `main` od `ea732fe6`): osobny składnik z własnym wątkiem; `handle()` oddaje mu komendy przed kolejką ownera, a on publikuje i powiadamia przez dwa callbacki.
