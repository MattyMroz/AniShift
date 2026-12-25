# AniShift

[English](README.md)

Terminalowy lektor anime po polsku.

AniShift wyszukuje i pobiera odcinki anime, a potem robi z plików MKV polskie napisy albo
ścieżkę lektora: wyciąga napisy, tłumaczy je, czyta syntezatorem mowy, obrabia dźwięk
i składa gotowy plik. Źródła i gotowe produkty trafiają do płaskiego katalogu
`workspace/ready/`. Regeneracja działa tam na miejscu, bez przenoszenia plików z powrotem.
Dane robocze leżą w `workspace/tmp/`.

AniShift działa obecnie tylko na Windowsie.

## Szybki start

```bash
uv sync                                   # zależności Pythona
uv run anishift setup                     # MKVToolNix i FFmpeg do external/bin/
uv run anishift doctor                    # wszystko na zielono? wtedy:
uv run anishift                           # interfejs interaktywny
```

Klucze API wpisz do `.env` (patrz „Konfiguracja”); `doctor` pokaże, które silniki je mają.
Otwarcie interfejsu uruchamia rezydenta w tle albo łączy się z już działającym. Jeśli
rezydent ma startować po każdym zalogowaniu, uruchom `uv run anishift autostart enable`.

Jeśli w powłoce nadal jest aktywne środowisko wirtualne innego projektu, uruchamiaj
`uv run --no-active anishift`. Wtedy uv wybierze `.venv` AniShift i nie pokaże ostrzeżenia
o niezgodności. Szczegóły:
[dokumentacja środowiska projektu w uv](https://docs.astral.sh/uv/concepts/projects/config/#project-environment-path).

## Interfejs

`anishift` bez podkomendy otwiera ekran startowy z czterema pozycjami:

- **Panel** — główne okno z pięcioma zakładkami: Anime, Lista, Subskrypcje, Przetwarzanie i Biblioteka. Lista
  pokazuje twoje listy anime i mang z MyAnimeList (logowanie w Ustawieniach, w Połączeniach), a `anishift list` czyta je
  i zmienia z wiersza poleceń.
- **Ręczny** — wybór źródeł, wyniku i ustawień jednorazowego przebiegu.
- **Ustawienia** — preferencje, silniki, modele, źródła pobierania i połączenia.
- **Wyjście** — zamyka interfejs; przyjęta praca trwa dalej w rezydencie.

Na terminalach z obsługą SIXEL ekran startowy pokazuje animowanego glutka w pixel arcie;
pozostałe terminale dostają wersję tekstową. Cały interfejs rysuje jeden renderer
Prompt Toolkit.

W Panelu zakładki przełączasz strzałkami w lewo i w prawo, Tab/Shift+Tab albo kliknięciem.
**O** włącza i wyłącza automat z każdej zakładki, **L** pokazuje na żywo ostatnie wpisy logu,
**?** pokazuje klawisze bieżącego ekranu, a **Esc** cofa. Panel otwiera się na Subskrypcjach.

### Anime: wyszukiwanie i pobieranie

Wpisz tytuł tak, jak go wymawiasz, na przykład `frieren` albo `solo leveling`. AniList
zamienia go na serię, wybierasz wpis (sezon, film, odcinek specjalny) i dostajesz listę
odcinków z tytułami i datami emisji. Dla każdego odcinka AniShift przeszukuje Torrentio,
Nyaa, Knaben, nekoBT i TsukiHime, scala wyniki i układa wydania według kolumn **Jakość**
i **Pewność** (czy wydanie to na pewno ten odcinek).

Na liście odcinków:

- **Spacja** zaznacza odcinek, **A** zaznacza wszystkie, **Z** pyta o zakres;
- **D** pobiera zaznaczone odcinki albo podświetlony;
- **I** (lub Enter) otwiera listę wydań odcinka, gdzie **D** pobiera wybrane wydanie;
- **P** pobiera odcinek ponownie;
- **S** subskrybuje serię;
- **B** włącza i wyłącza pierwszeństwo Blu-ray, na liście odcinków i na liście wydań: dopóki
  jego podpowiedź w stopce jest podświetlona, wydania Blu-ray i remux stoją na liście wydań
  pierwsze i to je pobiera **D**; subskrypcji to nie zmienia;
- Enter na gotowym odcinku go odtwarza.

Wydania z polskimi napisami są na liście wyżej. Wydania Blu-ray mają w kolumnie **Obraz**
dopisek `BD` obok rozdzielczości. Subskrypcje czekają na polskie napisy
(domyślnie 2 godziny, do zmiany w Ustawienia › Pobieranie), a potem biorą najlepsze inne
wydanie; ręczne **D** pobiera od razu. W tym samym miejscu wyłączysz każde źródło osobno.

**↓** w pustym polu szukania otwiera widok sezonu: wszystkie anime jednego sezonu z AniList, z okładką. Na początku
jest to sezon trwający, a w ostatnich trzech tygodniach przed następnym ten następny. W tym widoku:

- **←→** albo kliknięcie nazwy sezonu pokazuje poprzedni lub następny sezon;
- **T** otwiera w przeglądarce zwiastun z YouTube;
- **S** subskrybuje tytuł, **N** otwiera jego formularz MyAnimeList, a **Enter** jego odcinki; **Esc** wraca do tego
  samego tytułu;
- **F** przełącza TV, wszystkie formaty i filmy, a **G** kolejność: popularność, data startu, tytuł;
- **R** pyta AniList od nowa; bez niego panel pyta o jeden sezon najwyżej raz na godzinę;
- **W** wybiera kolumny sezonu, tak jak na Liście;
- **Esc** wraca do pola szukania, a **/** pozwala od razu w nim pisać.

Pobieraniem zajmuje się własny, zweryfikowany qBittorrent AniShift w `external/bin/qbittorrent/`.
Jego profil, dane logowania i historia leżą w `config/qbittorrent/`, osobno od twojej
instalacji, a port Web UI wybiera sam. Pobrania idą równolegle; zakończone przestają
seedować i zwalniają pliki przed przetwarzaniem.

```bash
uv run anishift qbit setup    # opcjonalnie: przygotuj prywatnego klienta przed pierwszym pobraniem
uv run anishift qbit status   # sprawdź gotowość bez uruchamiania klienta
```

### Subskrypcje

**S** na liście odcinków otwiera szkic subskrypcji: wyemitowane odcinki są zaznaczone
i pobierają się od razu, kolejne po emisji. Zakładka **Subskrypcje** pokazuje listę:

- **Enter** otwiera odcinki sezonu, gdzie **T** od razu pobiera czekający odcinek;
- **D** dodaje nową subskrypcję przez wyszukiwarkę Anime;
- **W** wstrzymuje lub wznawia, **R** sprawdza teraz;
- **Del** usuwa, **Ctrl+Z** przywraca ostatnio usuniętą.

Subskrypcja zamyka się sama, gdy sezon się skończył, a wszystkie odcinki są na miejscu.
Subskrypcje są zapisane w stanie rezydenta, `config/watch/state.json`.

```bash
uv run anishift subs list        # subskrypcje, następny odcinek, ostatnie sprawdzenie
uv run anishift subs check ID    # sprawdź teraz jedną subskrypcję
uv run anishift subs remove ID   # usuń jedną subskrypcję
```

### Lista: twoja lista MyAnimeList

Zakładka pokazuje twoje anime ze średnią MyAnimeList, twoją oceną, odcinkami, sezonem i typem. Każdą zmianę widać od
razu, a na MyAnimeList trafia sama, także po przerwie bez sieci. **G** przełącza na mangi, manhwy i nowelki, gdzie te same
klawisze liczą rozdziały, a formularz ma też tomy; następny panel znów otwiera się na anime.

- **+** i **−** zmieniają liczbę obejrzanych odcinków o jeden. Ostatni odcinek ustawia Obejrzane, a **+** na tytule
  planowanym, odłożonym albo porzuconym ustawia Oglądam.
- **1**–**9** ustawiają ocenę, a **0** ustawia 10. **C** ustawia Obejrzane z pełną liczbą odcinków.
- **Enter** otwiera formularz ze statusem, oceną i odcinkami, w którym widać wszystkie możliwości; zmieniają je strzałki,
  cyfry i mysz. Wyjście z formularza zapisuje to, co widać, klawiszem **Esc** tak samo jak **Enter**, jako jedną zmianę,
  którą cofa **Ctrl+Z**. Gdy tytuł zmieniono w międzyczasie na MyAnimeList, formularz pokazuje nowe wartości i najpierw
  pyta. **Backspace** kasuje ocenę.
- **Spacja** zaznacza tytuł, a **A** wszystkie pokazane, więc jeden klawisz zmienia je razem. Zmiana więcej niż
  20 tytułów, także jej cofnięcie, pyta o drugie naciśnięcie. Przytrzymany klawisz sam nie odpowiada na takie pytanie.
- **N** szuka w MyAnimeList; **Enter** na znalezionym tytule otwiera formularz, który go dodaje. **Esc** w formularzu bez
  zmian niczego nie dodaje.
- **Del** naciśnięte dwa razy usuwa tytuł z listy razem z jego datami i notatkami na MyAnimeList.
- **Ctrl+Z** cofa ostatnią zmianę zrobioną tutaj, a potem wcześniejsze, do zamknięcia panelu. Przytrzymane cofa tylko
  jedną. Tytuł zmieniony od tego czasu gdzie indziej zostaje, a tytuł z Obejrzane wraca zawsze z pełną liczbą, bo
  innej MyAnimeList tam nie zapisuje.
- Tytuł zmieniony w międzyczasie na telefonie zachowuje stan z telefonu: **+** nigdy nie obniża liczby, a **−**,
  **Ctrl+Z** i dodanie nowego tytułu ustępują. Panel o tym mówi. Ocena, **C** i liczby z formularza zastępują starszą
  zmianę.
- **D** otwiera odcinki tytułu w zakładce Anime z zaznaczonymi trzema następnymi, których jeszcze nie masz; tam **D** je
  pobiera.
  **S** otwiera wybór, który dodaje subskrypcję. **Esc** wraca do tego samego tytułu.
- **F** przełącza status, **T** kolejność, **/** szuka na twojej liście, a **R** czyta ją z MyAnimeList od nowa.
- **W** wybiera kolumny: **Spacja** albo kliknięcie pokazuje i ukrywa kolumnę, **←→** ją przesuwa, **R** przywraca układ
  początkowy, a **Esc** zapisuje. Anime, mangi i widok sezonu mają osobny wybór. Studio, gatunki, daty emisji i dzień
  ostatniej zmiany czekają tam wyłączone. W wąskim oknie kolumny znikają od końca, a ich wartości stoją pod tabelą.

Tytuły, w których pobrano dalszy odcinek, niż obejrzano, stoją na górze, także po usunięciu pliku. Nad nimi stoi z
kreskami pobrany tytuł, którego nie ma na liście: **+** albo **Enter** go dodaje, a **Del** ukrywa. **E** na odcinku w
Bibliotece i w odcinkach subskrypcji zaznacza go na MyAnimeList jako obejrzany. Nigdy nie obniża liczby, tytuł spoza
listy dodaje, a cofa go **Ctrl+Z** na Liście. Samo pobranie ani usunięcie pliku nie zmienia listy.

Zmieniony tytuł zostaje na swoim miejscu, dopóki nie zmienisz filtra albo kolejności, nie zaczniesz szukać albo nie
wejdziesz na zakładkę ponownie.

Wyniki wyszukiwania w zakładce Anime pokazują twoją ocenę i obejrzane odcinki przy każdym sezonie, który jest na twojej
liście. **N** otwiera tam ten sam formularz dla tytułu pod kursorem, także spoza listy, a wyjście z niego wraca do tych
samych wyników. Działa też na liście odcinków, dla ich tytułu. **Ctrl+Z** cofa tam to, co zmieniono klawiszem **N**.

### Przetwarzanie i Biblioteka

**Przetwarzanie** pokazuje odcinki zlecone, pobierane, czekające, nieudane i obrabiane: **W**
wstrzymuje lub wznawia transfer, a **H** otwiera historię. **Del** działa na każdym wierszu, od
razu i bez pytania: anuluje pobieranie albo przetwarzanie, a pliki, które są już na dysku,
przenosi do Kosza. Odcinek, który był gotowy przed anulowaniem, zostaje, a panel o tym mówi.
**P** ponawia nieudane pobieranie albo obróbkę. **Spacja** zaznacza wiersz, a **A** wszystkie, do
jednego **Del** albo **P**. **Ctrl+Z** cofa ostatnie Del z tej zakładki: przywraca pliki i zamawia
ponownie anulowane odcinki albo mówi, dlaczego się nie da. Subskrypcja nie pobiera anulowanego
odcinka ponownie, dopóki sam go nie zamówisz.

W `workspace/` może być osobny podfolder na każdą serię. Wyszukiwanie plików czyta katalog
główny i wszystkie podfoldery poza zarządzanym `tmp/` i katalogami ukrytymi. Przy włączonym
automacie stabilne pliki trafiają do tego samego harmonogramu co w trybie Ręcznym, a gotowe,
potwierdzone produkty są używane ponownie. Po udanej obróbce źródła i produkty przechodzą
do `ready/`, a na tym samym dysku ich zawartość nie jest przepisywana. Przy kolizji nazw
zostają oba odcinki. Odcinek pobrany z zakładki Anime albo z subskrypcji dostaje nazwę
`<seria> - SxxEyy - <tytuł odcinka>` (na przykład
`Blue Box - S02E07 - I Need to Tell You Something.mkv`) z angielskim tytułem serii z AniList,
a wszystkie produkty odcinka mają tę samą nazwę; film ma sam tytuł serii. Pliki wrzucone do
`workspace/` ręcznie zachowują swoje nazwy.

W **Bibliotece** Enter otwiera wynik, **F** pokazuje go w Eksploratorze, a **Del** przenosi
do Kosza bez pytania cały zestaw, cały tytuł albo zaznaczone odcinki. Gdy coś zostanie, panel mówi
ile i dlaczego, do pierwszego klawisza innego niż Del, a bez otwartego panelu przychodzi
powiadomienie z liczbą. **Ctrl+Z** przywraca wszystko, co usunęło ostatnie Del z tej zakładki,
także po restarcie rezydenta; każde kolejne Ctrl+Z przywraca wcześniejsze Del z czasu działania
rezydenta. Usunięcie, którego plików nie ma już w Koszu, jest pomijane. Nigdy nie nadpisuje
zajętego miejsca.

Stan rezydenta w `config/watch/state.json` ma wersję (schemat 5). Nowsza wersja AniShift
czyta i migruje starsze schematy, ale starsza odrzuci stan zapisany przez nowszą, więc nie
uruchamiaj starszego AniShift na stanie zapisanym przez nowszy.

Po przerwie rezydent sprawdza zapisaną pracę i wznawia bezpieczne, niedokończone operacje.
Niepotwierdzona operacja zdalna albo wyczerpany limit ponowień zostaje widoczny do ręcznego
rozwiązania. Istniejące produkty są dostępne, dopóki trwa przygotowanie zamiennika.

## Rezydent i autostart

```bash
uv run anishift autostart enable    # zarejestruj zadanie przy logowaniu i uruchom rezydenta
uv run anishift autostart disable   # usuń zadanie i zatrzymaj rezydenta
uv run anishift autostart status    # enabled | disabled | missing
uv run anishift watch               # uruchom rezydenta w tym terminalu
uv run anishift watch status        # running (pid N) | stopped
uv run anishift watch stop          # zatrzymaj rezydenta
```

Rezydent działa bez okien konsoli i ma ikonę w zasobniku, która otwiera AniShift.

## Komendy techniczne

```bash
uv run anishift run --preset ID   # uruchom zapisany preset bez interakcji
uv run anishift doctor            # sprawdź narzędzia, klucze, workspace, kodowanie, rezydenta i autostart
uv run anishift setup [--force]   # pobierz i zweryfikuj narzędzia w external/bin/
```

Przed odczytem mediów AniShift dociąga brakujące MKVToolNix i FFmpeg ze zweryfikowanego
manifestu (SHA256). Workspace z samymi plikami TXT ich nie pobiera.

Przebiegi bez interakcji idą przez rezydenta i kończą się kodem `0` przy pełnym sukcesie,
`1` przy odmowie przed startem, `3` przy błędzie lub częściowym wyniku i `4` po anulowaniu.
Komunikaty dla użytkownika są krótkie; diagnostyka trafia do logu strukturalnego.

## Konfiguracja

Ustawienia zapisują każdą obsługiwaną wartość od razu. Pliki konfiguracji przydają się
przy pierwszej konfiguracji i zaawansowanych zmianach:

| Plik | Zawartość |
|---|---|
| `config/presets.json` | Presety dla `run --preset` i preset domyślny |
| `config/settings.json` | Preferencje przepływu, silników i pobierania |
| `.env` | Klucze API i tokeny |

Domyślnie tłumaczy Google; tłumaczenie przez LLM wybierasz w Ustawieniach, razem z dostawcą
i modelem (domyślnie Gemini). Każdy dostawca czyta własny klucz z `.env`. Palantir Foundry
jest jednym z dostawców: jego lista modeli jest wbudowana w
`anishift/services/llm/engines/palantir/constants.py`, a token pochodzi z
`ANISHIFT_PALANTIR_TOKEN`, a gdy go brak, z `FOUNDRY_API_TOKEN`. Sekrety nigdy nie są
wyświetlane; diagnostyka mówi tylko, czy są ustawione.

Ustawienia › Napisy › Plik czcionki dialogów wybiera czcionkę kwestii czytanych przez lektora.
AniShift rysuje nimi te kwestie, dołącza ten plik i jego warianty z tego samego katalogu do MKV
i wypala nimi napisy w MP4. Szyld zachowuje czcionkę wydania, gdy MKV ma ją z kompletem polskich
liter i jest ona innego rodzaju: szeryfowa albo odręczna; pozostałe szyldy i piosenki dostają
czcionkę dialogów.

## Wymagania

- Windows i Python 3.15+
- MKVToolNix i FFmpeg w `external/bin/`, pobierane na żądanie albo przez `anishift setup`
- qBittorrent przygotowywany prywatnie na żądanie; własna instalacja nie jest potrzebna
- Klucze API dla wybranych silników tłumaczenia i TTS
- Google Chrome dla lektora ElevenReader i konto ElevenReader zalogowane raz przez
  Ustawienia › Lektor › Zaloguj (otwórz okno Chrome)
- Opcjonalne głosy Windows SAPI trzeba zainstalować osobno, z ważną licencją i w architekturze
  zgodnej z procesem Pythona. AniShift nie instaluje ani nie aktywuje głosów komercyjnych;
  wygasły głos może pokazać własne okno producenta.

## Źródła danych

Tytuły odcinków pochodzą też z [TVmaze](https://www.tvmaze.com) (CC BY-SA).

## Dokumentacja

[Mapa dokumentów](docs/README.md) prowadzi do bieżącej pracy, pliku pomysłów
i historii wdrożenia.
