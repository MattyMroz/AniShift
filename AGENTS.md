# AniShift

Terminalowy lektor anime po polsku: MKV → napisy → tłumaczenie → TTS → merge. Siostra MangaShift.

Uruchamianie i bieżący interfejs: `README.md`. `docs/work/00-rebuild/masterplan.md` jest historyczną roadmapą; aktualny frontend to Prompt Toolkit w `anishift/cli/interactive/`: Home (Panel, Ręczny, Ustawienia, Wyjście) i Panel z pięcioma zakładkami: Anime, Lista, Subskrypcje, Przetwarzanie, Biblioteka. Pomysły i odłożone etapy: `docs/ideas.md`.
Wzorzec do recyklingu struktury i nazewnictwa: `../MangaShift/mangashift/` — bierz dobre, słabe rób lepiej.

## Bramki jakości (przed każdym commitem)

```bash
uv run ruff check anishift/ tests/
uv run ruff format --check anishift/ tests/
uv run mypy anishift/ tests/
uv run pytest -n 6
```

Zawsze na `anishift/ tests/`, nigdy na podkatalogu — na podkatalogu ruff sypie setkami fałszywych błędów.

## Twarde reguły

- Kod, komentarze, nazwy i wszystko związane z gitem/GitHub (branch, commit, PR, issue, label) po angielsku. Rozmowa z userem po polsku. Kopiuj wzorce już zastane w repo (istniejące tytuły, opisy, nazwy branchy).
- Dokumenty w `docs/work/` — plany, specyfikacje, intencje, manifesty, raporty, przeglądy i briefy dla subagentów — pisz po polsku. Nazwy plików, identyfikatory techniczne, kod, komendy i adresy URL zachowuj bez tłumaczenia. Ta reguła dotyczy także artefaktów tworzonych przez subagentów.
- Zależności tylko przez `uv add` / `uv remove`. Nigdy nie edytuj `pyproject.toml` ręcznie.
- Commity w formacie `typ(scope): opis`: scope OBOWIĄZKOWY, z listy `--scopes=` hooków `commit-message` i `commit-message-push` w `.pre-commit-config.yaml` (hook odrzuca commit bez scope lub ze scope spoza listy; nowy scope dopisz w obu). Treść commita i opisu PR: skill `commit` (sekcja Git niżej). Zero śladów AI (`Co-Authored-By`, stopki generatora) — też w treści PR.
- Issue zakładaj wg szablonów z `.github/ISSUE_TEMPLATE/` (bug / feature / task). Tytuł z prefiksem Conventional Commits, jak w szablonie.
- Rób tylko to, o co user prosi. Zero nieproszonych plików, refaktorów, issue.
- AniShift jest teraz tylko na Windows; wsparcie Linuksa to osobna, przyszła ścieżka — nie rozwijaj go bez wyraźnego polecenia właściciela.
- Błąd, który występuje tylko na Linuksie, zgłaszasz jednym zdaniem i go nie naprawiasz, bo praca nad Linuksem bez polecenia wykoleja bieżący plan.
- Nic nie instalujesz w systemie Windows: narzędzia zostają przenośne w katalogu projektu, a zmienne środowiska ustawiasz dla procesu, nie globalnie, bo właściciel nie chce zaśmiecać systemu.
- Przed większą lub planowaną zmianą potwierdź zakres z userem. Nie ruszaj od razu.
- Nie commituj na `main`. Feature branch → PR → merge.
- KISS/YAGNI — użyj skilla `simple` przy pisaniu i przeglądzie kodu.
- Wycinanie raka (zasada Elona Muska „najpierw usuń”): zmiana jest ostateczna. Nie zostawiaj starego kodu, aliasów, nazw `legacy`/`old`/`deprecated`, podwójnych ścieżek ani zgodności wstecznej w produkcie. Stara nazwa, format czy ścieżka znika w tym samym diffie, a wszystkie wywołania przechodzą na nowe. Istniejące dane użytkownika przenosi jednorazowy skrypt w `scripts/tmp/`, uruchomiony raz i potem usunięty, nie kod produktu.
- Katalogi i ich identyfikatory nazywaj po linuksowemu, krótko i trzyliterowo, gdy istnieje taka konwencja (`tmp`, `bin`, `lib`, `etc`, `src`), nie `temp`/`temporary`.
- Reuse przed nowym kodem. Zanim napiszesz funkcję, komponent, stałą, helper lub widok, sprawdź repo (`anishift/utils/`, istniejące moduły i komponenty UI) oraz używane biblioteki (Rich, Prompt Toolkit, stdlib) i użyj tego, co już jest. Nie twórz drugiej wersji tego samego; duplikat znaleziony przy zmianie zastąp istniejącym źródłem. Obowiązuje każdego wykonawcę i każdy brief.
- Funkcji, o którą prosił właściciel, nie usuwasz jako martwego kodu ani nie pomijasz jako kosmetycznej; gdy nie ma konsumenta, podpinasz ją, bo subagenci kilka razy usunęli zalecony przez właściciela `chunk_text` jako martwy kod i to było źródłem chaosu w module.
- Przy każdej zmianie szukasz miejsca, w którym przetwarzanie może stanąć albo po cichu pominąć materiał: każde pominięcie i odmowa zapisuje log i powiadomienie, a złe wejście (np. wydanie bez napisów) odrzucasz wcześnie, bo awaria na jednej linii napisów i po cichu pominięte pobranie bez napisów zostawiły odcinki zablokowane na kilka dni bez wiedzy właściciela.
- Zmianę serwisu robisz w jego katalogu `anishift/services/<serwis>/`; ustawienia, interfejs i runtime aplikacji zmieniasz przy tym tylko jako jawny, minimalny wyjątek zatwierdzony przez właściciela, bo serwis jest samowystarczalną, przenośną jednostką.
- Listę modeli silnika trzymasz w jego `engines/<silnik>/constants.py`; aplikacja nie czyta w runtime konfiguracji innych narzędzi, a potrzebne dane przepisujesz ręcznie.
- Plików `anishift/utils/` nie usuwasz jako nieużywanych (np. `device.py`), bo to osobny zestaw modułów wspólny z MangaShift (`../MangaShift/mangashift/utils/`).
- Nie dodajesz `anishift/utils` do wykluczeń ruff ani mypy w `pyproject.toml`, bo wykluczenie przepuszczało regresje w `safe_fs`, `secrets` i `device` bez sygnału w CI.
- Orkiestrator (Claude) koordynuje, decyduje, integruje i sprawdza dowody.
  Równorzędni wykonawcy: `astra` (GPT-6 Astra) i `opus55` (Claude Opus 5.5) —
  planują, kodują, testują, badają i przeglądają. `sol6` (GPT-6 Sol) i inne
  modele: dodatkowe przeglądy, research i zadania mniej wymagające, nie
  kodowanie produkcyjne. `sol` (GPT-5.6 Sol)
  tylko do zadań wymagających dużego kontekstu; `opus5` (Claude Opus 5) w
  ostateczności, gdy pozostali zawiodą. Najwyżej 2 równoległe instancje jednego
  modelu. Zasada krzyżowa: pracy nigdy nie ocenia jej autor — jeśli pisze jeden
  model, przegląd robi świeża instancja innego (najlepiej z innej rodziny), potem
  role się zmieniają. Pętla: autor koduje i testuje → inny model sprawdza →
  autor poprawia → recenzent weryfikuje. Obowiązkowe skille: `simple`, `coding`, `subagent`,
  `workflow`; przy każdym commicie i opisie PR `commit`; przy researchu `research`,
  przy przeglądzie `review`. Briefy według
  `.agents/skills/subagent/assets/SUBAGENT-BRIEF.template.md`: samowystarczalny
  kontrakt, zakres zapisu, zakazy, baseline i wymagane dowody. Przy nieudanej
  delegacji sprawdź najpierw brief, kontekst i podział pracy przed ponowieniem.

## Python

Python 3.15+. Standard pracy: `.agents/skills/coding/SKILL.md`; standard Pythona: `.agents/skills/coding/references/python.md`. Przed pisaniem lub przeglądem kodu przeczytaj pasujące referencje tego skilla, w tym `comments-docstrings.md` i `testing.md` dla zmienianych komentarzy i testów. Poniżej tylko rzeczy, których lint NIE wymusza (resztę łapie ruff/mypy — patrz Twarde strażniki).

Reguły bez lintera (agent je łamie, nic ich nie łapie):

- Typuj też zmienne lokalne i atrybuty, nie tylko parametry/zwroty (te wymusza mypy). Puste kolekcje z jawnym typem (`items: list[str] = []`).
- Docstring stałej `Final` pod nią, nie nad (hook sprawdza że JEST, nie czy pod). Zachowuj dekoracyjne nagłówki sekcji; stałe grupuj pod `# ── Constants ─────────────────────────────────────────────────────────────────`.
- Nie dodawaj zwykłych komentarzy opisowych w kodzie. Wyjątki: dekoracyjne nagłówki sekcji oraz wymagane dyrektywy narzędzi (`# noqa`, `# type:`, `# pragma`).
- Docstringi pisz w jednej linii; dłuższe tylko dla istotnego kontraktu, którego nie da się jasno opisać jednym zdaniem. Prywatne funkcje i metody nie potrzebują docstringów, jeśli ich cel wynika z nazwy i kodu. Opisuj kontrakt, nigdy historię zmian ani plan pracy. W testach obowiązuje całkowity zakaz opisowej prozy wskazany niżej.
- Guard clauses, early return, max 2 poziomy zagnieżdżeń.

Specyfika AniShift:

- Hierarchia błędów: `AniShiftError` → `{Domain}Error`, plus `TransientError` / `FatalError`; definicje w `anishift/errors.py`. Łap precyzyjnie (`except Exception` blokuje ruff `BLE001`).
- Rejestr silników tylko w domenach z wyborem: `translation`, `tts` i `llm`.
  Reszta to zwykłe moduły.

## Rezydent

- Rezydent AniShift działa z głównego folderu i zawsze jest uruchomiony i aktualny.
- Przed zmianą plików, które rezydent czyta w głównym folderze (kod, `config/`, zależności), sam go zamykasz (`uv run anishift watch status`, `uv run anishift watch stop`), a gdy przerabia odcinek, czekasz, aż skończy, bo agenci zmienili pliki działającego rezydenta i zepsuli przekład 5 odcinków, a działający rezydent blokuje `.venv/Scripts/anishift.exe` i psuje `uv sync` oraz `uv remove`.
- Po każdej zmianie, którą właściciel ma zobaczyć, przełączasz główny folder na jej kod, zamykasz rezydenta razem z otwartym panelem, uruchamiasz nowego i otwierasz właścicielowi okno panelu w terminalu, bez pytania i bez polecenia, żeby sam wpisał komendę, bo właściciel chce od razu widzieć działający wynik; z zamknięciem czekasz tylko wtedy, gdy rezydent właśnie przerabia odcinek. W głównym folderze: `uv run anishift watch stop`, potem `.venv/Scripts/python.exe -c "from anishift.cli.watch import _spawn_panel, spawn_resident; spawn_resident(); _spawn_panel()"`.
- Zamkniętego rezydenta zawsze uruchamiasz z powrotem.
- W kopii roboczej nie uruchamiasz `uv run --active`, bo powłoka ma `VIRTUAL_ENV` ustawione na `.venv` głównego folderu, a `--active` przestawia ten venv na kod kopii i nowy start rezydenta załadowałby nieprzejrzany kod; zamiast tego `uv run` bez `--active`.
- Po pracy agenta, która uruchamiała `uv`, sprawdzasz, czy `.venv/Lib/site-packages/anishift.pth` głównego folderu nadal wskazuje główny folder.

## Interfejs terminala

- Wygląd panelu zostaje: paleta i akcenty (`anishift/cli/interactive/palette.py`), nagłówek u góry i podpowiedzi u dołu; refaktor interfejsu zmienia zachowanie, nawigację, liczbę opcji i słowa, bo właściciel przyjął obecny wygląd jako docelowy.
- Interfejs zostaje terminalowy, w stylu Claude Code; GUI nie budujesz.
- Nie dodajesz komend ani przełączników ustawień dla funkcji, której sposób wyboru w interfejsie nie jest ustalony, bo interfejs może się jeszcze zmienić; zdolność zostaje w domenie i podpinasz ją, gdy ten sposób powstanie.
- Nie zmieniasz ikon statusu w `anishift/utils/logger/handlers/console.py` i `anishift/utils/rich_console/utilities.py`, także `ℹ️` i `⚠️`, które ruff zgłasza jako niejednoznaczny Unicode, bo to działający interfejs biblioteki logów; ostrzeżenie wyciszasz w `allowed-confusables` w `pyproject.toml`.
- Tekst użytkownika (nazwy plików, ścieżki, opisy) pokazujesz w Rich jako `Text` ze stylem nałożonym spanami (`stylize`, jak `auto_highlight_text` w `anishift/utils/rich_console/console.py`), nie przez escapowanie do markupu i ponowne parsowanie, bo to gubi znaki w ścieżkach z nawiasami (`C:\ws\[SubsPlease]`), a nazwy typu `[shisha]` znikają; gdy API przyjmuje tylko markup (opis paska postępu), escapujesz sam tekst użytkownika, a tag stylu zostaje na zewnątrz (`_style_description` w `anishift/utils/rich_console/progress/manager.py`).

## Napisy i lektor

- Produkt `.pl.ass` i `.pl.srt` (`FULL_PL`) zawiera wszystkie zdarzenia źródła, także przetłumaczony dialog czytany przez lektora; linii lektora z niego nie usuwasz, bo tylko w pełnym pliku właściciel sprawdza okiem, że przekład zapisano poprawnie.
- Licznik odcinków w liście MyAnimeList właściciela mówi, ile odcinków obejrzał: subskrypcję i nadrabianie zaczynasz od licznika + 1, bo właściciel przeszedł na znaczenie MyAnimeList, a stare liczniki są poprawione od 2026-12-23.
- Normy napisów (42 znaki w wierszu, 2 wiersze, 17 znaków na sekundę, kształt piramidy) traktujesz jako wskazówki: przy konflikcie wybierasz najmniejsze zło, nie poświęcasz sensu dla kształtu ani limitu, a metryki raportujesz jako trend, nie jako błędy do wyzerowania, bo profesjonalna polska grupa Shisha ma od 45 do 60% piramid i wiele wierszy po 50 do 68 znaków.
- Jedyną regułą typograficzną końca wiersza jest jednoliterowe słowo (a, i, o, u, w, z), które nie kończy wiersza; „to”, „że” i „się” na końcu wiersza są dopuszczalne.
- Preferencji czytelności (wiązanie fraz, pasmo kształtu) nie zamieniasz w twarde zakazy, bo takie zakazy w podziale wierszy psuły kształt wierszy i szyldy.
- Zmiana podziału wierszy zmienia jedną małą rzecz i trafia do właściciela na obrazach całego korpusu, także szyldów, zanim dodasz kolejną regułę; galeria porównuje stan wejściowy z nowym, w czcionce dialogu właściciela po obu stronach.
- Heurystyki napisów projektujesz jak logikę rozmytą: kryteria jako wartości językowe (mało, średnio, dużo) i wybór najmniejszego zła, bez ostrych progów liczbowych; liczby stoją tylko w definicjach przynależności.
- Przed kodem nowej heurystyki napisów powstaje specyfikacja ze wszystkimi przypadkami brzegowymi i oczekiwanym wynikiem, przyjęta przez właściciela, bo cztery rundy strojenia podziału wierszy bez niej dawały naprzemienne skrajności.
- Lektor czyta napis na ekranie (ustawienie `sign_narration`, domyślnie `smart`) tylko wtedy, gdy w jego oknie nikt nie mówi, odczyt mieści się w wolnym czasie i nie jest powtórką, piosenką (także śpiewaną przez postać), karaoke, `*SFX*`, stopką autorów napisów ani drobnym tekstem w tle; każdy napis poboczny zostaje wyświetlony, bo właściciel chce słyszeć ważne napisy, ale nie znosi przerywania i za długich odczytów.
- Napis, któremu do pauzy brakuje niewiele, lektor czyta szybciej, najwyżej o `sign_speed_up_percent` (sufit 20%), w jednym tempie dla całej serii; tempa dialogu nie zmieniasz nigdy, bo większe przyspieszenie i skoki tempa słychać.
- Animowany tekst efektów typesettera (karaoke, tekst OP i ED pocięty na fragmenty po 2 do 3 liter) jest tylko wyświetlany, nigdy czytany; tę regułę zmieniasz zachowawczo i sprawdzasz na korpusie jakości napisów, bo wyprowadzono ją z jednego odcinka, którego fragmenty zepsuły nagranie ElevenReadera.
- Czcionkę Officina bierzesz z prywatnego repozytorium fontów, które `uv run anishift setup` klonuje do ignorowanego `external/fonts/`; nie kopiujesz jej do śledzonych plików repozytorium.

## Mapa katalogów

Każdy obszar poniżej ma własny AGENTS.md z pułapkami i konwencjami — wczytaj go, gdy tam wejdziesz.

- `anishift/` — pakiet aplikacji (composition root, hierarchia błędów); ma własny AGENTS.md
- `tests/` — testy pytest; konwencje i markery w jego AGENTS.md
- `docs/` — mapa i statusy workstreamów w `README.md`, pomysły w `ideas.md`, niezależne materiały w `reference/`, punkty wznowienia w `session-logs/`. Każdy workstream, również zakończony, pozostaje w `docs/work/<nn>-<nazwa>/` (numer = kolejność powstania; nowy workstream bierze kolejny numer) z artefaktami według skilla `workflow` (§11).
- `external/` — pobrane binarki (gitignored) + docs HTML narzędzi; szczegóły w `external/README.md`
- `config/` — runtime katalog konfiguracji i stanu rezydenta (gitignored); opis w `config/README.md`
- `scripts/` — `subtitle_quality/` narzędzie jakości napisów, `smoke/` ręczny smoke e2e; `scripts/tmp/` — jednorazowe, powstaje na żądanie
- `workspace/` — user wrzuca MKV do roota; gotowe odcinki zbiera `ready/`, staging leży w `tmp/`, są też foldery zadaniowe `subs/`, `translate/`, `audiobook/`, `cover/` (patrz Dane runtime)

## Twarde strażniki

Filozofia: regułę egzekwuje maszyna (hook / ruff / test), nie pamięć agenta. Gdy user ustala nową regułę, albo ten sam błąd wraca dwa razy — ZAPROPONUJ userowi zamianę na strażnika (hook w `.pre-commit-config.yaml`, reguła ruff, test) i zapytaj, czy zrobić. Nie dodawaj strażnika bez zgody usera.

Instalacja: `prek install`. Hooki instaluje prek, wszystkie trzy etapy z `default_install_hook_types` w `.pre-commit-config.yaml`.

- **pre-commit:** `ruff-fix` i `ruff-format` same dodają poprawki do commita, a `ruff-check` sprawdza resztę; ruff w `uv.lock` ma tę samą wersję co te hooki, bo inna wersja zgłasza inne reguły i zbędne `noqa`. `typos` odrzuca literówki w kodzie, a polskie słowo, które uzna za błąd, dopisujesz do `_typos.toml`; `no-test-prose` obejmuje każdy plik w katalogu testów i każdy `conftest.py`: zero opisowych komentarzy i samodzielnych stringów, również docstringów stałych; dyrektywy `# noqa`/`# type:`/`# pragma` są dozwolone. `const-docstrings` wymaga `Final` i opisu pod stałą albo aliasem poza testami; `no-mutating-assign` odrzuca przypisanie, którego wartość mutuje kontener indeksowany przez cel (wszystkie `.py`); `no-secret-tokens` odrzuca tokeny API w śledzonych plikach.
- **commit-msg:** `commit-message`: `typ(scope): opis`, scope obowiązkowy z listy `--scopes=`, zero atrybucji AI.
- **pre-push:** `ship-push` (tylko gałąź `<type>/<slug>`, bez pushu na `main` i tagów), `commit-message-push` i `no-secret-tokens-push`.
- **manual** (CI i lokalnie `prek run --hook-stage manual --all-files`): mypy dla bieżącej platformy, mypy `--platform linux`, `anishift setup` (binarki do `external/bin`), pytest z `-n 6` i `test-weakening`.
- **ruff select** wymusza m.in.: typy param/zwrot (`ANN`), `from __future__` (`FA`), `X | None` zamiast `Optional` (`UP`), docstringi modułów/klas/funkcji (`D`), zakaz `except Exception` (`BLE`).
- **CI:** `.github/workflows/ci.yml` (kopia szablonu z `agents`): job `hooks` na Ubuntu: tytuł i opis PR, na push każdy commit, oraz hooki pre-commit; job `check` tylko na Windowsie, równolegle: etap pre-push, etap manual (oba mypy, `anishift setup`, pytest) i pip-audit eksportowanego locka. Oba na każdy push do `main` i PR.
- `testpaths` obejmuje też `anishift/utils/{logger,rich_console,timer}/tests` — samo `pytest tests/` je pomija.

## Dane runtime

- `workspace/` — wejście w root i podfolderach serii, skanowane rekurencyjnie z pominięciem `tmp/` i katalogów od kropki. Po sukcesie źródło i produkty trafiają do płaskiego `ready/`; regeneracja działa tam na miejscu. `tmp/` trzyma staging. Zero wymaganego `input/`, `output/`, `cache/`, `logs/`, `settings.json`. Override przez `ANISHIFT_WORKSPACE_ROOT`; wspólny układ katalogów wylicza `anishift/paths.py`.
- Preferencje panelu: `config/settings.json` i `config/presets.json` (gitignored, poza workspace); układ całego `config/` w `config/README.md`. Stan rezydenta: `config/watch/` (`state.json` z subskrypcjami ownera, blokady, `instance.json`, chroniony klucz IPC, `runs/` i `relocations/`). `config/watch/catalog/` to kopia odpowiedzi AniList na czas awarii; można ją usunąć bez utraty stanu. `config/watch/decisions.jsonl` to rejestr decyzji automatu (tylko dopisywanie), bez sekretów, mediów i ścieżek absolutnych. Prywatny profil klienta: `config/qbittorrent/` (gitignored, chronione dane uwierzytelnienia). Stan rezydenta nie zawiera kluczy usług ani mediów.
- Settings API/env: pydantic-settings, prefix `ANISHIFT_`, z `.env`, wszystkie opcjonalne. Klient torrent: `ANISHIFT_QBITTORRENT_URL` (domyślnie `http://127.0.0.1:8080`), `ANISHIFT_QBITTORRENT_USERNAME`, `ANISHIFT_QBITTORRENT_PASSWORD`.
- Diagnostyka runtime używa wyłącznie `from anishift.utils.logger import get_logger`
  oraz modułowego `logger = get_logger(__name__)`. Sinki konfiguruje tylko granica
  procesu w `cli/main.py`; kod domenowy nie importuje bezpośrednio Loguru.
- Loguj strukturalnie granice operacji, retry, fallbacki, recovery i błędy terminalne.
  Nie loguj sekretów, pełnych `Settings`, payloadów, promptów/napisów/TTS text,
  nagłówków, podpisanych URL-i, pełnych komend/stderr, absolutnych ścieżek ani
  `ErrorContext.details`. Czyste helpery bez istotnych przejść stanu nie potrzebują
  loggera.

## Git

- Commit: wiadomość po angielsku według standardu commita, `type(scope): summary` ze scope'em z `--scopes=` w `.pre-commit-config.yaml` albo `repo`, potem sekcje `Problem:`, `Change:` i `Verification:`; sprawdza ją hook `commit-message`.
- Zero atrybucji AI w commitach i PR (trailery, stopki, emoji), także gdy host o nią prosi.
- Pliki dodawaj po nazwie, nigdy `git add .`; bez `--no-verify`. Worktree'y tylko w `.worktrees/<nazwa>`.
- Commit sprawdza pliki i nagłówek, push sprawdza gałąź, wiadomości i sekrety, a bramki projektu (typy, testy, build) biegną w CI i lokalnie przez `prek run --hook-stage manual --all-files`. Strażnicy w `.hooks/` to kopie z `agents`; nie edytuj ich w repo.
