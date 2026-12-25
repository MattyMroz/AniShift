# Ustawienia AniShift

Jedyne miejsce, w którym każde ustawienie panelu ma pełne wyjaśnienie. Kod
(`anishift/config/field_catalog.py`) trzyma tylko etykiety i jednozdaniowe opisy;
ten dokument opisuje rzeczywiste działanie w runtime, nie zamierzone ani domyślne
limity dostawców. Identyfikator w nawiasie wskazuje pole preferencji, presetu
albo połączenia; miejsce zapisu kluczy API opisuje sekcja Połączenia.

## Słownik

- **Zapytanie** — jedno wywołanie HTTP do dostawcy (tłumaczenie albo synteza).
- **Partia** — grupa linii napisów wysłana w jednym zapytaniu tłumaczenia.
- **Plik** — jedno źródło z workspace (MKV, MP4, napisy albo TXT) przetwarzane
  jako całość; „plików jednocześnie” znaczy: ile źródeł wykonuje dany etap równolegle.
- **Fragment TXT** — kawałek zwykłego tekstu, który staje się jedną linią lektora,
  gdy źródłem jest plik TXT bez wideo.
- **Profil głosu** — wartości zapisane osobno dla pary silnik + głos; zmiana
  głosu przełącza cały profil.

## Jak panel zapisuje

Reguły zapisu opisuje [kontrakt panelu](../work/02-plain-cli/plans/05-panel-state-persistence.md).
W skrócie:

- Chodzenie po liście (`↑↓`, `PageUp`/`PageDown`, `Home`/`End`, kółko) nic nie zmienia.
  Kulka `●` stoi na wartości zapisanej, nie pod kursorem.
- Zmienia dopiero jawna akcja: `Enter` na opcji, `Space` na liście wielokrotnego
  wyboru, `←→` na wierszu z liczbą, wyborem albo „tak/nie”, wpisany znak w edytorze
  tekstu. Każda zapisuje się sama, bez komunikatu sukcesu. Seria strzałek zwija się
  w jeden zapis po 0,4 s bezczynności.
- Po zapisie panel każe rezydentowi przeczytać ustawienia od nowa. Gdy to się nie
  uda, wiersz statusu pokazuje `Zapisano · nie przeładowano · Enter ponawia`.
- Każde wyjście (zejście z wiersza, `Esc`, `Cofnij`, zamknięcie panelu, `Ctrl+C`)
  utrwala oczekującą zmianę natychmiast. Dwa `Ctrl+C` po ostrzeżeniu porzucają
  zmianę, której nie dało się zapisać.
- Dwa wyjątki wymagają `Enter`: klucz API (pół klucza nie może trafić do `.env`)
  i linia własnego głosu (pół linii nie jest głosem).
- Niepoprawna wartość w trakcie pisania milczy; wiersz zachowuje zapisaną wartość.
  Błąd zakresu pokazuje się dopiero w wierszu statusu razem z dozwolonym zakresem.

## Co przywraca „Przywróć domyślne”

Wiersz na ekranach opcji prowadzi do potwierdzenia. Połączenia mają zamiast
resetu osobną akcję usunięcia klucza.

| Ekran | Zakres |
| --- | --- |
| Ogólne, Pobieranie, Napisy, Tłumaczenie, Lektor | tylko pola tego ekranu; pomija pola, które po drodze przestały być aktywne (np. opcje LLM po powrocie silnika do Google). Reset ekranu Lektor usuwa też własne głosy |
| Własne głosy | tylko lista własnych głosów ElevenBytes |
| Wynik | cały domyślny preset Auto (produkty i polityki razem — to jeden plik) |
| Auto | domyślny preset Auto i wszystkie receptury bazowe trzymane przez rezydenta; ekrany podrzędne Auto przywracają tylko własną recepturę (receptura video to preset Auto) |
| Ustawienia (root, „WSZYSTKO”) | `settings.json` w całości oprócz obu adresów Palantira, domyślny preset Auto i receptury rezydenta |

Reset nigdy nie usuwa kluczy z `.env`; służy do tego `Usuń klucz` w Połączeniach.
Adresy enrollmentu Palantira (konto 1 i 2) zostają po każdym resecie.
Reset preferencji i presetu to dwa zapisy: jeżeli drugi zawiedzie, panel
informuje o częściowym resecie. Enter pozwala ponowić brakujący zapis.

## Kiedy zmiana zaczyna działać

Każdy krok zlecenia (wyciąganie, tłumaczenie, synteza, miks, składanie) bierze
ustawienia i klucze API z chwili, w której rusza. Krok w toku kończy na swoich, a
każdy krok, który jeszcze czeka, także w trwającym zleceniu, dostaje nowe. Wyjątki:

- `Kodek lektora` i oba priorytety języków zmieniają sam plan. Trwające zlecenia
  kończą kroki w toku, zatrzymują się i są planowane od nowa; gotowe kroki, których
  zmiana nie dotyka, zostają. Przy wyłączonym automacie zlecenie automatyczne czeka
  wstrzymane. Podgląd zrobiony przed taką zmianą jest odrzucany przy starcie.
- `Kolejność przetwarzania` zlecenie czyta, gdy rezydent je przyjmuje, i potem jej
  nie zmienia.
- `Tempo końcowe` miks bierze z nagranych klipów, więc odcinek z gotowym lektorem
  zachowuje tempo z syntezy. `Głośność lektora`, `Głośność oryginału` i `Korekta
  głośności głosu` obowiązują z chwili startu miksu, korekta według wybranego wtedy
  głosu.
- Czcionkę dialogów napisy dostają, gdy powstają; zmiana nie przerabia gotowych.
- `Wynik`, `Auto` i receptury: zlecenie pamięta swoje produkty i polityki z chwili
  zaplanowania, także przy ponowieniu (`P`) i wznowieniu po restarcie.
- Źródła wydań i czekanie na polskie napisy działają od następnego sprawdzenia,
  także dla odcinków, które już czekają.
- `Okładki` działają od razu.

Sama zmiana silnika, modelu czy głosu nie robi od nowa kroków już gotowych, także
przy ponowieniu. Drugie okno AniShift czyta `settings.json` i `.env` przy swoim
starcie i nie odświeża się samo. Jego zapis zmienia w pliku tylko wybrane ustawienie,
a zmiany zapisane w innym oknie zostają i od tej chwili są w nim znane. Zmiana ustawień
sama niczego nie usuwa obok źródła.

## Ogólne

### Kolejność przetwarzania (`processing_order_policy`)

- Co robi: `Najpierw gotowe` wykonuje każde zadanie, gdy tylko jego wejście jest
  gotowe, więc pliki mogą kończyć się w dowolnej kolejności. `Ścisła kolejność plików`
  wstrzymuje wyniki późniejszych plików, dopóki wcześniejsze nie skończą; pliki
  kończą się po kolei kosztem równoległości.
- Wartości · domyślnie: `ready_first`, `strict_natural` · `ready_first`.
- Silnik: wszystkie; działa na cały przebieg.
- Przykład: seria 12 odcinków ma być gotowa od pierwszego — `strict_natural`.

### Priorytet języków audio (`audio_language_priority`)

- Co robi: kolejność kodów języka, według której Auto wybiera osadzoną ścieżkę
  audio w MKV, gdy nie wskazano jej ręcznie.
- Format · domyślnie: kody ISO 639-2 po przecinku · `jpn, eng, zho`.
- Przykład: dubbing angielski przed japońskim — `eng, jpn`.

### Priorytet języków napisów (`subtitle_language_priority`)

- Co robi: kolejność kodów języka dla osadzonej ścieżki napisów. Plik napisów obok
  wideo (ta sama nazwa, ASS przed SRT) ma pierwszeństwo przed ścieżką osadzoną
  przy polityce `auto`.
- Format · domyślnie: kody ISO 639-2 po przecinku · `pol, eng`.
- Przykład: źródło ma napisy angielskie i niemieckie, tłumaczyć z angielskiego — `eng`.

### Jakość obrazu (`composition_quality_preset`)

- Co robi: jakość x264 przy wypalaniu napisów w MP4 i przy MP4 audiobooka z okładką:
  `Wysoka` CRF 18, `Zrównoważona` CRF 21, `Kompaktowa` CRF 24. MP4 z wideo bez
  wypalania i MKV kopiują obraz bez ponownego kodowania.
- Wartości · domyślnie: `high`, `balanced`, `compact` · `balanced`.
- Zależność: dla wideo skutek tylko przy MP4 z `Napisy wypalone w MP4` innym niż
  `Brak`; dla folderu `cover/` zawsze.
- Przykład: MP4 na telefon z małą pamięcią — `compact`.

### Okładki (`show_covers`)

- Co robi: pokazuje okładkę AniList podświetlonego tytułu po lewej stronie list panelu
  (Anime, Subskrypcje, Przetwarzanie, Biblioteka). Wyłączone okładki zostawiają tabelę na
  środku jak bez okładek. Klawisz `K` w panelu przełącza to samo ustawienie. Działa tylko
  w terminalu z obrazami SIXEL.
- Wartości · domyślnie: włączone, wyłączone · włączone.
- Przykład: okładka zabiera miejsce w wąskim oknie — wyłącz ją klawiszem `K`.

### Kolumny Listy i sezonu (`mal_anime_columns`, `mal_manga_columns`, `season_columns`)

- Co robi: nazwy kolumn obok tytułu, od lewej, osobno dla anime, mang i widoku sezonu. Ustawiasz je
  klawiszem `W` na samej tabeli, więc w Ustawieniach nie mają wiersza. Nieznana nazwa jest pomijana,
  a pusta lista zostawia sam tytuł.
- Wartości: `mean`, `score`, `progress`, `season`, `type`, `studio`, `genres`, `aired`, `updated`; mangi mają
  `volumes` i `start`, a nie mają `season` ani `studio`; sezon ma `start`, `score`, `progress`, `studio`, `type`
  i `genres`.
- Domyślnie: `mean, score, progress, season, type` · `mean, score, progress, volumes, start, type` ·
  `start, score, progress, studio, type`.

## Pobieranie

### Źródła wydań (`source_tsukihime`, `source_torrentio`, `source_nyaa`, `source_knaben`, `source_nekobt`)

- Co robi: wybiera strony, na których AniShift szuka wydań odcinka: TsukiHime,
  Torrentio, Nyaa, Knaben i nekoBT. Wyłączone źródło nie dostaje żadnego zapytania
  przy liście wydań ani w subskrypcji.
- Wartości · domyślnie: włączone, wyłączone · wszystkie włączone.
- Zależność: z TsukiHime AniShift wie, czy poprzedni odcinek miał polskie napisy, i od
  tego zależy `Czekanie na polskie napisy (h)`.
- Przykład: strona od kilku dni nie odpowiada i wydłuża szukanie — wyłącz ją.

### Czekanie na polskie napisy (h) (`subscription_polish_wait_h`)

- Co robi: ile najwyżej godzin subskrypcja czeka na wydanie z polskimi napisami, zanim
  weźmie wydanie bez nich. Czas biegnie od chwili, gdy odcinek powinien być dostępny.
- Długość czekania zależy od poprzedniego odcinka: miał polskie napisy — cała
  ustawiona wartość; nie miał — bez czekania; nie wiadomo — najwyżej 2 godziny.
- Zakres · domyślnie: 0–48 · 2; `0` wyłącza czekanie.
- Zależność: tylko subskrypcje. `T` („pobierz teraz”) pomija czekanie dla jednego odcinka.
- Przykład: polska wersja wychodzi zwykle pół dnia po angielskiej — `12`.

## Napisy

### Plik czcionki dialogów (`dialogue_font_file`)

- Co robi: kwestie czytane przez lektora dostają kopię swojego stylu z tą czcionką (styl
  `<nazwa> (dialog)`); szyldy zostają w czcionkach wydania. Plik i jego warianty z tego samego
  katalogu (ta sama rodzina, wszystkie polskie litery) trafiają do MKV jako załączniki i do
  katalogu czcionek przy wypalaniu MP4, gdy napisy używają tej rodziny. Napisy SRT się nie zmieniają.
- Wartości · domyślnie: ścieżka do pliku czcionki · puste (wyłączone). `anishift setup`
  wpisuje tu czcionkę z prywatnego repozytorium fontów, gdy konto ma do niego dostęp,
  a pole jest puste; także po resecie.
- Zależność: zapis odrzuca plik nieczytelny, bez nazwy rodziny albo bez polskich liter. Gdy plik
  zniknie później, plan pokazuje ostrzeżenie, a dialogi zostają w czcionce wydania.
- Przykład: `C:\Users\Ja\Videos\mpv\portable_config\fonts\ITC Officina Sans Std PL - Bold.ttf`.

### Lektor a napisy ekranowe (`sign_narration`)

- Co robi: lektor czyta polskie napisy ekranowe (szyldy, tytuły) w pauzach między kwestiami.
  Kwestie zostają dokładnie w tych samych miejscach; napis nigdy nie nachodzi na kwestię ani na
  inny napis. Piosenek (także śpiewanych przez postać), karaoke, odgłosów w `*...*`, stopek
  autorów napisów, rysunków, napisów w czasie piosenek (czołówka, tyłówka) i tekstów z mniej niż
  dwiema literami lektor nie czyta w żadnym trybie.
- Wartości · domyślnie: `off` (nie czyta), `smart` (czyta, gdy napis jest ważny i mieści się w
  pauzie; napisu przeczytanego w ciągu 10 s ani odgłosu zapisanego powtórzonym słowem, np.
  „TUP TUP”, nie czyta), `always` (czyta każdy napis, który mieści się w pauzie w czasie jego
  wyświetlania lub do 3 s po nim) · `smart`.
- Zależność: działa tylko dla napisów z czasami źródła. W pliku SRT napisem ekranowym jest tylko
  podpis wersalikami, gdy plik tak zapisuje podpisy. Syntezowane są napisy, dla których
  jest wolna pauza, więc rośnie liczba znaków wysyłanych do silnika TTS (zwykle kilkanaście
  procent); dla płatnych silników to koszt.
- Przykład: `off`, gdy lektor ma czytać wyłącznie dialogi.

### Najwyższe przyspieszenie napisów (`sign_speed_up_percent`)

- Co robi: gdy napis ekranowy nie mieści się w pauzie, lektor czyta go trochę szybciej zamiast go
  pominąć. Bierze najmniejsze przyspieszenie, które wystarcza, a napisy czytane jeden po drugim
  mają wspólne tempo. Przyspieszenie nigdy nie zabiera miejsca napisowi, który bez niego był czytany.
  Dialog zawsze zostaje w swoim tempie i miejscu, a wysokość głosu się nie zmienia.
- Zakres · domyślnie: 0–20% · 20%; `0%` wyłącza przyspieszanie, więc taki napis wypada.
- Zależność: wiersz widać, gdy `Lektor a napisy ekranowe` nie ma wartości `Nie czyta`. Przyspieszenie
  dochodzi do `Tempo końcowe` głosu i korzysta z gotowego nagrania, więc nic nie kosztuje.
- Przykład: tabliczki z imionami, czytane jedna po drugiej, brzmią za szybko — `15%`; ostatnia może
  wtedy wypaść.

## Tłumaczenie

### Silnik tłumaczenia (`translation_engine`)

- Co robi: wybiera, kto tłumaczy napisy na polski.
- Wartości · domyślnie: `google` (bez klucza, darmowy endpoint), `deepl` (klucz
  DeepL), `llm` (dostawca i model z wiersza `Model tłumaczenia`) · `google`.
- Zależność: wiersze LLM widać tylko przy `llm`. Widoczne `Plików jednocześnie (Google/DeepL)`
  ma skutek wyłącznie dla Google/DeepL.
- Przykład: aby użyć wybranego modelu językowego, wybierz `llm` i `Model tłumaczenia`.

### Model tłumaczenia (`llm_provider` + `llm_provider_model_id`)

- Co robi: dostawca i identyfikator modelu używane przez silnik `llm`. Lista
  pokazuje modele Palantira z listy wbudowanej w serwis LLM i dostawców
  z ustawionym kluczem; `Własny model…` pozwala wpisać identyfikator modelu dostawcy,
  pod warunkiem przejścia walidacji formatu.
  Obie wartości zapisują się razem.
- Domyślnie: `gemini` · `gemini-3.5-flash-lite`.
- Zależność: tylko przy silniku `llm`; dostawca musi mieć klucz w Połączeniach.
- Przykład: `Własny model…` → OpenAI → `gpt-5-mini`.

### Linii na zapytanie (`translation_batch_size`)

- Co robi: ile linii napisów trafia do jednego zapytania. `0` (wyświetlane
  jako `domyślnie`) oznacza wartość silnika: Google i DeepL po 50 linii,
  a LLM cały plik w jednym zapytaniu. Google dodatkowo nie przekracza
  15 000 znaków na zapytanie, DeepL swojego limitu bajtów.
- Zakres · domyślnie: 0–500 linii · 0.
- Silnik: wszystkie.
- Przykład: model LLM gubi numery przy długich odcinkach — 150, żeby ciąć plik na partie.

### Plików jednocześnie (Google/DeepL) (`translation_concurrency`)

- Co robi: ile plików Google albo DeepL tłumaczy równolegle, łącznie we wszystkich
  trwających zleceniach. Zapytania wewnątrz jednego pliku idą zawsze po kolei,
  partia po partii; to ustawienie nie zwiększa równoległości w obrębie pliku.
- Zakres · domyślnie: 1–16 plików · 1.
- Silnik: `google`, `deepl`. Przy `llm` wiersz pozostaje widoczny, ale nie ma skutku;
  LLM ma własny limit `Plików jednocześnie (LLM)`.
- Przykład: 6 odcinków z DeepL i wystarczający limit konta — 3.

### Ponowień po błędzie tłumaczenia (`translation_max_retries`)

- Co robi: ile razy Google albo DeepL ponawia zapytanie po błędzie przejściowym
  (sieć, limit zapytań). Dla LLM ta liczba ogranicza tylko naprawy odpowiedzi
  łamiącej kontrakt numerowanych linii; błędy dostawcy LLM ponawia stały
  harmonogram opisany w sekcji Połączenia.
- Zakres · domyślnie: 0–10 · 3.
- Silnik: wszystkie.
- Przykład: darmowy Google często odrzuca zapytania — 6.

### Plików jednocześnie (LLM) (`llm_max_concurrency`)

- Co robi: ile plików silnik `llm` tłumaczy równolegle. Partie jednego pliku idą
  po kolei.
- Zakres · domyślnie: 1–16 plików · 4.
- Silnik: tylko `llm`.
- Przykład: dostawca zwraca błędy limitu — 1.

### Temperatura (`llm_temperature`)

- Co robi: losowość próbkowania modelu; puste pole zostawia wartość dostawcy.
- Palantir: parametr nie jest wysyłany przy aktywnym myśleniu — OpenAI/xAI
  bez wariantu `none` (także domyślnie) oraz Claude z opcją `thinking`.
- Zakres · domyślnie: 0,0–2,0 · 0,3.
- Silnik: tylko `llm`.
- Przykład: bardziej powtarzalne tłumaczenie — 0,1.

### Top-p (`llm_top_p`)

- Co robi: próbkowanie jądrowe modelu; puste pole zostawia wartość dostawcy.
- Palantir: parametr nie jest wysyłany przy aktywnym myśleniu — OpenAI/xAI
  bez wariantu `none` (także domyślnie) oraz Claude z opcją `thinking`.
- Zakres · domyślnie: 0,0–1,0 · 1,0.
- Silnik: tylko `llm`.
- Przykład: model dodaje dziwne słowa — 0,9.

### Limit tokenów odpowiedzi (`llm_max_output_tokens`)

- Co robi: maksymalna długość jednej odpowiedzi modelu; puste pole zostawia
  wartość dostawcy. Za mały limit ucina partię i wymusza naprawę.
- Zakres · domyślnie: 1–32 000 · 32 000.
- Silnik: tylko `llm`.
- Przykład: ograniczyć koszt jednej odpowiedzi — 8000.

### Styl (`llm_translation_style`)

- Co robi: wybiera plik promptu stylu z `anishift/services/translation/engines/llm/prompts/styles/`.
- Wartości · domyślnie: `neutral`, `funny`, `adult-extreme`, `shadow-slave` · `neutral`.
- Silnik: tylko `llm`.
- Przykład: komedia — `funny`.

### Znaków na fragment TXT (`translation_chunk_chars`)

- Co robi: gdy źródłem jest plik TXT bez wideo, tekst jest cięty na fragmenty
  o tej maksymalnej długości (po akapitach, zdaniach i frazach). Każdy fragment
  staje się jedną linią lektora: jest tłumaczony jak linia napisów i czytany
  jako jeden klip. Przy napisach ASS/SRT nie ma żadnego skutku.
- Zakres · domyślnie: 200–4000 znaków · 750.
- Silnik: wszystkie; skutek tylko dla TXT.
- Przykład: 400 tworzy krótsze porcje tekstu do syntezy; nie ustawia długości pauz.

## Lektor

### Silnik (`tts_engine`)

- Co robi: wybiera dostawcę syntezy polskiego lektora.
- Wartości · domyślnie: `elevenbytes` (publiczne proxy ElevenLabs, bez klucza),
  `edge` (Microsoft Edge, bez klucza), `elevenlabs` (oficjalne API, klucz),
  `elevenreader` (ElevenReader przez Google Chrome z zalogowaną sesją, model Eleven v4),
  `sapi` (głosy Windows zainstalowane w systemie) · `elevenbytes`.
- Zależność: zmiana silnika przełącza model, głos i cały profil głosu. Głos innego
  silnika nie przechodzi dalej: ElevenBytes dostaje `dallin`, Edge, SAPI i ElevenReader
  swój głos domyślny; zapisane profile głosów zostają. ElevenLabs nie ma głosu
  domyślnego: dopóki nie wpiszesz identyfikatora głosu, praca z lektorem nie rusza.
- ElevenReader czyta cały odcinek jednym dokumentem i tnie nagranie na kwestie w
  pauzach. Kwestia urwana w pół zdania, po której następna zaczyna się bez przerwy,
  łączy się z nią w jedną kwestię lektora. Trwały błąd (wylogowanie, blokada konta,
  brak kredytów, zły głos) kończy syntezę komunikatem z akcją naprawczą; powrót do
  ElevenBytes to wybór tego silnika tutaj.
- Przykład: proxy ElevenBytes nie działa, a klucza nie masz — `edge`.

### Model / endpoint (`tts_provider_model_id`)

- Co robi: model albo endpoint aktywnego silnika.
- Wartości · domyślnie: ElevenBytes tylko `run5`; ElevenLabs
  `eleven_multilingual_v2`, `eleven_flash_v2_5`, `eleven_v3` · `eleven_multilingual_v2`;
  Edge tylko `edge-default`; ElevenReader tylko `eleven_v4`; SAPI tylko `sapi5`.
- Przykład: ElevenLabs — `eleven_flash_v2_5`, gdy ważniejszy jest krótszy czas
  odpowiedzi niż jakość.

### Głos (`tts_voice_id`)

- Co robi: głos aktywnego silnika. Profil (tempo, korekta, równoległość, opcje
  natywne) jest zapisany osobno dla każdej pary silnik + głos.
- Wartości · domyślnie: ElevenBytes alias `dallin` i aliasy z `Własne głosy` · `dallin`;
  Edge `pl-PL-MarekNeural`, `pl-PL-ZofiaNeural` · Marek; ElevenLabs wpisany
  identyfikator głosu z konta; ElevenReader `fronczewski` (Piotr Fronczewski), `adam`
  (Adam) · `fronczewski`; SAPI `agnieszka`, `zosia` · `agnieszka`.
- Przykład: ElevenLabs — wklej `voice_id` z panelu ElevenLabs.

### Własne głosy (`elevenbytes_custom_voices`)

- Co robi: lista dodatkowych głosów ElevenBytes; każdy to linia
  `alias | nazwa | ID głosu`. Alias pojawia się na liście `Głos`. Pusta linia
  usuwa głos; usunięcie aktywnego aliasu wraca do `dallin`.
- Domyślnie: lista pusta.
- Silnik: tylko `elevenbytes`.
- Przykład: alias `narrator`, nazwa `Narrator spokojny` i ID skopiowane od dostawcy.

### Syntez jednocześnie / Odcinków jednocześnie (`tts_profile.concurrency`)

- Co robi: dla `elevenbytes`, `edge` i `elevenlabs` (`Syntez jednocześnie`) ile zapytań
  syntezy jednego pliku leci równolegle do dostawcy; pliki są syntetyzowane po jednym
  naraz, a miks poprzedniego może trwać równolegle. Dla `elevenreader`
  (`Odcinków jednocześnie`) ile odcinków nagrywa się naraz, każdy w osobnej
  przeglądarce.
- Zakres · domyślnie: 1–100 zapytań · `dallin` 85, głosy Edge 16, ElevenLabs i własne
  głosy ElevenBytes 1; ElevenReader 1–4 odcinki · 4.
- Silnik: wszystkie poza SAPI, które zawsze robi 1 i nie ma wiersza.
- Zależność: wartość należy do profilu aktywnego głosu.
- Przykład: proxy odrzuca zapytania — 20.

### Ponowień po błędzie syntezy głosu (`tts_max_retries`)

- Co robi: ile razy ponowić syntezę jednego klipu po błędzie przejściowym.
- Zakres · domyślnie: 0–10 · 3.
- Silnik: wszystkie.
- Przykład: słabe łącze gubi pojedyncze klipy — 6.

### VPN ElevenBytes (`elevenbytes_vpn_enabled`)

- Co robi: kieruje zapytania ElevenBytes przez wbudowane darmowe serwery 1VPN
  z automatycznym przełączaniem przy błędzie sieci; wyłącza limit czasu
  pojedynczego zapytania w harmonogramie syntezy.
- Wartości · domyślnie: tak / nie · nie.
- Silnik: tylko `elevenbytes`.
- Przykład: proxy odpowiada błędem z Twojego adresu — tak.

### Tempo końcowe (`tts_profile.postprocess_tempo`)

- Co robi: mnożnik tempa nałożony przez FFmpeg na gotowe klipy, po syntezie.
- Zakres · domyślnie: 0,5–2,0 × · 1,0; `dallin` 1,25, `fronczewski` 1,35, `adam` 1,35.
- Silnik: wszystkie; wartość należy do profilu głosu.
- Przykład: lektor nie nadąża za szybkimi dialogami — 1,3.

### Korekta głośności głosu (`tts_profile.voice_mix_offset_db`)

- Co robi: poprawka w LU dodawana do `Głośność lektora` dla tego głosu.
- Zakres · domyślnie: dowolna liczba LU (strzałki co 0,5) · 0 LU; `fronczewski`
  +0,5 LU, `adam` +2,5 LU, SAPI Agnieszka +2 LU.
- Silnik: wszystkie; wartość należy do profilu głosu.
- Przykład: ten głos jest cichszy od innych — 1,5.

### Tempo natywne (`tts_profile.native_rate`)

- Co robi: tempo mowy ustawiane u dostawcy, przed `Tempo końcowe`.
- Format · domyślnie: Edge `+40%` (od `-100%` do `+100%`); SAPI Agnieszka liczba
  całkowita −10…10 · 5; SAPI Zosia słowa na minutę ≥ 1 · 200.
- Silnik: `edge`, `sapi`.
- Przykład: Edge czyta za szybko — `+20%`.

### Głośność natywna (`tts_profile.native_volume`)

- Co robi: głośność ustawiana u dostawcy.
- Format · domyślnie: Edge `+0%` (od `-100%` do `+100%`); SAPI Agnieszka 0–100 · 65;
  SAPI Zosia 0,0–1,0 · 0,7.
- Silnik: `edge`, `sapi`.
- Przykład: cichy głos Edge — `+10%`.

### Wysokość głosu (`tts_profile.native_pitch`)

- Co robi: przesunięcie wysokości głosu Edge.
- Format · domyślnie: od `-100Hz` do `+100Hz` · `+0Hz`.
- Silnik: tylko `edge`.
- Przykład: niższy Marek — `-5Hz`.

### Stabilność, Podobieństwo, Ekspresja, Wzmocnienie mówcy (`tts_profile.engine_options.stability`, `tts_profile.engine_options.similarity_boost`, `tts_profile.engine_options.style`, `tts_profile.engine_options.use_speaker_boost`)

- Co robi: parametry głosu ElevenLabs przekazywane wprost do dostawcy.
- Zakres · domyślnie: 0,0–1,0 · 0,5; 0,0–1,0 · 0,75; 0,0–1,0 · 0,0; tak / nie · tak.
- Silnik: tylko `elevenlabs`.
- Przykład: głos „pływa” między klipami — stabilność 0,7, ekspresja 0,0.

### Prędkość natywna (`tts_profile.engine_options.speed`)

- Co robi: prędkość mowy ElevenLabs po stronie dostawcy, przed `Tempo końcowe`.
- Zakres · domyślnie: 0,7–1,2 · 1,0.
- Silnik: tylko `elevenlabs`.
- Przykład: wolniejsza mowa u dostawcy — 0,9.

### Format natywny (`tts_profile.engine_options.output_format`)

- Co robi: format pobierany z ElevenLabs (oficjalne tokeny MP3, Opus, WAV);
  końcowy kodek lektora i tak wynika z `Kodek lektora`.
- Domyślnie: `mp3_44100_128`.
- Silnik: tylko `elevenlabs`.
- Przykład: wyższy bitrate z ElevenLabs — `mp3_44100_192`.

### Sesja ElevenReader, „Zaloguj” i „Wyloguj”

- Co robi: wiersz `Sesja ElevenReader` pokazuje wynik ostatniego sprawdzenia przez
  nagrywanie (`zalogowano · 30.10 14:03`, `nie zalogowano · …` albo `nie sprawdzono`).
- `Zaloguj (otwórz okno Chrome)`: otwiera zwykłe okno Google Chrome na profilu
  AniShift z biblioteką ElevenReadera i od razu kończy: `Otwarto okno ElevenReadera ·
  zaloguj się i zamknij okno`. Logujesz się sam; AniShift okna nie steruje, nie czeka
  na nie i nie sprawdza sesji. Stan sesji uaktualni następne nagranie.
- `Wyloguj (usuń ciasteczka ElevenReadera)`: po potwierdzeniu usuwa z profilu
  AniShift tylko ciasteczka i dane strony ElevenReadera; konto Google i inne strony
  zostają. Zapisuje „nie zalogowano”. Pomaga, gdy ElevenReader odrzucił przeglądarkę
  AniShift; potem użyj `Zaloguj` i zaloguj się w oknie.
- Obie akcje odmawiają, gdy profil jest w użyciu (otwarte okno ElevenReadera,
  nagrywanie): `✗ Profil przeglądarki jest w użyciu — zamknij okno ElevenReadera albo
  poczekaj na koniec nagrywania`. Inne wyniki: `✗ Nie znaleziono Google Chrome`, `✗ Nie
  udało się otworzyć okna Chrome`, `✗ Nie udało się usunąć ciasteczek ElevenReadera`.
- Wiersz `Na koncie mógł zostać …` (`posprząta następne nagranie`): zaległe sprzątanie
  konta wykonuje następne nagranie lektora ElevenReader.
- Gdzie: sesja żyje w profilu Chrome w `config/elevenreader/chrome-profile/`, wynik
  sprawdzenia w `config/elevenreader/session.json` (bez sekretów). AniShift nie
  zapisuje e-maila ani hasła.
- Silnik: tylko `elevenreader`. `anishift doctor` pokazuje brak Chrome jako błąd, a
  brak profilu albo ostatnie „nie zalogowano” jako ostrzeżenie z akcją `Zaloguj`.

### Kodek lektora (`tts_output_profile`)

- Co robi: kodek pliku lektora zapisywanego obok źródła i ścieżki lektora w MKV.
- Wartości · domyślnie: `aac`, `eac3`, `flac`, `mp3`, `opus`, `wav` · `eac3`.
- Zależność: `Bitrate lektora` widać tylko dla kodeków stratnych.
- Przykład: odtwarzacz nie zna EAC3 — `AAC`.

### Bitrate lektora (`tts_output_bitrate`)

- Co robi: bitrate FFmpeg dla kodeka stratnego. Puste pole oznacza wartość
  zależną od kodeka i liczby kanałów, np. stereo: EAC3 `384k`, AAC `256k`,
  MP3 `320k`, Opus `192k`.
- Format: liczba z `k` albo `M`, np. `192k`.
- Zależność: tylko `aac`, `eac3`, `mp3`, `opus`.
- Przykład: mniejszy plik lektora — `192k`.

### Głośność lektora (`narrator_over_source_lu`)

- Co robi: o ile LU lektor jest głośniejszy od oryginału w miksie. AniShift mierzy
  zintegrowaną głośność (EBU R128) lektora i oryginału, dobiera wzmocnienie lektora i
  dodaje `Korekta głośności głosu`; na wyjściu miksu limiter trzyma szczyty poniżej
  −1 dBFS. Plik z samym lektorem nie dostaje wzmocnienia ani limitera.
- Zakres · domyślnie: dowolna liczba LU (strzałki co 0,5) · 7,5 LU.
- Przykład: lektor ginie w muzyce — 9.

### Głośność oryginału (`original_gain_db`)

- Co robi: wzmocnienie oryginalnej ścieżki w dB podczas miksu z lektorem.
- Zakres · domyślnie: dowolna liczba dB (strzałki co 0,5) · 0 dB.
- Przykład: muzyka zagłusza lektora — −4.

## Wynik (`requested_products`)

Produkty domyślnego presetu Auto dla wideo, zapisane w `config/presets.json`. To samo
ustawienie widać w `Auto › Wideo` jako `Produkty wideo`. Co najmniej jeden musi być
zaznaczony; wybór zapisuje się przy każdym `Enter`/`Space`. Foldery `translate/`,
`audiobook/` i `cover/` mają własne produkty i tej listy nie czytają.

- Przykład: potrzebne same napisy — zostaw tylko `Polskie napisy`.

| Produkt | Identyfikator | Co powstaje obok źródła |
| --- | --- | --- |
| Polskie napisy | `full_pl` | pełne polskie napisy w formacie z `Format napisów` |
| Polski lektor | `narration_audio` | miks lektora z oryginałem w kodeku z `Kodek lektora` |
| MKV | `mkv` | MKV z oryginalnymi ścieżkami plus `Ścieżki MKV` |
| MP4 | `mp4` | MP4 z dźwiękiem z `Dźwięk MP4` i ewentualnie wypalonymi napisami |
| Napisy źródłowe | `source_subtitles` | napisy źródłowe wyodrębnione do pliku |
| Polskie dialogi | `spoken_pl` | tylko linie czytane przez lektora |
| Polskie napisy ekranowe | `displayed_pl` | linie zaklasyfikowane jako ekranowe, np. szyldy; z obcych napisów SRT powstają tylko razem z lektorem albo pełnymi polskimi napisami |

Domyślnie: `full_pl` i `narration_audio`.

## Auto

Polityki domyślnego presetu Auto; również w `config/presets.json`. Ręczny ma
własne wybory na każdy przebieg (źródło, ścieżki, rola zewnętrznego audio) i ich
nie zapisuje.

### Źródło napisów (`subtitle_source_policy`)

- Co robi: skąd brać napisy do tłumaczenia. `Automatycznie`: plik obok źródła
  o tej samej nazwie (ASS przed SRT), a gdy go nie ma, osadzona ścieżka według
  `Priorytet języków napisów`. `Plik obok źródła`: tylko plik obok; brak to odmowa
  przed startem. `Osadzone w MKV`: tylko ścieżka osadzona. `Bez napisów`: produkty
  wymagające tekstu są odmawiane.
- Wartości · domyślnie: `auto`, `sidecar`, `embedded`, `none` · `auto`.
- Zależność: w folderze `subs/` Auto zawsze bierze plik obok, bez względu na to pole.
- Przykład: plik obok wideo ma złe napisy — `Osadzone w MKV`.

### Język źródła (`source_subtitle_language`)

- Co robi: zastępuje język z metadanych napisów. Puste pole zostawia metadane
  jako podstawę wyboru; brak oznaczenia nie potwierdza polskiego tekstu.
  `pl`, `pol` i `pl-PL` znaczą polski.
- Domyślnie: puste.
- Przykład: ścieżka bez oznaczenia języka, a wiesz, że jest angielska — `eng`.

### Tłumaczenie (`translation_action`)

- Co robi: `Automatycznie` tłumaczy, gdy źródło nie jest polskie. `Zawsze tłumacz`
  tłumaczy także polskie źródło. `Nie tłumacz` publikuje produkty PL tylko z
  polskiego źródła; niepolskie źródło to odmowa przed startem, a napisy źródłowe
  można nadal wypalić bez tłumaczenia.
- Wartości · domyślnie: `auto`, `translate`, `do_not_translate` · `auto`.
- Przykład: polskie napisy źródła są złe — `Zawsze tłumacz`.

### Format napisów (`subtitle_output_format`)

- Co robi: format polskich produktów napisów: `Jak źródło` zachowuje ASS lub SRT
  źródła, `ASS` i `SRT` wymuszają format.
- Wartości · domyślnie: `preserve`, `ass`, `srt` · `preserve`.
- Przykład: telewizor czyta tylko SRT — `SRT`.

### Ścieżki MKV (`mkv_tracks`)

- Co robi: ścieżki dokładane do MKV obok oryginalnych: napisy źródłowe, polskie
  napisy, polskie napisy ekranowe, polski lektor. Pusty wybór daje MKV z
  oryginalnymi ścieżkami. Dołożenie napisów źródłowych może powielić ścieżkę
  osadzoną.
- Wartości · domyślnie: `source_subtitles`, `full_pl_subtitles`,
  `displayed_pl_subtitles`, `narration_audio` · brak.
- Zależność: tylko gdy w Wynik zaznaczono MKV.
- Przykład: jeden plik z polskim dźwiękiem i napisami — `Polski lektor` i `Polskie napisy`.

### Dźwięk MP4 (`mp4_audio_source`)

- Co robi: `Automatycznie` daje polski lektor, gdy w Wynik jest `Polski lektor`,
  inaczej oryginalne audio. `Oryginalne audio` i `Polski lektor` wymuszają wybór;
  lektor bez produktu audio i tak uruchamia syntezę i miks.
- Wartości · domyślnie: `auto`, `original`, `narration` · `auto`.
- Zależność: tylko gdy w Wynik zaznaczono MP4.
- Przykład: MP4 z napisami i japońskim głosem — `Oryginalne audio`.

### Napisy wypalone w MP4 (`burn_subtitle_product`)

- Co robi: które napisy wypalić w obraz MP4. Każda wartość poza `Brak` koduje
  obraz ponownie zgodnie z `Jakość obrazu`.
- Wartości · domyślnie: `none`, `source`, `full_pl`, `displayed_pl` · `none`.
- Zależność: tylko gdy w Wynik zaznaczono MP4.
- Przykład: telewizor bez obsługi napisów — `Polskie napisy`.

## Receptury folderów (`Auto › Tłumaczenie`, `Auto › Audiobook`)

Dotyczą tylko Auto w folderach zadaniowych; zapisuje je rezydent.

### Wynik TXT (`translate.text_result`)

- Co robi: co powstaje z pliku TXT w `translate/`: `TXT · zachowaj akapity` albo
  `SRT · czasy robocze, bez synchronizacji`.
- Wartości · domyślnie: `text`, `subtitles` · `text`.
- Zależność: tylko pliki TXT; z plików napisów zawsze powstają polskie napisy.
- Przykład: chcesz przejrzeć przekład w edytorze napisów — `SRT`.

### Tłumaczenie w folderze `translate/` (`translate.translation_action`)

- Co robi: jak `Tłumaczenie` w Auto, ale dla `translate/`.
- Wartości · domyślnie: `auto`, `translate`, `do_not_translate` · `auto`.
- Przykład: źródło oznaczone jako polskie ma obce zdania — `Zawsze tłumacz`.

### Tłumaczenie audiobooka (`audiobook.translation_action`)

- Co robi: czy tekst jest tłumaczony przed przeczytaniem; dotyczy `audiobook/` i `cover/`.
- Wartości · domyślnie: `auto`, `translate`, `do_not_translate` · `auto`.
- Przykład: tekst jest już po polsku i ma zostać słowo w słowo — `Nie tłumacz`.

### Czytanie SRT (`audiobook.timeline`)

- Co robi: `Ciągłe · przerwy 0,3 s` czyta tekst bez czasów źródła; `Zachowaj czasy SRT`
  układa kwestie w czasie z pliku. Dotyczy `audiobook/` i `cover/`.
- Wartości · domyślnie: `continuous`, `source_times` · `continuous`.
- Zależność: `Zachowaj czasy SRT` przy zwykłym TXT kończy się odmową, bo nie ma czasów.
- Przykład: nagranie ma pasować do istniejącego filmu — `Zachowaj czasy SRT`.

## Połączenia

Klucze leżą w `.env` obok kodu, nigdy w `settings.json`. Zmienna systemowa o tej
samej nazwie ma pierwszeństwo (wiersz pokazuje `skonfigurowane · system`).
Panel maskuje wartości kluczy. `Usuń klucz` kasuje wpis z `.env`;
reset panelu kluczy nie rusza.

Bez klucza wybranego silnika Auto nie zaczyna odcinka, który tego silnika potrzebuje, także
jego darmowych kroków, i mówi o tym jednym powiadomieniem. Po dodaniu klucza albo zmianie
silnika w panelu praca rusza sama. Klucz dopisany ręcznie do `.env` działa dopiero po
następnej zmianie ustawień w panelu albo po restarcie rezydenta.

Dostawcy LLM (Gemini, OpenAI, Anthropic, DeepSeek, OpenRouter, OpenAI-compatible)
przyjmują dowolnie wiele kluczy w jednej zmiennej, rozdzielonych przecinkami, np.
`ANISHIFT_GEMINI_API_KEYS=klucz-prywatny,klucz-firmowy`. Panel pokazuje je jako
`Klucz 1`, `Klucz 2`… (bez wartości), `Dodaj klucz` dopisuje nowy na końcu, a
wybór klucza i `Tak` usuwa go. Kolejność to kolejność prób.

`Kilka kluczy jednego dostawcy` (`api_key_mode`, zapisany w `settings.json`):

- `Pierwszy, następny po błędzie` (`failover`, domyślnie) — każde zapytanie zaczyna
  od klucza 1;
- `Na zmianę` (`rotate`) — kolejne zapytania zaczynają od kolejnego klucza.

Przykład: dwa darmowe klucze z małym limitem — `Na zmianę`.

Każdy błąd dostawcy (limit, wyczerpana pula, odrzucony klucz, przeciążenie 503,
przekroczony czas, sieć) od razu przenosi zapytanie na następny klucz. Gdy w jednej
rundzie zawiodą wszystkie klucze, AniShift czeka i zaczyna kolejną rundę: najwyżej
5 rund, przerwy 10, 30, 60 i 60 s (krótszy `retry-after` dostawcy ma pierwszeństwo).
Klucz odrzucony jako nieważny, bez środków albo z wyczerpaną pulą nie wraca w tym
samym zapytaniu. Błędy samego zapytania (zły model, za długi kontekst, blokada
treści, anulowanie) kończą je od razu. Po ostatniej rundzie odcinek dostaje jeden
błąd z nazwą dostawcy i liczbą kluczy, które zawiodły.

| Połączenie | Identyfikator | Zmienna w `.env` | Używa |
| --- | --- | --- | --- |
| Palantir Foundry | `palantir_token` | `ANISHIFT_PALANTIR_TOKEN` (zapasowo `FOUNDRY_API_TOKEN`) | modele Palantira z katalogu; `Testuj połączenie` sprawdza wybrany model |
| Palantir Foundry · Adres | `palantir_enrollment_base_url` | zapisany w `settings.json`, nie w `.env` | adres `https://` enrollmentu z trasami proxy Foundry; puste pole blokuje modele Palantira |
| Palantir Foundry · konto 2 | `palantir_secondary_token` | `ANISHIFT_PALANTIR_SECONDARY_TOKEN` | zapasowe konto: przejmuje zapytanie, gdy konto 1 odpowie błędem 429 albo 500 i wyższym |
| Palantir Foundry · konto 2 · Adres | `palantir_fallback_enrollment_base_url` | zapisany w `settings.json`, nie w `.env` | adres `https://` enrollmentu konta 2 |
| Gemini | `gemini_api_keys` | `ANISHIFT_GEMINI_API_KEYS` (lista po przecinku) | silnik `llm`, dostawca `gemini` |
| OpenAI | `openai_api_keys` | `ANISHIFT_OPENAI_API_KEYS` (lista po przecinku) | silnik `llm`, dostawca `openai` |
| Anthropic | `anthropic_api_keys` | `ANISHIFT_ANTHROPIC_API_KEYS` (lista po przecinku) | silnik `llm`, dostawca `anthropic` |
| DeepSeek | `deepseek_api_keys` | `ANISHIFT_DEEPSEEK_API_KEYS` (lista po przecinku) | silnik `llm`, dostawca `deepseek` |
| OpenRouter | `openrouter_api_keys` | `ANISHIFT_OPENROUTER_API_KEYS` (lista po przecinku) | silnik `llm`, dostawca `openrouter` |
| OpenAI-compatible | `openai_compatible_api_keys` (opcjonalny) | `ANISHIFT_OPENAI_COMPATIBLE_API_KEYS` (lista po przecinku) | silnik `llm`, dostawca `openai_compatible` (własny serwer albo brama) |
| OpenAI-compatible · Adres | `openai_compatible_base_url` | `ANISHIFT_OPENAI_COMPATIBLE_BASE_URL` | bazowy URL tego serwera |
| DeepL | `deepl_api_key` | `ANISHIFT_DEEPL_API_KEY` | silnik tłumaczenia `deepl` |
| ElevenLabs | `elevenlabs_api_key` | `ANISHIFT_ELEVENLABS_API_KEY` | silnik lektora `elevenlabs`; ElevenBytes go nie używa |
| MyAnimeList · Client ID | `mal_client_id` | `ANISHIFT_MAL_CLIENT_ID` | logowanie do MyAnimeList; ekran prowadzi krok po kroku od strony MAL do zalogowania |

## Pola poza panelem

`settings.json` trzyma też pola, których panel nie pokazuje:

- `primary_model_alias` — alias modelu głównego z katalogu, celowo ukryty; żaden
  ekran go nie zmienia i nie ma wpływu na tłumaczenie.
- `schema_version` — wewnętrzne; nie służy do ręcznej konfiguracji.
