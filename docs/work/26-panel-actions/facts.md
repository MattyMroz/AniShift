# Panel AniShift: akcje na odcinku w każdym stanie (issue #97), `main` @ `bb03252a`

Stan: zapis kodu sprzed zmiany; zrobione zmiany opisuje [README.md](README.md).

Skróty plików: `state.py`, `sp` = `state_processing.py`, `st` = `state_texts.py`, `anime.py` (wszystkie w `anishift/cli/interactive/`); `auto` = `anishift/application/automation.py`; `control` = `anishift/application/control.py`.

## Dwie rzeczy z treści issue, które są już nieaktualne

- Anuluje **Del**, nie X. X i C w Przetwarzaniu nic nie robią (test `test_x_and_c_no_longer_cancel_a_running_row`, `tests/cli/test_panel_keys.py:1217`). X działa tylko w Subskrypcjach jako ukryty drugi klawisz usunięcia subskrypcji.
- Del w Przetwarzaniu działa nie tylko na wierszu z błędem: na trwającym pobieraniu i przetwarzaniu anuluje (`state.py:878-890`). Stopka pisze wtedy „Del usuń” (`sp:362-374`).

## Tabela stan × akcja

`—` = brak akcji. „cicho” = klawisz nic nie robi i panel nic nie mówi. Del w Przetwarzaniu nigdy nie pyta. „Cofnij” = Ctrl+Z.

| # | Stan (słowo) i gdzie widać | Usuń | Anuluj | Ponów / pobierz | Wstrzymaj / wznów | Cofnij | Kilka naraz |
|---|---|---|---|---|---|---|---|
| 1 | Nie zlecony z subskrypcji: „Czeka na emisję / wydanie / PL”, „Brak pewnego wydania”, „Próby wyczerpane”, „Wstrzymane”; Anime (odcinki), Subskrypcje | odcinek: —; Del usuwa całą subskrypcję [a] | — | D, I (wyemitowany); T przy „Czeka na PL” | W całej subskrypcji | tylko usunięcie subskrypcji | D po Space/Z/A |
| 2 | „Do pobrania” / „Przed emisją”; Anime | — (cicho) | — | D, I (Przed emisją: odmowa „EN jeszcze nie wyemitowano”) | — | — | D po Space/Z/A |
| 3 | Zlecony, jeszcze nie wysłany do qBittorrenta (`admitted`): „Zlecono”; **tylko Anime** | — [b] | — [b] | P „pobierz ponownie”; D tylko dla próby z subskrypcji | — | — | — |
| 4 | Wysyłany, łączy się: „Łączenie”, „Wybór pliku”; Przetwarzanie (Anime: „Zlecono”) | = anuluj | Del, cały torrent [c] | — (P w Anime: ponownie) | W zwykle brak [d] | — | niejawnie: cała paczka |
| 5 | „W kolejce” (czeka na poprzedni transfer); Przetwarzanie, Anime | = anuluj | Del [c] | — | W wg stanu klienta [d] | — | niejawnie: paczka |
| 6 | „Pobieranie”; Przetwarzanie (%), Anime | = anuluj | Del [c] | — | W „wstrzymaj” [d] | — | niejawnie: paczka |
| 7 | „Wstrzymane” (pobieranie); tylko Przetwarzanie (Anime dalej „Pobieranie”/„Zlecono”) | = anuluj | Del [c] | — | W „wznów” [d] | — | niejawnie: paczka |
| 8 | Problem w trakcie pobierania („Brak listy plików”, „Nazwa pliku zajęta”, „qBittorrent go nie widzi”, „Do sprawdzenia” itd.), „Brak połączenia”; Przetwarzanie | = anuluj | Del [c] | — | W wg stanu klienta [d] | — | niejawnie: paczka |
| 9 | „Błąd pobierania” zakończony (transfer `failed`/`uncertain`); **tylko Anime** | — | — (nie ma wiersza) | P „pobierz ponownie”; D (odmowa „Odcinek już zlecony”, gdy zlecenie nadal chronione) | — | — | — |
| 10 | Pobrany, czeka na start: „Przygotowanie” (Przetwarzanie), „Pobrane” (Anime) | — (cicho) | — (cicho) | — (D/P w Anime: nowe zamówienie) | — | — | — |
| 11 | Pobrany, stoi: „Sprawdzanie pliku”, „Czeka na AniList”, „Niesprawdzony”, „Brak pliku”; **tylko Anime** | — | — | P „pobierz ponownie” | — | — | — |
| 12 | „Błąd zapisu”; Anime; w Przetwarzaniu tylko wariant `finalization_failed` | — (cicho) | — (cicho) | — (P w Anime: ponownie) | — | — | — |
| 13 | „Wskaż plik” (paczka bez ustalonego pliku); Anime, ewentualnie wiersz pobierania | = anuluj, tylko przy trwającym wierszu pobierania | Del [c] w tym przypadku | Enter „wskaż plik” | jak pobieranie | — | — |
| 14 | „Przygotowanie” / „Przetwarzanie” / „Ponawianie” (krok); Przetwarzanie, Anime | = anuluj | Del, **całe zlecenie** [e] | — | — (tylko globalne O) | — [f] | niejawnie: całe zlecenie |
| 15 | „Wstrzymane” przetwarzanie (automat wyłączony O); Przetwarzanie (Anime: „Przetwarzanie”) | = anuluj | Del, całe zlecenie [e] | — | tylko O (globalnie) | — | niejawnie: całe zlecenie |
| 16 | „Ponowię o HH:MM” (#194); Przetwarzanie (Anime: „Błąd przetwarzania”) | Del: pliki do Kosza, gdy grupa poza Biblioteką [g] | Del: anuluje powtórkę tylko dla grupy z Biblioteki [g] | P od razu [h] | O pokazuje „Wstrzymane” | usunięcie plików tak; anulowanie nie | — |
| 17 | „Błąd przetwarzania”, film na dysku; Przetwarzanie, Anime | Del: Kosz (tylko grupa poza Biblioteką) [i] | — | P; w Anime P lub D [h] | — | tak (po Del) | — |
| 18 | Anulowane przetwarzanie, film na dysku: etykieta „Błąd przetwarzania”, pod kursorem „Anulowano … · P dokończy pracę” | jak 17 [i] | — | P; w Anime P lub D [h] | — | **anulowania nie da się cofnąć** [f] | — |
| 19 | „Błąd przetwarzania” bez filmu na dysku; Anime | — | — | P „pobierz ponownie” | — | — | — |
| 20 | Anulowane pobieranie: wiersz znika; Anime „Do pobrania” albo faza subskrypcji (1) | — | — | D (nowe zamówienie) | — | nie [f] | D po Space |
| 21 | Materiał „do sprawdzenia” („Brak napisów”, „Brak wideo”, „Niekompletny” itd.); Przetwarzanie | — (cicho) | — | — (cicho) | — | — | — |
| 22 | „Gotowe”; Biblioteka, Anime (Anulowane tu nie dotyczy) | Del w Bibliotece: Kosz [j]; w Anime cicho | — | P „pobierz ponownie” w Anime (D: odmowa) | — | tak | Biblioteka: Space/A + Del; Del na tytule = wszystkie |
| 23 | W Koszu: **nie ma widoku**; wiersz znika, Anime „Do pobrania”, Historia „usuwanie” | — | — | D/P w Anime | — | Ctrl+Z: tylko ostatnie Del [k] | przywraca całą partię |
| 24 | „Przywracanie” / „Przywracam…”; Przetwarzanie / Biblioteka | — | — | — | — | czeka na koniec | — |
| 25 | „Już zlecone?” / „Już pobierane” (stary lub niepewny zapis); Anime | — | — | P „pobierz ponownie” | — | — | — |

Historia (zakładka Przetwarzanie, H): wpisy „przyjęto zamówienie”, „pobrano źródło”, „ukończono”, „błąd”, „przerwano”, „usuwanie”. Enter otwiera, P pokazuje propozycję ponowienia i czeka na Enter (`state.py:931-940`, `980-994`). Del i Ctrl+Z: cicho (test `test_ctrl_z_in_history_restores_nothing`).

## Przypisy

- [a] Del w widoku odcinków subskrypcji = `subscription_remove`, potem powrót na listę (`anime.py:438-463`). Ctrl+Z na liście subskrypcji przywraca jeden ostatnio usunięty wpis (`auto:4554-4580`, `removed_subscription`). Bez subskrypcji Del w Anime nic nie robi (`anime_panel.py:171-180` go nie obsługuje).
- [b] Wiersze pobierania w Przetwarzaniu to tylko `pending_send`/`accepted`/`complete` (`sp:204-217`), więc `admitted` nie ma wiersza. Do tego właściciel odmawia akcji na takim transferze: `transfer_not_started` (`auto:8916-8921`). Anime mówi przy takim odcinku „W toku · Del usuń w Przetwarzaniu” (`anime_texts.py:28`), choć wiersza tam nie ma. Kiedy to trwa dłużej: nie ustalono w pełni (wysyłka wymaga `_working`, `auto:7492-7503`).
- [c] `transfer cancel` (`sp:349-353`, `auto:8911-8969`): qBittorrent usuwa torrent z `deleteFiles=false` (`platform/qbittorrent_process.py:299-316`, `services/torrents/qbittorrent.py:203-205`), zlecenie przechodzi w `failed` (`auto:8998-9021`), wiersz znika. Częściowe pliki zostają; czy coś je później sprząta po anulowaniu: nie ustalono. Obejmuje cały torrent, więc wszystkie wiersze paczki. Subskrypcja **nie jest usuwana ani wstrzymana**: cel wraca do szukania i może wziąć następne wydanie (`subscription_targets.py:405-446`, `auto:10269-10288`; testy `test_threshold_not_raised_by_failed_removed_rejected_or_stopped[failed]` i `test_cancelling_the_only_manual_transfer_of_a_mixed_pack_in_a_pause_closes_its_attempt_after_the_pause`, `tests/application/test_subscription_scenarios.py:1649, 1598`). Próba liczy się do limitu 3.
- [d] `sp:343-346, 401-417`: brak W dla `pending_send`, `metaDL`, `forcedMetaDL`, `error`, `missingFiles` i dla zatrzymanego przed wyborem plików. Komunikaty odmowy właściciela: „Trwa przygotowanie pobrania · poczekaj na potwierdzenie wyboru plików”, „AniShift jest wstrzymany · wybierz Wznów…” (`st` `_REFUSAL_TEXTS`; `auto:8928-8931`).
- [e] `cancel {run_id}` (`auto:4096-4105, 9125-9153`): całe zlecenie (wszystkie grupy `run_id`) przechodzi w `cancelled`; plików źródłowych nie rusza, torrentu i subskrypcji nie zmienia. Test `test_processing_cancel_targets_the_disclosed_whole_manual_run` (`tests/application/test_service.py:693`).
- [f] Anulowanie nie jest wpisem usunięcia, więc Ctrl+Z go nie cofa (`st` `undo_targets`, `state.py:1230-1238`). **Ctrl+Z po anulowaniu przywróci poprzednie usunięcie plików**, jeśli takie jest; jeśli nie, komunikat „Brak usuniętego zestawu do przywrócenia”. Testu na „Ctrl+Z nie cofa anulowania” nie ma.
- [g] `sp:327-340`: `set_id` (grupa poza Biblioteką) daje pierwszeństwo usunięciu; bez `set_id` Del anuluje planowaną powtórkę. Test `test_work_waiting_for_its_repeat_names_the_time_or_the_pause_and_can_be_cancelled` (`tests/cli/test_panel_keys.py:1427`). Co robi zaplanowana powtórka po usunięciu plików: nie ustalono.
- [h] P: `state.py:961-966, 2208-2224`. Po `failed`/`partial` z zapisanym punktem kontrolnym robi `resume` **całego pierwotnego zlecenia** (wszystkie jego grupy), inaczej ręczne przetworzenie tej jednej grupy (`auto:9338-9379, 1741-1745`). Po `cancelled` zawsze ta druga droga. Bez zapisanych ustawień: „Brak zapisanych ustawień tego materiału; przetwórz go w Ręcznym (M)”. Sukces: „Ponawiam · <nazwa>”. W Anime D/P przenosi do Przetwarzania i od razu ponawia; D z zaznaczeniami nie (`anime.py:619-629`). Test `test_p_on_a_failed_processing_row_retries_at_once_and_says_so` (`tests/cli/test_library_actions.py:607`).
- [i] Del: `deletion_preview/start` → pliki grupy do Kosza (`state.py:1137-1173`, `auto:2884-2895, 2939-2971`). Zlecenie i subskrypcja bez zmian. Grupa należąca do Biblioteki nie ma Del w Przetwarzaniu. Komunikat „Usunięto · Ctrl+Z cofnij” albo odmowa (np. „Źródło czeka na zwolnienie przez torrent”). Test `test_del_on_a_failed_processing_row_deletes_it_like_the_library_and_ctrl_z_brings_it_back` (`tests/cli/test_library_actions.py:347`).
- [j] Odmowy: torrent trzyma źródło, grupa przetwarzana, przenoszona albo zajęta (`auto:2853-2880, 10085-10103`). Del w szczegółach (D) usuwa cały zestaw, nie wybrany plik (`state.py:644-662`).
- [k] Ctrl+Z działa w Przetwarzaniu i Bibliotece na tę samą kolejkę usunięć: z Przetwarzania cofnie też usunięcie z Biblioteki (`state.py:435-438`). Opróżniony Kosz: „Brak dokładnego elementu w Koszu”.

## Cztery z pięciu ważnych komórek potwierdzone testem, piąta nie ma testu

| Komórka | Test |
|---|---|
| Usunięcie w trakcie pobierania | `test_delete_cancels_a_running_row_at_once_and_hides_it[processing_download]`, `test_delete_on_a_pack_hides_every_row_of_its_transfer` (`tests/cli/test_panel_keys.py:1203, 1224`) |
| Usunięcie w trakcie przetwarzania | `test_processing_cancel_targets_the_disclosed_whole_manual_run` (`tests/application/test_service.py:693`) |
| Anulowanie kilku naraz | brak zaznaczania; zbiorowo tylko paczka i całe zlecenie (dwa testy wyżej) |
| Ponowienie po błędzie | `test_p_on_a_failed_processing_row_retries_at_once_and_says_so` |
| Cofnięcie anulowania | **brak testu**; fakt tylko z kodu [f] |

Uruchomione 2026-12-22 i zielone: testy z tabeli i z punktu 3 (21 passed) oraz test X/C, test powtórki [g] i test Ctrl+Z w Historii (5 passed).

## 3. Czy Auto weźmie ponownie anulowany odcinek, którego film został na dysku

**Nie, dopóki pliki źródłowe się nie zmienią.**

- Ostatnie zlecenie dla grupy i tej samej wersji źródeł w stanie `failed`/`partial`/`cancelled` blokuje Auto (`control:1284-1301`, wywołane z `auto_admissible`, `control:1191-1212`).
- Wersja źródeł = nazwa, rozmiar i czas modyfikacji każdego pliku źródłowego (`anishift/application/watch.py:102-104`). Zmiana któregokolwiek, także napisów obok, albo nowa nazwa grupy zdejmuje blokadę.
- Ręczne P i Ręczny nadal działają. Wyłączenie i włączenie automatu (O) blokady nie zdejmuje (warunek nie zależy od polityki).
- Testy: `test_a_cancelled_request_keeps_auto_off_the_same_version_of_the_sources` (`tests/application/test_control.py:228`), `test_auto_takes_the_published_episode_but_never_retries_its_failed_run[CANCELLED]` (`tests/application/test_selective_lifecycle.py:417`).
- Uwaga: to dotyczy **przetwarzania**. Anulowane **pobieranie** odcinka śledzonego subskrypcją może zostać pobrane ponownie z innego wydania [c].
- Czy stare zlecenia są kiedyś przycinane (co zdjęłoby blokadę): nie ustalono; przycinania nie znalazłem w `record_request` (`control:1054-1073`).

## 4. Ten sam klawisz, inne działanie

| Klawisz | Gdzie co robi |
|---|---|
| Del | Przetwarzanie trwające: anuluj (bez cofania); z błędem: pliki do Kosza (cofalne). Subskrypcje i odcinki subskrypcji w Anime: usuń subskrypcję. Biblioteka: tytuł = wszystkie jego zestawy, odcinki = zaznaczone lub kursor, szczegóły = cały zestaw. Anime bez subskrypcji, Historia: nic |
| Ctrl+Z | Subskrypcje: przywraca subskrypcję. Przetwarzanie i Biblioteka: ostatnie usunięcie plików. Historia, listy Anime: nic. Pole tekstowe: cofa pisanie |
| Space | Anime i odcinki Biblioteki: zaznacz. **Subskrypcje: wstrzymuje lub wznawia** (ukryty alias: `state.py:536, 550-573`, `state_subscriptions.py:113-115`). Przetwarzanie, tytuły Biblioteki: nic |
| P | Przetwarzanie: ponów od razu. Historia: propozycja i Enter. Anime, odcinek z błędem: skok do Przetwarzania i ponów; zlecony: lista wydań „pobierz ponownie” |
| D | Anime: pobierz (odcinek z błędem: ponów przetwarzanie). Subskrypcje: dodaj. Odcinki Biblioteki: szczegóły |
| W | Przetwarzanie: jeden torrent. Subskrypcje: subskrypcja |
| F | Biblioteka: folder. Subskrypcje: sprawdź teraz (ukryty alias R) |

## Inne braki widoczne w kodzie

- Przetwarzanie nie ma żadnego zaznaczania (Space, A nic nie robią).
- Niedostępna akcja w Przetwarzaniu i Bibliotece jest cicha: brak podpowiedzi w stopce, brak komunikatu (`state.py:878-896`).
- Zlecenie w stanie `paused` (nie mylić z wyłączonym automatem) nie ma wiersza, bo lista bierze tylko `accepted`/`running` (`sp:190-233`).
- Słowo „Anulowane” istnieje tylko w pasku postępu żywego zlecenia (`progress.py:516, 532`); stan odcinka od właściciela nigdy go nie zwraca (`auto:6123-6155`).
