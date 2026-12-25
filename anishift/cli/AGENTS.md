# cli

Jedyna granica procesu: Typer entry point `anishift`. Bez subkomendy uruchamia Interactive CLI; techniczne subkomendy pozostają nieinteraktywne.

## Pliki

- `main.py` — Typer app, `main()`, `doctor`/`setup`/`run --preset`, grupy `watch`, `autostart`, `qbit` i `subs`; bare = Interactive CLI
- `console.py` — jedyny właściciel rekonfiguracji stdout/stderr na UTF-8 + check dla doctora
- `run.py` — wspólny, UI-neutralny preflight Auto (także dla podzbioru grup) i wykonanie zaakceptowanego planu
- `exit_codes.py` — kody wyjścia i `run_exit_code()` wspólne dla `run --preset` i okna partii
- `watch.py` — granica rezydenta bez renderera: blokada, IPC, obserwator plików i ikona; `run_daemon` to stara pętla tylko dla testów porównawczych
- `control.py` — cienki klient rezydenta: `open_control()` (start na żądanie) i `resident_status()`
- `resident.py` — `ResidentSession`: biblioteka, rezerwacje, podgląd, zewnętrzne źródła, Start i wynik przez kanał
- `interactive/` — Home, jeden renderer Prompt Toolkit, maskotka, Settings, Manual, panel i wspólny postęp
- `interactive/state.py` — `StateController`: szkielet panelu, klawisze, workery, zdarzenia ownera. Treść zakładek
  w czystych `state_subscriptions.py`, `state_processing.py` (z Historią), `state_library.py` i liściu
  `state_texts.py`; importy tylko `state` → `state_*` → `state_texts`. `PANEL_ACTIONS` leży w `actions.py`.
- `interactive/mal_list.py` — zakładka Lista (`MalListTab`) i logowanie w Ustawieniach (`MalAccount`); render w
  `mal_list_view.py`. Lista idzie poleceniami `list_*` z własnych sesji poza wątkiem interfejsu, nigdy w `status`
  ani w zdarzeniu (`list_changed` niesie tylko rewizję). Tabela dostaje tylko wiersze widocznego okna; szerokości
  kolumn liczy się raz na zestaw wpisów i wybór kolumn (`KindView.widths`), a kolejność alfabetyczną (`KindView._places`)
  raz na zestaw nazw, więc ruch kursora nie przelicza listy. Tytuł nazywa `shown_name` (angielski, inaczej z MAL), także w sortowaniu i remisach. Kursor trzyma
  numer MAL (`KindView.chosen_id`, ustawia go tylko `point`) i czeka na swój tytuł, gdy lista jest chwilowo pusta. `/`
  filtruje w trakcie pisania, jak w Bibliotece. Ekran `AnimeScreen.LIST` różni się od innych tabel tylko w `table_of`,
  `_context_rows` (filtry w dwóch liniach) i `_pinned_rows`: pod tabelą stoją zawsze cztery wiersze, najpierw komunikat
  i stan połączenia (`_notice`: obok siebie albo stan pod spodem), a w pozostałych opis wpisu pod kursorem
  (`AnimeSnapshot.described`), od ukrytych kolumn (`_description`). W niskim oknie `_mal_notice_rows` oddaje wiersze
  opisu, żeby filtry i wiersz kursora zostały. Wyniki szukania w MAL (`N`) to osobny ekran `AnimeScreen.FOUND` tej
  samej tabeli. Testy: `test_interactive_mal_list.py`.
  - `G` przełącza anime i mangi. Wszystko, co dotyczy listy jednego rodzaju (wpisy, filtr, kolejność, zaznaczenia, kursor,
    wyniki `N`), trzyma jego `KindView` w `mal_list_rows.py`, a `MalListTab` wspólne połączenie, kolejkę zmian, cofanie i
    komunikat. Numery anime i mang się powtarzają, więc zmianę kierujesz według `Operation.kind`, nigdy według pokazanego
    rodzaju, a okładki mają osobny `CoverStore` na rodzaj. Testy: `test_interactive_mal_list_manga.py`.
  - Słowa różne dla anime i mang (filtry, kolejności, stopka, pomoc, odpowiedzi) stoją tylko w `mal_list_view.WORDS`.
  - Okna wyboru (kolumny w `column_form.py`, kolejność w `order_form.py`) rysuje wspólne `menu.paint_choices`: `[x]`,
    gdy można zaznaczyć kilka, `●`, gdy tylko jedno. Powtórzenia klawisza, który zamknął okno, nie trafiają w listę pod nim (`_orders_closed`).
  - Każda lista ze znakami, także w Ustawieniach (`_mark_option`) i Ręcznym, działa tak samo: kliknięcie albo `Space`
    przestawia znak i od razu działa, a lista zostaje; `Enter` zaznacza i wraca, `Esc` wraca (właściciel, 2026-12-25).
    Kolumny zapisują się dopiero przy zamknięciu okna. W Wyniku i przy odcinkach w Ręcznym `Enter` też przestawia znak, bo
    obok stoją wiersze z działaniem. Źródło i czytanie w Ręcznym wybiera `Enter` albo podwójne kliknięcie, bo to krok dalej.
- Prawy przycisk myszy kopiuje zaznaczenie, a bez zaznaczenia wkleja schowek (`ClickKind.PASTE`) do otwartego pola tekstu.
  Pole zgłasza widok przez `open_field`; bez niego schowka nie czytasz. Schowek systemu czyta tylko
  `anime_clipboard.read_text`, a zapisuje `copy_text`; `get_app().clipboard` to pamięć samego panelu. Z pola
  z kluczem (`TextInput.secret`) nic nie wychodzi do schowka systemu.
- `interactive/mal_list_edit.py` — zmiany z zakładki Lista: `Operation` (jedna zmiana jednego albo wielu wpisów i jej
  cofnięcie), `Speech` (wiersz komunikatu), `EntryForm` (formularz). Testy: `test_interactive_mal_list_edit.py` i na
  prawdziwym rezydencie `tests/application/test_mal_list_panel.py`.
  - Zmianę wpisu robisz tylko przez `MalListTab._push`: pokazuje ją od razu, a jeden wątek `_work` wysyła zmiany po
    kolei i czyta listę dopiero po nich, więc strona nie gubi ani nie dubluje zmiany bez odpowiedzi.
  - Po zerwanym połączeniu nie wysyłasz zmiany drugi raz, bo krok policzyłby się dwa razy po restarcie rezydenta;
    `_check_lost` czyta listę i mówi, czy zmiana weszła.
  - Zmieniony wpis zostaje na swoim miejscu (`KindView.held`) do następnego filtra, sortowania, szukania, `R` albo wejścia na
    zakładkę, bo po ostatnim odcinku następne `+` trafiłoby w sąsiada.
  - Zaznaczenia (`KindView.marks`) trzymają numery MAL i obejmują tylko wpisy z listy widoczne w bieżącym filtrze i
    szukaniu. Gdy któreś zniknie bez klawisza właściciela, `_tell_lost` mówi to, a `_misses` zatrzymuje najbliższy klawisz
    zmiany, bo trafiłby w wiersz pod kursorem.
  - Terminal nie zgłasza puszczenia klawisza, więc ten sam klawisz w odstępie do `actions.HELD_KEY_S` jest przytrzymany:
    `_holds` nie pozwala mu potwierdzić pytania, usunąć, zapisać formularza ani zmienić ponad 20 wpisów. Test, który
    naciska klawisz drugi raz osobno, używa `_keys`.
  - Formularz zapisuje się przy każdym wyjściu (`_save_form`), nigdy w trakcie zmian, bo samo przejście przez Obejrzane
    ustawiłoby na MAL pełną liczbę i datę końca. Każda nowa droga z Listy pyta najpierw `StateController._kept_by_form`:
    `leave_form` zapisuje albo zostaje z pytaniem, bo formularz za inną zakładką przepadłby po cichu. `close` czeka, aż
    rezydent odbierze ostatnie zmiany, bo ich wątek ginie razem z panelem.
  - Po końcu rezydenta (`end`) `_Line` nie otwiera połączeń, bo nowe uruchomiłoby następnego; pozwala na to dopiero `Enter`
    w formularzu. `holding` trzyma okno, dopóki na Liście stoi zmiana, która nie poszła.
  - Odpowiedź, której numer wersji nie jest następny po znanym, każe przeczytać listę od nowa, bo między nimi zaszła
    zmiana skądinąd (`_accept`). Zmiana numeru konta w `list_status` kasuje cofanie (`_follow_account`).
  - `D` i `S` oddają wpis przez `open_anime` (`Opening`) do `StateController._open_from_list`; bez znanego numeru AniList
    pytają rezydenta poza wątkiem interfejsu, a każdy inny klawisz odwołuje to otwarcie (`_opening`). `AnimeController`
    pamięta wpis w `_from_list` i wraca przez `AnimeResult.LIST`; zapis i odmowa szkicu wracają przez `link_list`.
  - `E` w Bibliotece i w odcinkach subskrypcji idzie przez `MalListTab.watch` na własnym połączeniu. Cofnięcie trafia na
    stos Listy (`_undo`), bo `Ctrl+Z` na innych zakładkach cofa to, co dotąd. Odmowę po zmianie zakładki mówi Lista.
  - `N` na wyniku wyszukiwarki i na liście odcinków w Anime otwiera formularz Listy nad nimi, bez zmiany zakładki, bo
    zmiana zakładki z Anime kasuje ekran otwarty z innej zakładki. Formularz nie ma okruszków, bo kliknięty okruszek
    naciska `Esc` kilka razy i odpowiedziałby na pytanie formularza. `StateController._shows_list` mówi, że widać Listę albo ten formularz; nowe
    miejsce, które pyta o zakładkę Lista, pyta o niego. Do wyjścia z zakładki Anime `MalListTab` jest wtedy otwarta
    (`_visiting`, `enter`), więc koniec rezydenta, zmiana na MAL i zmiana konta działają jak na Liście, a odpowiedź stoi pod
    wynikami (`found_notice`). Klawisze wyników przechodzą najpierw przez `handle_found`. `Ctrl+Z` cofa stamtąd tylko
    zmianę zrobioną w wynikach (`Operation.searched`), gdy jest ostatnia na stosie, bo zmiany z Listy tam nie widać.
  - Tytuł spoza listy dla `N` czyta z MAL `list_title` po numerze, bo `list_find` szuka po nazwie, oddaje 25 tytułów i nie
    gwarantuje tego właściwego. Testy: `test_interactive_mal_list_search.py`.
  - Tytuł spoza listy (`listed=None`) liczy się w Wszystko i Oglądam i stoi na górze kolejności domyślnej; `Del` ukrywa go
    od razu, bo niczego nie usuwa z MAL.
  - Testy przejść między zakładkami: `test_interactive_mal_list_links.py`.
  - Opisy klawiszy Listy leżą w `mal_list_view.WORDS` (`ScreenActions.descriptions`), bo te same klawisze znaczą
    co innego w innych zakładkach.
- `interactive/anime_columns.py` — jedyny opis kolumn wszystkich tabel panelu (`Column`, `Table`): etykieta, pole wiersza,
  wyrównanie, limit szerokości i kolejność znikania. Z niego biorą się nagłówki, szerokości, opis ukrytych wartości i okno
  wyboru, więc nowa kolumna Listy to wpis w `MAL_ANIME_CHOICE` i jej wartość w `mal_list_view._VALUES`.
  - Klawisz `W` (`actions.COLUMNS`) otwiera okno `ColumnForm` z `interactive/column_form.py` nad Listą i sezonem; trzyma je
    `StateController` (`_window`), a nie zakładka, i zapisuje przy każdym wyjściu (`_close_window`), także przez
    kliknięcie zakładki, schowanie i zamknięcie panelu. Podpowiedź `W kolumny` stoi w stopce tylko wtedy, gdy nie dokłada
    linii i nie wypiera innej (`pack_footer`), bo dodatkowa linia przesunęłaby tabelę. W tym samym `_window` stoi okno sortowania sezonu
    (`G`, `OrderForm`), takie jak na Liście.
  - Wybór leży w `settings.json` (`mal_anime_columns`, `mal_manga_columns`, `season_columns`), a układ początkowy w
    `config/user_settings.py`. `ChosenColumns` czyta plik od nowa przy każdym otwarciu okna, żeby drugie okno panelu nie
    cofnęło wyboru z pierwszego. Nieznaną nazwę pomija `ColumnChoice.known`.
  - Układ początkowy znika w kolejności `ColumnChoice.leaving`, każdy inny od końca (`_leaving`). Kolumny `kept` nie
    znikają nigdy.
  - Testy: `test_interactive_columns.py`.
- `interactive/anime.py` — `AnimeController` (stan, klawisze, mysz, workery); importy `anime` →
  `anime_season` → `anime_season_view` → `anime_rows`/`anime_releases`
  → `anime_texts`, który importuje tylko liść `state_texts` (słownik stanów, `refusal_text`). Render w `interactive/anime_view.py`;
  `AnimePanel` posiada zaznaczenie, kopiowanie i wiersze.
- `interactive/anime_season.py` — widok sezonu w zakładce Anime (`SeasonView`: sezon, format, kolejność, kursor i odczyty;
  `SeasonCovers`: okładki), a słowa, wiersze i stopka w czystym `anime_season_view.py`. `anime.py` ma tylko przejścia
  (`_Screen.SEASON`, `_season_key`, `_from_season`), tabela to `SEASON_CHOICE` w `anime_columns.py`.
  - Odpowiedź trafia do swojego sezonu (`_Reading`), a widok pokazuje tylko wybrany, więc spóźniony odczyt niczego nie
    podmieni. Odczyt idzie własnym połączeniem, bo `cancel()` przerywa odczyty wspólnego. Panel pamięta odpowiedź godzinę,
    także nieudaną, bo rezydent trzyma tylko 4 sezony; `R` pyta zawsze. Po `←→` odczyt czeka `_SETTLE_S`, żeby
    przytrzymana strzałka nie zużyła limitu AniList na sezony, które tylko mija.
  - `←→` zmienia tu sezon, a nie zakładkę (`AnimeController.takes_arrows`); pomoc `?` zdejmuje wtedy strzałki z `Tab zakładki`.
  - Wiersze i szerokości (`SeasonView.rows`, `widths`) buduje się raz na odpowiedź, listę MAL i subskrypcje, a szerokości
    też na wybór kolumn, dla całego sezonu, więc filtr nie rusza kolumn, a ruch kursora nie przelicza tytułów.
  - Okładki sezonu pobiera panel (`CoverFetcher` z `mal_list.py`) do `config/season-covers/`, bo z `config/covers/` rezydent
    usuwa każdą okładkę spoza swoich tytułów. Odcinki otwarte z sezonu biorą okładkę stamtąd (`season_covers`).
  - Po końcu rezydenta (`end`) widok o nic nie pyta, bo nowe połączenie uruchomiłoby następnego.
  - Przeglądarkę otwiera tylko `watch_trailer` (klawisz `T`), wymienialnym `open_browser`; test podstawia własne.
  - Testy: `test_interactive_anime_season.py`.
- Słowo i styl każdego stanu (odcinek, pobranie, wiersz Przetwarzania, automat) daje jeden słownik
  `state_texts.STATES` przez `state_word`/`state_style`; nie wpisuj słowa stanu literałem. Stan odcinka z owner
  (`state`, `reason`) tłumaczy jedno `anime_texts.episode_state`, wspólne dla widoku odcinków i listy Subskrypcji.
  Kolumna Stan Biblioteki ma własne słowa (`state_library`).

## Proces, rezydent i IPC

- `main()` woła `configure_utf8_streams()` PRZED jakimkolwiek outputem, dopiero potem logger
  (`setup_mode_from_env()` bez sinka terminalowego, zawsze `shutdown_logger()`); diagnostyka idzie do
  `logs/anishift.log.jsonl`, nie dodawaj sinka konsolowego. `configure_utf8_streams()` znosi `None`, `StringIO`
  i strumienie bez `reconfigure`, jest idempotentne. `main.py`, `console.py`
- Jedna droga budowy fasady: `bootstrap.production_service()`. Ciężkie importy odraczane lokalnie
  (`noqa: PLC0415`): `doctor`, `setup`, `run --preset` i `watch` nie ładują Prompt Toolkit ani
  `cli.interactive` (testy CLI). Opcje to uniksowe flagi (`--force`, `--preset`).
- `main._default` łapie `ControlError`, zgłasza po polsku błąd połączenia i kończy `EXIT_REFUSED`; cleanup usług
  biegnie też, gdy budowa sesji zawiedzie. Ukryte flagi `--resident` niczego nie zmieniają (`del resident`).
- `watch resident` to ukryty alias `watch`; `watch batch` odmawia z wyjaśnieniem zastępstwa. Panel i `run --preset`
  łączą się z ownerem lub uruchamiają go na żądanie; zamknięcie panelu nie anuluje zaakceptowanej pracy. Status
  sprawdza też dawną blokadę, by wykryć stary proces.
- `run_resident()` zdobywa blokadę PRZED zapisem `instance.json` i klucza: przegrany wyścig kończy się
  `EXIT_REFUSED` bez śladu w katalogu stanu. `DirectoryWatch` startuje przed pierwszym uzgodnieniem biblioteki,
  zamyka się przed zwolnieniem blokady; zdarzenia i kontrola idą do jednego ownera, tylko inspekcja w puli I/O.
  Transport zamyka `_close_acquisition` po `_close_client`; `AutomationOwner.serve` go nie zamyka. `watch.py`
- `spawn_resident()`: `pythonw -m anishift.cli.main watch resident`, `DETACHED_PROCESS | CREATE_NO_WINDOW`, `DEVNULL`.
- `resident_status()` nie startuje rezydenta: czyta `instance.json` i próbuje `status`; tylko udana odpowiedź
  dowodzi działania. `open_control()` to jedyny start na żądanie klienta. `control.py`
- Auto, Ręczny i regeneracja idą przez `ResidentSession`; panel dostaje `PlanPreview`, nie graf. Osobna sesja
  edycji chroni wybrane grupy od zaznaczenia do Start lub Esc. Zewnętrzne źródła rejestruje się ponownie przy
  podglądzie po odświeżeniu biblioteki. „Dokończ poprzednią pracę” wymaga zakresu grup zapisanego zlecenia;
  `plan_resume` czyta zweryfikowany pozostały graf, Start zachowuje ID zlecenia. `resident.py`
- Kliknięcie wyniku w zasobniku otwiera Bibliotekę; odcinek wybiera tylko set ID zwalidowany przez ownera, nieznany
  callback nie zgaduje. `panel_open` niesie nawigację; nowy panel dostaje cel przez `panel_attach` po subskrypcji,
  z rewalidacją. Settings odkłada nawigację do końca edycji; zwykła aktywacja ikony prosi o Home.
- `episode_offer_start/get` i `episode_choose` współdzielą kanał katalogu; oferta należy do jego sesji. Panel woła
  `get` po starcie i `episode_offer_partial`, przyjmuje tylko rosnące rewizje, `failed` kończy ofertę niezależnie
  od rewizji, `interrupt_reads` ją unieważnia. Partie idą głównym kanałem i przeżywają rozłączenie.
- Mutacje odcinków wymagają jawnego `command_id`; zachowuj go przy odzyskiwaniu odpowiedzi. `ControlError.connection_lost`
  (EOF/OSError, timeout, obcy `command_id`; nie `request_too_large`) zamyka połączenie w `ControlClient.call`;
  następne wywołanie łączy się od nowa i niczego nie powtarza. Spóźniona odpowiedź ginie z połączeniem — wynik
  odzyskuje receipt przy powtórzeniu z tym samym `command_id`. Utrata obserwacji woła `disconnect()`: zamyka
  bezczynne kanały, zachowuje kanał katalogu z `_open_offer` i wywołania w toku; po `observe` panel odzyskuje ofertę
  przez `get`. Tylko odebrana odmowa kończy partię D; błąd bez odpowiedzi zachowuje `command_id` do ponowienia
  Enterem. `platform/local_control.py`
- Restart rezydenta sugeruje tylko IPC INTERNAL + `command_failed` nowej operacji katalogowej.

## Wyjście nieinteraktywne

- `run --preset`: `0` sukces, `1` odmowa startu, `3` niepełny/failed, `4` anulowany; `2` zarezerwowane dla Typera.
  Odmawia PRZED wykonaniem przy pustym workspace, braku gotowej grupy albo blokującym `PlanProblem`; odmowa to
  zdanie + hint, nigdy traceback. `main.py`
- Cały output nieinteraktywny idzie przez `_safe()` → `sanitize_event_message`; nie echuj `str(exc)` ani ścieżek.
  `_QuietRunEvents` celowo gubi eventy postępu, żeby raport był parsowalny.
- Interactive Auto i `run --preset` dzielą `prepare_auto_run()`; `execute_auto_run()` deleguje do `execute_plan()`
  używanego też przez Manual. Nie dubluj discovery, planowania ani wykonania. `run.py`
- `run_interactive(service, batch=...)` zwraca kod jak `run --preset`, po wyniku odlicza 10 s w `_handle_idle`;
  `interrupt` w partii anuluje run i kończy kodem 4. Test budujący aplikację ręcznie ustawia `_batch` i `_closing_at`.
  `anishift subs` (`list`, `check`, `remove`) działa przez ownera.

## Renderer i wejście

- `TerminalRenderer` jest jedynym ownerem aplikacji Prompt Toolkit, klawiszy i alternate screen przez całą sesję;
  nie zastępuj go `console.screen()` (Rich pomija alternate screen przy części `legacy_windows`). Zachowaj
  `mouse_support=True`; redraw do 30 fps, resize i zegar co 100 ms. `interactive/prompts.py`
- Render nie robi I/O, sieci ani kodowania obrazów (klatka odświeża się cyklicznie); okładki bierze z pamięci
  `CoverImages`. Wyjątek: `_offset` i `_visible_count`, bo budżet wierszy znany jest dopiero w renderze. Opóźnione zapisy sprawdza `after_render`.
  `_fit_frame` obcina KAŻDY wiersz do szerokości terminala; szerszy zawinąłby się i przesunął raster maskotki.
- Klawisze mają jedną tabelę `_NORMALISED_KEYS`. Na Windowsie klawisz specjalny ma puste `data`, więc `Keys.Any`
  zlepia je w `"any"` — nowy klawisz MUSI dostać własny binding. Paste: `Keys.BracketedPaste` → `paste:`.
  Backspace i Ctrl+Backspace to ten sam `Keys.Backspace` (`Keys.ControlH`); różni je tylko `data`, a czytnik VT
  i konsolowy Windowsa wysyłają `\x7f`/`\x08` odwrotnie. Który bajt znaczy Ctrl, ustala raz `_ctrl_backspace_data`
  przy tworzeniu aplikacji; nie dopisuj `Keys.Backspace` ani `Keys.ControlH` do tabeli.
- Kółko wymaga `_WheelControl` (domyślny scroller gubi zdarzenie przy klatce równej oknu); nie zastępuj go
  `ScrollablePane` ani drugim oknem. Przelicza pozycje znaków na komórki przed callbackiem — CJK i znaki łączące
  muszą zgadzać się z mapą trafień.
- Edycja tekstu ma jeden model `interactive/text_input.py` (`Buffer`/`Document`): wyszukiwarka, zakres, ścieżki
  Manual i ustawienia dzielą kursor, zaznaczenie, kasowanie i undo; nie dopisuj operacji na stringach w
  kontrolerach. Edytor odrzuca znaki sterujące i maskuje sekrety; kursor podświetla istniejący grafem, nie wstawia
  znaku. Kopiowanie zaznaczenia wygrywa z wyjściem przez Ctrl+C. Fokus posiada `AnimeController`; niejawna
  aktywacja (znak, paste, Backspace) tylko w zapytaniu; Tab/Backtab zawsze przełączają, zachowując drafty, gasząc
  fokus i unieważniając spóźnione dopełnienia. `anime_clipboard.py` wysyła do `clip.exe` UTF-16LE z BOM.
- Mysz ma jedno źródło `interactive/pointer.py` (`PointerGesture`, tagi `mark_row`/`mark_target`/`mark_crumbs`,
  pola `TextInput.render`). Anime idzie `app` → `state` → `AnimePanel`, reszta przez `FrameSelection`;
  `app._follow_click` zamienia `Click` na istniejące ścieżki klawiszy. Drugi klik działa na kursor z pierwszego,
  bez ponownego `select`, bo lista może się przesunąć; ekrany tekstowe tagują `mark_row(..., opens=False)`.
  Gesty, hover i zaznaczenie: `test_interactive_mouse.py`, `test_interactive_hover.py`.
- Paleta ma jedno źródło `interactive/palette.py` (gradient wordmarku i pasków, `brand_accent` przez
  `push_theme(BRAND_THEME)`); `purple_bold` nie występuje w widokach (test). Czerwień gradientu to nie błąd, błędy
  mają styl `error`. Nie twórz palety, tła ani separatorów specyficznych dla Anime.

## Panel

- Cztery zakładki mają jeden słownik klawiszy (`actions.py`); stopka i pomoc `?` powstają z `ScreenActions`, łańcuchy
  `if` obsługi zostają. Zestawy klawiszy, ciche aliasy, stopkę, `_DESCRIPTIONS` i `mark_keys` pilnuje
  `tests/cli/test_panel_keys.py`. Układ ramki, puste listy i progi wysokości: `test_panel_frame.py`,
  `test_anime_view.py`, `test_library_columns.py`. `anime_view.shown_rows` to jedyna liczba wierszy renderu i
  stronicowania; `AnimeFrame.first_row` i `_anime_top` służą trafieniom myszy; puste teksty list tylko z
  `StateController._empty_text`. Linia statusu (`_global_status`) liczy wyłącznie `material_counts` ownera.
- Del w Przetwarzaniu działa na zaznaczonych (`_marks`, wspólne z Biblioteką), inaczej na wierszu pod kursorem: pliki
  na dysku (`deletable_set`) idą do Kosza, reszta (`cancel_target`) jest od razu, bez pytania, anulowana na własnym
  wątku (`_cancel_now`). Jedno Del to jedna partia dla obu rodzajów (`Removal`), więc jedno Ctrl+Z cofa je razem.
  Wiersz, którego nie da się zabrać, mówi dlaczego (`delete_refusal`). `_cancelled` chowa wiersze celu do snapshotu bez
  nich, odmowa je przywraca z komunikatem; ile odcinków obejmuje paczka albo zlecenie, mówi `shared_removal`.
- Del trafia w wiersz, który pokazała ostatnia klatka: wiersz zabrany spod kursora przez ownera pochłania to naciśnięcie
  (`_row_replaced`), a Del trzymane po ostatnim odcinku tytułu nie przechodzi na listę tytułów (`HELD_KEY_S`), bo
  skasowałoby cały następny tytuł.
- Odmowy i usunięcia, które stanęły, zbiera `DeleteRun` (`_deletes`) do pierwszego klawisza innego niż Del, także przez
  zmianę zakładki; każdy komunikat, który by je zasłonił, dokleja je przez `_show_standing`. Wiersz liczy się raz
  (`removal_id`). Powód każdego nowego `DeletionStop` ma tekst w `LIBRARY_PROBLEMS`.
- Anulowany odcinek, który wraca w snapshocie jako `handed_off`, był gotowy przed anulowaniem: `_note_ready` zdejmuje go
  z liczby anulowanych i mówi to właścicielowi.
- Ctrl+Z dotyczy zakładki, w której je naciśnięto (`undo_removal(processing=...)`), i zawsze odpowiada: podczas trwającego
  usuwania albo cofania komunikatem. Wejście na zakładkę Anime odświeża stany odcinków w tle (`_switch_tab` →
  `reread_episode_states`).
  Anulowanie znaczy „zatrzymaj”: anulowane zlecenie blokuje Auto dla tej samej wersji źródła jak błąd
  (`control._latest_request_blocks`); wraca tylko przez jawne P albo nową wersję źródła.
- Anime czyta katalog, oferty, pobrania i `subscription_add` przez `ResidentSession`; nie ma katalogu grup, receipt
  i przyjęcia należą do ownera, kolejność premier daje fasada. Korelacja po `command_id` + kluczu odcinka. Esc/Tab
  odrzucają spóźnioną nawigację katalogu, nigdy przyjętej partii.
- D wysyła najwyżej 100 kluczy (nowe i powtórki razem) trwałą partią ownera; aktywne wiersze dostają wskazówkę
  anulowania zamiast duplikatu. Nieznany wynik zachowuje ID/payload do ponowienia Enterem; świeży kontroler czyta
  `episode_states`. Pauza globalna nie blokuje D/I/P; O poza zapytaniem przełącza automat i nie ponawia odmowy.
- Odcinek z `EpisodeStatus.retry_group` (nieudane lub anulowane przetwarzanie, wideo na dysku) jest niewybieralny i nie wchodzi do
  partii D. P, a bez zaznaczeń także D, oddaje grupę przez `take_retry`; `StateController` otwiera Przetwarzanie
  jak `show_processing`, stawia kursor na tym wierszu i od razu ponawia go przez `_retry_now`, jak P w
  Przetwarzaniu. Samo D/P niczego nie pobiera, chyba że stan zdążył się zmienić i owner zwróci `reacquire`.
- Lista wydań to `episode_selection.visible(offer.candidates, offer.suggestion)` — nie filtruj jej w UI drugi raz.
  Kursor, zaznaczenia i sugestia śledzą wiersze po hashu lub równości, nigdy po indeksie oferty. Odmowa z
  `REPEATABLE_REASONS` zostawia listę z P (`_repeatable_offer`). `_Screen.FILES` to tylko wybór pliku paczki.
  `cancel()` (zmiana zakładki, ukrycie panelu) zamyka ofertę razem z kanałem katalogu, więc wraca z listy wydań do
  odcinków z komunikatem; „wysyłam” wiąże `_choice_generation`, nie flaga. D i Enter na liście wydań zawsze coś mówią.
  `_REASON_TEXTS` pokrywa dokładnie `episode_identity.REASONS`; błąd programistyczny oceny tożsamości przerywa
  podgląd, loguje tylko `error_class` i nie tworzy niepewnej sugestii.
- Film ma jeden wiersz i `EpisodeKey(id, 1)`. Zakres zastępuje zaznaczenia; nawigacja zachowuje zaznaczenia i kursor.
  Pusty wynik AniList nie otwiera fallbacku Nyaa; brak mapowania ani.zip zachowuje odcinki AniList.
  `anime_view.spinner_frame` to wspólna animacja Anime i Manual.
- Terminy ponowienia: `provider_locks` ownera albo `AcquisitionService.blocked_until`; render odliczania nie odpytuje.
- Draft subskrypcji liczy lokalnie `subscription_texts.subscription_draft` z `cut_point`/`is_target` fasady. Udane
  dodanie zamawia zaznaczone zwykłą partią D z własnym `command_id`; odmowa partii nie cofa subskrypcji. Partia
  draftu raportuje przez `notify_list`, nieznaną odpowiedź ponawia `replay_list_batch` z tym samym ID, a
  `_list_hold` trzyma spóźnione komunikaty, aż `show_list` otworzy listę.
- Subskrypcje renderują wiersze `subscriptions_list`; stany i kolumny tylko z `subscription_texts` (`row_state`,
  `row_columns`, `row_summary`), polskie zdania tylko z `notice_text` fasady. Widok odcinków subskrypcji oddaje
  W/R/F/X przez `take_subscription_command`, a odtwarzanie przez `take_playback` (`_play` → `_open_episode`
  Biblioteki), więc workery zostają w `StateController`. T tylko na celu z `polish_wait_until`; odmowa
  `target_not_waiting` odświeża stany. Czas wyniku sprawdzenia mierzy wstrzyknięty zegar (`CHECK_SHOWN_S`). Zmiana
  zakładki porzuca kontekst subskrypcji z edytorem zakresu i zaznaczeniami, nie przyjętą partię. Układ i teksty:
  `test_subscriptions_panel.py`, `test_subscription_draft.py`.
- Przetwarzanie używa `_processing_rows` do renderu, wyboru i akcji. Wiersz z `entry_title` ownera nazywa
  `state_library.episode_name` jak Biblioteka („<tytuł wpisu> · SxxEyy · <tytuł odcinka>”, tytuł odcinka z
  `_episode_info`, czytany raz na wpis po wejściu na zakładkę); bez wpisu zostaje nazwa pliku. Wiersz zlecenia wymaga dowodu rozpoczętej,
  nieterminalnej pracy (`RichRunProgress.group_active`); `accepted` może mieć wykonujące się taski, sam cache postępu
  nie wystarcza; żywe zlecenie bez taska to przygotowanie. Niepewne pobranie ma wiersz tylko z `admission_id`, bo
  bez zamówienia nie ma czego anulować. Hashe tylko
  ze snapshotów ownera. Nieznane fakty zostają nieznane; brak odczytu zachowuje ostatnie zweryfikowane wartości.
  Nieudane albo anulowane zlecenie (`failed`/`partial`/`cancelled`), którego wideo źródłowe owner widzi na dysku
  (`_local_primary`), przychodzi jako wiersz `waiting`
  z `attention` i `reason=processing_failed` (`Błąd przetwarzania`, licznik „do sprawdzenia”); zostaje do ponowienia.
  Z polem `retry_at` czeka na automatyczną powtórkę: etykieta „Ponowię o HH:MM”, licznik „w kolejce”.
  P na nim (`failed_group`, `_retry_now`) ponawia od razu, bez ekranu propozycji i bez Enter: `retry_proposal`
  ownera, potem `_execute_retry` (`resume` → `plan_resume`, `manual` z zapisanymi intencjami → `plan_manual`, obie
  przez `reserve` i `start`; `reacquire` → `reacquire`; `manual` bez intencji kończy się odmową z drogą do
  Ręcznego) i komunikat `Ponawiam · <nazwa>`. Bez `retry_at` nic nie ponawia go samo. P na nieudanym
  pobraniu (`failed_order`) zamawia to samo wydanie (`episode_reorder`). Owner daje `set_id` =
  `unrecorded_set_id(group_id)` każdemu wierszowi `waiting`, którego grupa leży na dysku poza `_ready_library` i nie ma
  trwającego zlecenia (`_deletable_groups`); ta przestrzeń nazw nigdy nie trafia w zestaw Biblioteki, a nieudana grupa
  Biblioteki nie dostaje Del. Wiersz chowają tylko `_hidden` i aktywne usuwania (`deleting_sets`), nie historyczne
  `pending_deletions`.
- P w Historii (H → P) nadal tylko przygotowuje propozycję ponowienia ownera, bo pozycja Historii bywa też
  ukończonym materiałem, dla którego `manual` oznacza wybór zakresu przebudowy: lokalna praca idzie Enterem do
  Ręcznego z rewalidacją, zdalna dostaje jawne powtórzenie przez `_execute_retry`. Pauza nie blokuje P; `Wstrzymane` i zamrożone liczniki tylko dla wierszy z `automatic` (brak pola =
  automatyczny).
- Historia (50 ostatnich materiałów): Enter waliduje przez `library_result`, F daje `playback=False`; błędy zostają.
- Biblioteka wysyła dokładne `LibraryFileIdentity` do walidacji ownera. Del nigdy nie pyta, także przy całym tytule i
  kilku zaznaczonych: ukrywa wiersze w tej klatce, a jeden wątek i jedna sesja usuwają zestaw po zestawie z jedną
  partią (`delete_set(preview, batch)`); odmowa jednego zestawu wraca sama. Ctrl+Z deleguje Undo do ownera, który
  przywraca całe ostatnie Del, a symetrycznie do Del od razu pokazuje wiersz „Przywracam…” przy każdym zestawie tej
  partii (`_restoring`, `undo_targets`, `batch_deletions`, `settled_restores` w
  `state_texts.py`; zestaw `unrecorded` w Przetwarzaniu jako „Przywracanie”); odmowa lub błąd przywracania usuwa go z komunikatem.
  Etykiety z `library_label` fasady i pól `series/season/episode` (`state_library._series_label`), inaczej z pliku.
  Brak akcji P i wiersza relokacji — owner sam ponawia relokacje. Odmowy przeżywają obce snapshoty, nie zmianę
  wyboru; spóźniony wynik nie nadpisze nowszego kontekstu. Testy: `test_library_actions.py`, `test_library_columns.py`.
- Biblioteka ma dwa poziomy: tytuły (`library_titles`: `entry:<id>` jeden wiersz na wpis AniList z `entry_title`, `name:<tytuł>`,
  „Nie rozpoznano” na końcu) i odcinki otwartego tytułu (`_library_title`, prezentacja `AnimeScreen.EPISODES`,
  okruszki `Biblioteka › <tytuł>`). Esc/Backspace/okruszek wracają na ten sam tytuł; zmiana zakładki zamyka tytuł,
  zaznaczenia, pole `/` i pytanie, filtr zostaje. `/` dopasowuje tytuł wiersza, `series`, tytuł z nazwy i `name`
  zestawów. Gdy zestawy otwartego albo zaznaczonego tytułu przechodzą pod inny klucz (rozpoznanie `name:` →
  `entry:<id>`), `_follow_title` idzie za nimi i pokazuje „Przeniesiono do <tytuł>”. Tytuły i daty odcinków czyta wątek `anishift-library-episodes`
  własną sesją; wynik innego tytułu ginie. Testy: `test_library_titles.py`.
- Okładka stoi po lewej, tabela obok niej z odstępem `_COVER_GAP`, a obie razem na środku okna, z równymi marginesami
  (`cover_columns`). Tabela jest tak szeroka jak jej treść, ale obok okładki nie węższa niż `LEAST_CELLS`; brakujące
  miejsce dostaje kolumna tytułu (`_layout`). Węższej tabeli nie wolno zostawić: okładka przesuwa ją o połowę swojej
  szerokości, więc nagłówek nie stałby wtedy nad nią. Przy braku miejsca najpierw skraca się tytuł, potem znika okładka.
  Filtry, okruszki i podsumowanie są tytułem tabeli: stoją zawsze tuż nad nią, na środku okna jak zakładki i klawisze,
  mają wspólny środek, nie wychodzą poza tabelę ani na okładkę, a za szerokie się skracają. Nowy ekran panelu nie ma własnego stylu: nagłówek to
  ścieżka `Zakładka › co`, także w formularzu wpisu, sortowaniu i kolumnach, a pod nią są wiersze z `❯`. Formularz wpisu
  nie ma nazw pól, a jego wiersze stoją na osi okna, pod `PANEL` (właściciel, 2026-12-25). Okładka nie przesuwa
  tekstu w pionie, więc `K` niczego nie podnosi ani nie opuszcza, chyba że filtry łamią się obok niej na więcej linii. Gdy
  wszystkie wiersze mają tę samą okładkę (odcinki jednego tytułu), slot stoi nieruchomo na środku wierszy listy;
  inaczej jest wyśrodkowany na podświetlonym wierszu (hover z `FrameSelection.hovered_row`, inaczej kursor;
  `highlighted_row`). Slot wyższy od tekstu stoi na jego środku i się nie rusza, a w niskim oknie
  odsuwa się od środka tylko tyle, żeby nie wejść na stopkę; niższy chodzi w pasie wysokości tekstu.
  Tak jest w każdej zakładce. Kursor przewinięty poza widok trzyma
  swoją okładkę przy krawędzi pasa od swojej strony, więc slot nie znika, a blok nie skacze. Tabele (`render_anime`) i lista
  Przetwarzania (`_list_lines`) podają tylko wysokość tekstu razem z tytułem i liczbę pustych wierszy na jego początku,
  a pionowe wyśrodkowanie, pas i to, czy slot się mieści, liczy jedno
  `cover_block`; wiersz, krawędź i kotwicę `place_cover`, kolumny `beside_cover` i `cover_columns`, okładkę
  `_place_cover`.
  `StateController.cover()` zwraca obraz tego wiersza. Każdy snapshot ownera i każdy render wołają
  `CoverImages.prepare`; jedyny wątek `anishift-cover` najpierw wczytuje zapisane ładunki SIXEL
  (`config/covers/sixel/<id>-<piksele>-v<wersja>.six`, zapis atomowy; wpis nieczytelny albo starszy niż jpg = brak),
  dopiero potem koduje brakujące i zapisuje je na dysk. `CoverImages.image` bierze okładkę tylko z pamięci: gdy jej
  nie ma, zwraca `None`, a okładka dostaje pierwszeństwo w kolejce i po przygotowaniu woła `changed`
  (`invalidate`); slot zostaje zarezerwowany, więc układ nie skacze. Bez SIXEL,
  miejsca albo okładki w snapshot `covers` klatka jest taka jak bez okładek. Testy: `test_library_covers.py` (układ),
  `test_raster.py` (rysowanie).

## Auto, postęp i maskotka

- Auto: przyklejony nagłówek (marka + maskotka), przewijana kolejka, przyklejona stopka. Maskotka tylko w
  nagłówku — rastra SIXEL nie da się przyciąć. `_QueueView.following` znaczy „na żywo”: przewinięcie odczepia,
  tylko `End` wraca do żywej pracy (nie do ostatniego pliku); `visible` ustawia `fit()`. Brak ekranu ładowania:
  `PREPARING` renderuje klatkę Home, skan startuje w tle (`_prewarm_workspace`). `interactive/app.py`
- `RichRunProgress` daje wiersze Rich Text temu samemu rendererowi; nie twórz `Live` ani `MultiProgressManager`.
  Procent tylko z pomiaru backendu (`progress_percent=None` = aktywność bez procentu), nigdy z upływu czasu. Zegar
  pobrań jest lokalny i monotoniczny, liczy obserwowany transfer, nie znaczniki pozyskania. Wycinanie etykiet
  ID-only należy do `from_snapshot`. Etykiety etapów tylko w `_ACTIVE_LABEL`/`_AUDIO_LABEL`; brak wpisu pokazuje
  `Przetwarzanie`. `_row_geometry` liczy z najdłuższej nazwy listy — każdy osobny wiersz dostaje te same `names`.
  Szczegóły: `test_interactive_progress.py`.
- Home: `Panel`, `Ręczny`, `Ustawienia`, `Wyjście`. Mutacje `settings.json`, `presets.json` i `.env` idą przez
  `AppService`. Manual trzyma drafty lokalnie, rejestruje pliki zewnętrzne przez `AppService`, waliduje
  `plan_manual()` i wykonuje ścieżką Auto. Wynik niepełny pokazuje się przez sanitizację w tym samym rendererze.
- Maskotkę animuje `TerminalRenderer.before_render`; konstruktor nie koduje obrazu, `run()` sprawdza SIXEL i metryki
  przed pętlą wejścia, bez placeholdera. Rozmiar w WIERSZACH (`MASCOT_FRAME_ROWS` × wysokość komórki), nie w
  pikselach. `native_image.native_cell()` pyta terminal tylko przy `isatty`, przywraca `ConsoleMode`, ma 250 ms; nie czytaj
  raportów terminala z workera ani przy klawiszach. `NativeCell.size` to komórka z raportu `16t` (układ, sloty);
  xterm.js (VS Code) zaokrągla ją do piksela, a obraz zajmuje `ceil(piksele / prawdziwa komórka)` wierszy, więc
  piksele okładki liczy `NativeCell.pixels` z obszaru tekstu `14t` (nigdy ponad raport), żeby obraz nie wszedł w
  wiersz pod slotem, którego nic nie kasuje. Powiększenie zmienia komórkę i rozmiar terminala, a xterm.js sam
  niczego nie zgłasza (brak trybu `?2048`): zmiana rozmiaru w `_before_render` sonduje ponownie (`_measure_again`,
  jedyny odczyt raportu w pętli, przed budową klatki), nowa komórka koduje maskotkę od nowa, a `CoverImages` przy
  innej `NativeCell` porzuca obrazy z pamięci i wyniki wątku dla starej. Rezerwacja i kasowanie: `cell_rows`/`cell_columns`, wordmark:
  `layout_rows`. Przesunięcie w prawo wspólne dla animacji (`_shared_right_shift`). `MascotController` nie ma
  workera ani zapisu do terminala. VS Code wymaga śledzonego `terminal.integrated.enableImages=true`.
- Renderer ma jeden slot obrazu (`NATIVE_IMAGE_ANCHOR`, kolumna liczona w komórkach); obraz klatki daje
  `image_provider` aplikacji (panel: okładka, reszta: maskotka). Okładkę i maskotkę rysuje i kasuje tylko
  `interactive/raster.py`, w zapisie samego Prompt Toolkit, bez osobnego zapisu w `after_render`: komórki slotu są
  spacjami ze stylem `class:raster-slot`, których żadna klatka nie używa, więc Prompt Toolkit nigdy w nich nie pisze;
  SIXEL jedzie jako `[ZeroWidthEscape]` (z `\x1b7`/`\x1b8`) przy komórce tuż za ostatnim wierszem slotu, której styl
  zmienia się z każdym nowym obrazem albo miejscem, więc Prompt Toolkit wypisuje go po tekście slotu w tej samej
  różnicy. Spacje, które zakrywał poprzedni obraz, dostają w następnej klatce styl `class:raster-release`, więc
  Prompt Toolkit je nadpisuje (pisanie znaku kasuje piksele komórki). Styl liczony jako treść daje tylko kolor
  (`fg:ansidefault`): Prompt Toolkit przycina końcowe spacje ze stylem bez koloru (także `bold`) przez `\x1b[K`, a
  `\x1b[K`, `\x1b[J` i ECH nie kasują pikseli. Zmiana rozmiaru i wyjście (`is_done`) przy narysowanym obrazie
  dają w `_drop_raster` `reset(leave_alternate_screen=False)` + buforowane `\x1b[2J`; pełne przerysowanie przy tym
  samym rozmiarze pisze każdą komórkę slotu i nośnik, więc nie potrzebuje kasowania. Domyślne `reset()` odsłania
  starą konsolę. Nie używaj `RIS` ani `\x1b[3J` — kasują
  historię użytkownika. Testy: `test_raster.py` z modelem ekranu `terminal_model.py` (bajty wyjścia → siatka
  komórek tekstu i pikseli, sprawdzana po każdym zapisie).

## Ustawienia

- Reguły zapisu: `docs/work/02-plain-cli/plans/05-panel-state-persistence.md` §1; zakresy resetu: `docs/reference/settings.md`. Każde
  wyjście utrwala `_pending` przez `SettingsController.close()` (`app._close_settings`, też z `finally` sesji).
- Strzałka na liczbie ląduje w `_pending` i utrwala się po `_SAVE_DELAY_SECONDS` w `after_render`. Wiersz niesie
  wartość z BUDOWY listy, więc natychmiast widoczna zmiana wymaga `_refresh_menu`. Nieudany zapis zachowuje
  `_pending` i błąd, idle nie ponawia co klatkę; dwa Ctrl+C po ostrzeżeniu porzucają edycję. Pierwszy wpisany znak
  ZASTĘPUJE zapisaną wartość (`_Editor.pristine`), Backspace ją edytuje.
- Reset ma jedną ścieżkę `_open_scoped_reset` → `_EditorAction.RESET_SCOPE` → `_reset_scope` (`_SCOPE_FIELDS`) i zawsze
  wchodzi w potwierdzenie. Idzie polami w kolejności ekranu, poza `translation`: najpierw `_TRANSLATION_MODEL_FIELDS`,
  bo reset silnika na `google` zdjąłby warunek modelu LLM. Receptury tylko przez
  `ResidentSession.recipes/update_recipe/reset_recipe`, nigdy drugi plik ustawień.
- `Cofnij` jest przyklejony poza przewijaną listą. Własny `_offset`: klawiatura dociąga (`_follow_cursor`), kółko
  odczepia; okno liczy liniowe `_visible_window`.
- Własne głosy to osobny poziom (`_voices_open`); `parse_setting_input` NADAL odrzuca `OBJECT_LIST` — kolekcję składa
  panel i zapisuje jednym `update_setting`. `_KNOWN_LAYOUT_GAPS` jest puste (test): nowe pole musi być osiągalne z
  panelu albo mieć powód w `_FIELDS_COVERED_ELSEWHERE`. Katalog modeli tylko do odczytu, probe po jawnej akcji.
- Lektor przy `elevenreader` ma sekcję SESJA (`_tts_items`): wiersz stanu z `elevenreader_session()` (aktualizuje go
  nagrywanie) i „Zaloguj (otwórz okno Chrome)” w wątku jak `_start_probe`: fasada tylko otwiera zwykłe okno Chrome i
  od razu wraca z „Otwarto okno ElevenReadera · zaloguj się i zamknij okno”; panel nie czeka na okno i nie sprawdza
  sesji. Pod nim „Wyloguj (usuń ciasteczka ElevenReadera)”: potwierdzenie `_EditorAction.SIGN_OUT` (odpowiedź
  obsługuje `_answer_sign_out`, nie `_submit_editor`), potem `elevenreader_sign_out()` w tym samym wzorcu wątku.
  Zajęty profil kończy obie akcje wspólnym `_PROFILE_BUSY`, nie czekaniem; `Esc` zwalnia panel, a spóźniony wynik
  ginie po `_generation`. Zaległe sprzątanie konta (`SessionRecord.cleanup_pending`) dodaje wiersz tylko do odczytu
  `elevenreader-cleanup` przy każdym silniku (sam wiersz w SESJA, gdy wybrany jest inny silnik) z wartością
  „posprząta następne nagranie”, bo sprząta wyłącznie gospodarz nagrań. Etykiety
  głosów pochodzą z `ELEVENREADER_VOICES` fasady, nie z listy w panelu.
- Picker naprawia nieaktualny alias Palantira bez oznaczania gotowości; `engine_availability()` sprawdza wybrany model.

## Testy

```bash
uv run pytest tests/cli -v
```
