# Pomysły AniShift

Jedyne miejsce na pomysły, które nie są bieżącym zleceniem. Nowy pomysł dopisz tutaj, zamiast zakładać osobny plik. Szczegóły dłuższe niż ekran zostają w dokumencie źródłowym, a tu trafia wpis z odnośnikiem.

Status wpisu: `teraz` (najbliższa praca), `potem` (po bieżącym etapie), `kiedyś` (bez terminu), `do zbadania` (najpierw sprawdzić wykonalność), `odrzucone` (z powodem), `zrobione`.

Bieżący stan prac: [docs/README.md](README.md).

## 1. Teraz: jakość wyniku

Najbliższy priorytet właściciela to jakość tego, co program generuje. Bieżąca kolejność (2026-10-17) i dowody: [masterplan 10-quality](work/10-quality/masterplan.md) — baza testowa, szyldy, podział dialog / szyld, granice stylów, polski podział wierszy, czasy wyświetlania, głośność lektora.

Odłożone 2026-10-17: glosariusz postaci (wymaga nowej struktury; jeśli wróci, to jeden na całą serię, powiązany z subskrypcją), przyspieszanie lektora (testowane, wybijało z narracji), ściszanie oryginału pod lektorem (drażni właściciela).

### 1.1 Tłumaczenie

- **Nazwy własne i prompty** — `teraz`. Poprawne tłumaczenie nazw własnych, dopracowane prompty. Dziś najlepiej wypada Gemini 3.8 Flash: oddaje żarty i nie jest sztywny; do porównania warto wziąć Groka. Glosariusz z AniList to krok 1 tabeli wyżej.
- **Kontekst z kilku języków napisów** — `do zbadania`. Ścieżki w innych językach jako kontekst dla płci mówiącego i niejednoznacznych sformułowań, nie jako głosowanie nad tłumaczeniami. Mała próbka (20 plików ASS, Frieren i Shoushimin, Erai-raws i SubsPlease) pokazała, że inne języki niosą wskazówki płci nieobecne w angielskim, ale ścieżki różnią się czasem i podziałem, więc dopasowanie po numerze linii jest błędne. Zysku jakości nie zmierzono.
- **Gemini przy przeciążeniu serwerów** — `potem`. Darmowy Gemini 3.8 Flash odrzuca czasem zapytanie błędem 503 „model is currently experiencing high demand”, choć dzienny limit jest wolny (2026-11-08: 2 z 20 zapytań, Tensei Kizoku S3 07 padło dwa razy). Zrobione: dowolnie wiele kluczy na dostawcę LLM (tryb „Pierwszy, następny po błędzie” albo „Na zmianę”) i cierpliwsze ponawianie — każdy błąd od razu przenosi zapytanie na następny klucz, a po rundzie wszystkich kluczy AniShift czeka 10, 30, 60 i 60 s (najwyżej 5 rund). Zostaje przełączenie na zapasowego dostawcę, np. OpenRouter, przez istniejący `TranslationService.fallback_chain`; wiąże usługę i fallbacki, więc wymaga osobnego planu.
- **Styl tłumaczenia „mroczny”** — `potem`. Pomysł właściciela z 2026-12-24: gdy akcja jest mroczna, przekład ma być dosadny i wulgarny, jak u polskich fansuberów. Dziś są style `neutral`, `funny`, `shadow-slave` i `adult-extreme`; ten ostatni przerabia każdą kwestię na żart erotyczny, więc nie pasuje. Nowy styl wzmacnia słownictwo tylko tam, gdzie scena jest brutalna, wściekła albo rozpaczliwa, i niczego nie dopisuje. Wzorce: polskie napisy grup fansubowych do mrocznych serii; przegląd ich plików pokazał, że mocne przekleństwo ma tylko 2–4 wierszy na sto, klną konkretne postacie, a w smutnych scenach nikt. Do ustalenia: czy styl wybiera się dla serii, czy program sam poznaje ton sceny, i jak mocno czyta to lektor.
- **Pomiary silników maszynowych** — `kiedyś`. Skrypty obciążeniowe dla domyślnych wartości batch, współbieżności i retry; równoległość plików tylko wtedy, gdy jeden plik nie wysyca API. Źródło: [stage-4-requirements.md](work/00-rebuild/stage-04-translation/plans/02-requirements-v1.md), sekcja „Tropy / odłożone”.

### 1.2 Heurystyki napisów

- **Dokładność podziału dialog / szyld** — `zrobione`. Reguły, liczby i to, co świadomie zostaje błędne: [29-spoken-sign-split](work/29-spoken-sign-split/specification.md), issue [#16](https://github.com/MattyMroz/AniShift/issues/16). `Potem`: podpisy wersalikami w SRT i piosenka w stylu dialogu bez oznaczenia.
- **Granice stylów po tłumaczeniu** — `teraz`. Issue [#34](https://github.com/MattyMroz/AniShift/issues/34).
- **Polski podział wierszy i layout ASS** — `teraz`. Issue [#22](https://github.com/MattyMroz/AniShift/issues/22).
- **Pusty `displayed` wykryty przed kosztowną pracą** — `zrobione`. Issue [#47](https://github.com/MattyMroz/AniShift/issues/47) zamknięte; zmiana weszła w [PR #61](https://github.com/MattyMroz/AniShift/pull/61).

### 1.3 Typesetting, koloryzowanie, presety stylów

- **Automatyczny typesetting szyldów i piosenek** — `odłożone` przez właściciela 2026-12-25 po dziesięciu próbach; co działało, co nie i od czego zacząć przy powrocie: [30-sign-typesetting](work/30-sign-typesetting/README.md). Szyldy i OP/ED mają wyglądać jak ręczny typesetting. Pozycjonowanie we współrzędnych względnych i bezwzględnych, ustandaryzowanych dla każdego typu ekranu (także szerokokątnego i zakrzywionego); wspólny rdzeń do ponownego użycia w MangaShift.
- **Silnik layoutu napisów** — `potem`. Deterministyczny layout i kontrola jakości: [reference/subtitle-layout-engine.md](reference/subtitle-layout-engine.md), wcześniejszy plan [03-subtitle-layout.md](work/05-automation/plans/03-subtitle-layout.md).
- **Jak pracują profesjonalni tłumacze napisów** — `do zbadania`. Czas wyświetlania, tempo czytania, podział napisów i długość wypowiedzi TTS to osobne zagadnienia. Style i pozycje ASS świadczą o obecności typesettingu, nie o jego jakości. Punkty wyjścia: [Netflix Polish Timed Text Style Guide](https://partnerhelp.netflixstudios.com/hc/en-us/articles/216787928-Polish-Timed-Text-Style-Guide), [Subtitle Timing Guidelines](https://partnerhelp.netflixstudios.com/hc/en-us/articles/360051554394-Timed-Text-Style-Guide-Subtitle-Timing-Guidelines), [Subtitle Templates](https://partnerhelp.netflixstudios.com/hc/en-us/articles/219375728-Timed-Text-Style-Guide-Subtitle-Templates). Pary EN/PL z Netflixa nie zostały zweryfikowane.

- **Font napisów zależny od gatunku lub tytułu** — `kiedyś`. Jeden font dialogów właściciela podstawia dziś AniShift (`dialogue_font_file`, [PR #61](https://github.com/MattyMroz/AniShift/pull/61)); font zależny od gatunku lub tytułu wraca razem z własnym odtwarzaczem albo globalnymi stylami. Właściciel chce też (2026-12-23) osobnych fontów dla szyldów i innych napisów na ekranie; sposób wyboru najpierw do omówienia z nim.

### 1.4 Piosenki OP/ED

- **Tłumaczenie i styl piosenek** — `kiedyś`. Dopracowane polskie tłumaczenia piosenek, kolorowe lub stylizowane napisy; karaoke to opcja, nie wymaganie. Rozpoznanie 2026-10-17: żaden z 37 MKV w bibliotece nie ma w napisach tekstów OP/ED (Erai-raws, SubsPlease, CR/AMZN/NF przez ToonsHub, Judas), a 24 mają rozdziały z miejscem openingu i endingu (`Opening`/`Ending` albo `Intro`/`Credits`). Tekst musiałby więc przyjść z zewnątrz (strony z tekstami, napisy innych grup) albo z transkrypcji śpiewu, która przy muzyce jest słaba. OP/ED są identyczne w całej serii, więc raz zgrany tekst można przesuwać do miejsca piosenki (rozdziały, porównanie dźwięku z wzorcem, AniSkip). Lektor piosenek nie czyta, więc dołożenie ich później to tylko przepisanie napisów. Odłożone, bo OP/ED zwykle się przewija po pierwszym odcinku.

### 1.5 Gotowe polskie napisy z zewnątrz

- **Polskie napisy zamiast tłumaczenia** — `do zbadania`. Gdy wydanie nie ma polskich napisów, szukać ich w zewnętrznych źródłach (ogłoszenia grup, w tym kanały Discord, dodatki napisów Stremio), a przy późniejszej lepszej wersji opcjonalnie przygotować poprawiony wynik. Otwarte: źródło i uprawnienia, wykrywanie wydań i poprawek, dopasowanie do odcinka i wersji wideo, czy czekać na PL, czy podmieniać później. Zmiana samych napisów nie zmienia nagranego lektora. Wiąże się z kontrolą zawartości (2). Wykonalność pobierania wydań polskich grup z Discorda (dobre tłumaczenia, ale około tydzień po emisji) bada [#162](https://github.com/MattyMroz/AniShift/issues/162).

## 2. Potem: wygoda na PC

Oglądanie tylko lokalnie na PC. Cel: zobaczyć obrazek, poznać tytuł, wybrać, pobrać, obejrzeć, usunąć.

- **Kontrola zawartości po pobraniu** — `częściowo`. Polskie napisy → bez tłumaczenia; obce → tłumaczenie; brak napisów → jedna zamiana wydania; lektor zawsze. Reguła roli ścieżki i odrzucanie wydania bez napisów dialogowych w subskrypcji weszły w [PR #74](https://github.com/MattyMroz/AniShift/pull/74); zamiana przy pobraniu ręcznym zostaje. Sekcja E4 w [masterplanie](work/08-acquisition/masterplan.md), plan: [17-content-check](work/17-content-check/README.md).
- **Próg pewności dla automatu** — `kiedyś`. Rozszerzenie reguły `zgodny` progiem pewności dopiero po teście na świeżym zbiorze: [algorithm-spec.md](work/08-acquisition/a1-algorithm/specification.md) §7.
- **Filmy, dodatki i osobne audio PL w subskrypcji** — `kiedyś`. Warunki powrotu: [spec.md](work/08-acquisition/specification.md) §11.
- **Brakujące tytuły odcinków z TVmaze** — `zrobione`. [PR #141](https://github.com/MattyMroz/AniShift/pull/141), issue [#58](https://github.com/MattyMroz/AniShift/issues/58) zamknięte.
- **Zbiorczy cel produktu** — epic [#49](https://github.com/MattyMroz/AniShift/issues/49).

## 3. Razem z API i grafiką

- **Lista MyAnimeList** — `potem`. Ustalona z właścicielem, tylko konto MAL: [specyfikacja](work/25-mal-anilist-lists/specification.md), [#160](https://github.com/MattyMroz/AniShift/issues/160).
- **Szczegóły tytułów na stronę i podsumowania sezonów** — `kiedyś`. Obsada, opisy i zwiastuny pobierane dopiero wtedy, gdy użyje ich jakaś funkcja: [#192](https://github.com/MattyMroz/AniShift/issues/192).
- **Agregator** — `kiedyś`. Harmonogram emisji, banery i newsy z wielu stron, z którego od razu zakłada się subskrypcję. AnimeSchedule odłożone, bo wymaga tokenu i atrybucji ([spec.md](work/08-acquisition/specification.md) §11).
- **Spis sezonu** — `potem`, zaraz po Liście. Lista tytułów sezonu z jedną dużą okładką i zwiastunem pod klawiszem: [specyfikacja](work/25-mal-anilist-lists/specification.md), [#161](https://github.com/MattyMroz/AniShift/issues/161).
- **API, agent, MCP** — `kiedyś`. Najpierw API, agent dopiero na nim; każda warstwa dokłada złożoności. Teraz bez REST API i strony WWW.

## 4. Lektor

- **Lokalny TTS (Chatterbox, OmniVoice, Fish, Supertonic, własny model)** — `odrzucone na teraz`. Modele są ogromne (np. 40 GB) i wolne: generowanie odcinka trwa około godziny. Dopóki działa obecny dostawca (elevenbytes), nie szukamy lokalnego TTS. Wcześniejsza ocena Supertonic: [stage-6-requirements.md](work/00-rebuild/stage-06-tts-audio/specification.md) §4.7.
- **Lektor przez ElevenReader** — `zrobione` w [PR #78](https://github.com/MattyMroz/AniShift/pull/78), dalej [11-elevenreader-tts](work/11-elevenreader-tts/README.md); odbiór właściciela czeka. Opis pierwotnego pomysłu:
  - Opis: automat w przeglądarce loguje się na konto ElevenReader, tworzy wpis z tekstem odcinka, odtwarza go przyspieszony (16×, 32× albo 64×, jeśli się da) i przechwytuje gotowe audio (MP3 trafia do pamięci jako plik).
  - Lokalny model wyrównania tekstu do audio (ASR / forced alignment) z dokładnością co do milisekundy tnie nagranie na kwestie, a z nich składa się ścieżkę lektora. W tym zastosowaniu model musi obsługiwać polski.
  - Motywacja: darmowy plan ma 10 h audio miesięcznie; płatny daje praktycznie nieograniczone użycie modeli ElevenLabs (Multilingual v2, v3, Eleven v4, Flow 4).
  - Wątpliwości: wydajność, bo każdy odcinek to osobny projekt w aplikacji.
  - **Ryzyko do sprawdzenia przed jakąkolwiek implementacją:** zgodność z regulaminem ElevenReader i ElevenLabs. Automatyzacja aplikacji konsumenckiej i użycie jej audio poza nią mogą naruszać warunki i grozić utratą konta.
- **Gemini 3.8 Live jako lektor albo tłumacz** — `do zbadania`. Klucz Gemini właściciela ma ten model (Live API) bez limitu zapytań dziennie i na minutę, z limitem 65K tokenów na minutę. Live API to model rozmowy głosowej w czasie rzeczywistym; trzeba sprawdzić jakość polskiego głosu, kontrolę tempa i czy da się z niego zrobić silnik TTS albo tłumaczenia.
- **Wiele głosów (głos per postać)** — `kiedyś`. Pole `Actor` lub styl ASS mapowany na głos TTS. Zależy od jakości klasyfikacji i pól `Actor` w fansubach; mnoży koszt płatnych silników. ElevenReader ma eksperymentalne „Character Voices” (beta), które samo przydziela głosy postaciom; może się przydać do audiobooków, na razie bez wdrożenia.

## 5. Utrzymanie i technika

- **Podział `automation.py`** — `kiedyś`. Decyzja właściciela: na razie nie ciąć, wszystko w jednym pliku jest akceptowalne. Stan z commita `287cb20`: plik ma 9372 linie, klasa `AutomationOwner` około 7600 z nich (linie 772–8394). Obszary: biblioteka i usuwanie, preview i start, subskrypcje, transfery, zapis stanu i zdarzenia. Są przeplecione i dzielą pola konstruktora; na przykład `_save` jednocześnie rozlicza subskrypcje, zapisuje stan, dopisuje historię, emituje zdarzenia i planuje transfery. Rozbicie na mixiny tylko rozrzuciłoby te zależności. Jeśli kiedyś, to w tej kolejności:
  1. Tani pierwszy krok: `_selection_confirmed`, `_restorable`, `_selection_basis` i `_selection_mismatch` przyjmują jawne dane, a nie ownera, więc można je przenieść do `anishift/application/transfers.py` bez zmiany zachowania.
  2. Przy pracy nad API: uporządkować projekcje z użyciem `anishift/application/control_views.py`, zachowując oba formaty odpowiedzi.
  3. Większe wydzielenie dopiero przy udowodnionej granicy, np. rozliczenie subskrypcji jako funkcja „snapshot, czas i fakty transferów → nowy stan”, z zapisem dalej u jednego ownera.

  Podfoldery w `application/` poprawiają tylko nawigację, nie spójność. Sygnał, że już trzeba: kolejna funkcja wymaga zmian w kilku niezwiązanych obszarach ownera, regresje wracają na ich styku albo API zmusza do powielania reguł.
- **Uproszczenie kodu** — `kiedyś`. Audyt złożoności: usunięcie mechanizmów i funkcji bez wymagań przy zachowaniu kontraktów chronionych testami; usunięcie martwych ścieżek grup i kategorii. Dawny etap E5 w [masterplanie](work/08-acquisition/masterplan.md).
- **Przegląd testów** — `kiedyś`. Mniej powtarzalnych testów przy tych samych dowodach: issue [#43](https://github.com/MattyMroz/AniShift/issues/43).
- **Pomiary przed optymalizacją** — `kiedyś`. Czas zjadają pobieranie, LLM, TTS i ffmpeg, nie Python, więc przepisanie na Rust nie ma uzasadnienia. Najpierw zmierzyć start, responsywność i etapy: issue [#44](https://github.com/MattyMroz/AniShift/issues/44). Odłożona wydajność TTS i audio: [stage-6-tts-performance-optimization.md](work/00-rebuild/stage-06-tts-audio/plans/03-tts-performance-optimization.md) §12.
- **Tor audio na PyAV** — `kiedyś`. Nie pokrywa renderu mp4 ani wypalania napisów, więc binarka ffmpeg i tak zostaje; ryzyko regresji na długim lektorze. Tylko tor audio i tylko z testem porównawczym starego i nowego toru.
- **Licznik kosztów API** — `kiedyś`. Szacunek zużycia znaków TTS i tokenów LLM w podsumowaniu przebiegu, wyraźnie opisany jako szacunek.
- **Cache metadanych AniList** — `kiedyś`. Plik z TTL zamiast ponownych zapytań o te same tytuły przy działającym AniList; dopiero gdy limit zapytań zacznie przeszkadzać. Kopię na czas awarii robi [12-catalog-fallback](work/12-catalog-fallback/README.md).
- **Kwalifikacja recovery i realne media** — `potem`. Issues [#45](https://github.com/MattyMroz/AniShift/issues/45) i [#46](https://github.com/MattyMroz/AniShift/issues/46).
- **Opisy ustawień i nazwy limitów** — `potem`. Issue [#42](https://github.com/MattyMroz/AniShift/issues/42).
- **Drobne długi z etapu 10** — `do zbadania`. Pozycje „Odłożone świadomie” niezwiązane z Textualem (reset wyboru głosu po zmianie nazwy, zmienna środowiska wygrywająca z `.env`, walidacja międzypolowa `LlmConfig`, nieużywany `EventBuffer`, ciężki import `anishift/config/settings.py`) w [decisions.md](work/01-textual-tui/decisions.md); każdą sprawdzić w obecnym kodzie przed pracą.
- **Uwagi dla MangaShift** — `kiedyś`. W MangaShift binarki nie są weryfikowane hashem, a hash modelu jest w dwóch miejscach. Szkic jednego katalogu zasobów (binarki i modele, `kind` oddzielony od `source.type`) przyda się, gdy AniShift dostanie lokalny model. Pełny tekst: `git show bede512:docs/reference/todo-mangashift.md`.
- **Backport paska wielu zadań do MangaShift** — `kiedyś`. AniShift dołożył do wspólnego `utils/rich_console` klasę `MultiProgressManager` (`progress/multi.py`: wiele pasków naraz, kolor na zadanie, karmienie bajtami); żeby `utils/` pozostał wspólny 1:1, trzeba ją przenieść do MangaShift. Szczegóły: `git show bede512:docs/reference/todo-mangashift.md`, sekcja „Backport do MangaShift”.

## 6. Dalekie

- **Centrum rozrywki w przeglądarce** — `kiedyś`. Strona zamiast TUI, AniShift na własnym VPS przetwarza w tle, odtwarzanie jakości mpv w przeglądarce. Otwarte: gdzie trzymać media (około 1,5 GB na odcinek), czy wystarczy SQLite, czy MKV z ASS da się odtwarzać bez transkodowania.
- **Zdalny worker** — `kiedyś`. Wcześniejsza próba (PR #54, #55) zamknięta bez scalenia.
- **Stremio** — `kiedyś`. Wykorzystanie Stremio i import pliku: [import-and-stremio.md](work/05-automation/research/import-and-stremio.md).
- **Lektor od razu w odtwarzaczu** — `kiedyś`. Skrypt Lua dla mpv, który sam podpina lektora leżącego obok MKV, albo flaga domyślnej ścieżki dla lektora. Dziś dołożone ścieżki mają polski język i nazwę, ale flagę domyślną `no` (`anishift/services/composition/commands.py:171-176`).
- **Manga i inne treści** — `kiedyś`. Manga ze wspólnymi heurystykami MangaShift, może filmy i inne treści. Ta sama wyszukiwarka może szukać mangi i manhwy (AniList zna typ `MANGA` i kraj pochodzenia), np. jako wejście do MangaShift; zapytanie trzeba potwierdzić próbą na AniList. Wizja właściciela (2026-11-30): zwykła pobierarka mang z przypiętych stron i dysków; lista mang i manhw przychodzi razem z MAL i AniList ([#160](https://github.com/MattyMroz/AniShift/issues/160)).
- **Demo terminala w README** — `kiedyś`. Issue [#48](https://github.com/MattyMroz/AniShift/issues/48).

## 7. Zrealizowane albo odrzucone

Krótka lista, żeby te pomysły nie wracały.

**Zrealizowane:**

- Czuwanie nad folderem i rezydent w tle.
- Auto-pobieranie anime: zakładka Anime, subskrypcje, prywatny qBittorrent.
- Klasyfikator stylów ASS (`anishift/services/subtitles/classifier.py`); dalsza praca w 1.2.
- Biblioteka jako widok tytułów i okładki w panelu: [18-library-titles-covers](work/18-library-titles-covers/README.md)
  (czeka na odbiór właściciela, checkpointy H1–H5).

**Odrzucone:**

- **Textual i GUI** — terminal Prompt Toolkit został frontendem; Textual porzucony (gałąź `archive/textual-tui`, issue [#38](https://github.com/MattyMroz/AniShift/issues/38) zamknięte).
- **Sonarr jako silnik** — dublowałby właściciela stanu.
- **Wybór grupy wydającej przez użytkownika** — właściciel nie chce wybierać grupy.
- **Model do tożsamości wydania (Laya)** — brak przewagi nad heurystyką.
- **DeepLX** — 429 z IP użytkownika od pierwszego żądania.
- **Generowanie lektora w locie podczas oglądania** — tłumaczenie i TTS nie wyprzedzą odtwarzania.
- **EmbeddingGemma do audio** — model przyjmuje tylko tekst.
- **Jellyfin i zdalne oglądanie** — decyzja właściciela z 2026-10-12: oglądanie tylko lokalnie na PC, bez zdalnego dostępu, telefonu i tabletu.
