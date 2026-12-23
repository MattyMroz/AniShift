# LLM engine

Silnik tłumaczenia przez wstrzyknięty `LlmCompleter` (provider-agnostic).
Rejestrowany pod `engine_id = "llm"`.

## Pułapki

- Nie importuje `anishift.services.llm`. Konkretny completer podłącza wyłącznie
  granica w `application/runtime.py`.
- Przyjmuje tylko `LlmTranslateConfig`; zwykły `TranslationConfig` jest błędem.
- Obsługuje wyłącznie wynikowy język polski (`target_lang == "pl"`). Język
  źródłowy nie jest wysyłany do modelu.
- Nie odzyskuje fragmentów odpowiedzi i nie traktuje tekstu źródłowego jako
  udanego tłumaczenia.
- Pierwsza odpowiedź na daną prośbę z jakąkolwiek usterką nie wnosi żadnej linii
  i ta sama prośba idzie jeszcze raz w całości, bo model, który pominie treść
  jednej linii i numeruje dalej, zostawia każdy następny przekład pod numerem
  sąsiada, a lukę domyka numer brakujący, pusty, powtórzony albo linia bez numeru.
  Prośba o naprawę podzbioru to nowa prośba.
- Druga usterkowa odpowiedź na tę samą prośbę naprawia tylko numery puste,
  powtórzone i z linią bez numeru, żeby jedna uparta linia nie mnożyła zapytań.
- Podział na stabilne połowy następuje przy limicie kontekstu lub wyjścia i po
  drugiej odpowiedzi ze złym zestawem numerów (brakujący, nieproszony, zła
  kolejność). Po `_MAX_MISNUMBERED` takich odpowiedziach na partię i jej połowy
  tłumaczenie kończy się błędem.
- Nadal przechodzi przesunięcie w drugiej z rzędu usterkowej odpowiedzi na tę samą
  prośbę, gdy domyka je numer pusty, powtórzony albo linia bez numeru (pierwsza
  mogła mieć dowolną usterkę).
- Bez śladu przechodzi odpowiedź z kompletem numerów po jednym razie: treść jednej
  linii pominięta, a inna rozbita na dwa numery albo powtórzona pod następnym, oraz
  ucięty tekst ostatniej linii, gdy dostawca nie zgłosi limitu wyjścia.
- Porażka pojedynczej linii rzuca `TranslationEngineError`.
- `max_batch_lines=None` (default) wysyła cały plik w jednym żądaniu. Wartość
  dodatnia tnie partię; `runtime.py` podaje tu surową preferencję użytkownika, nie
  default Google.

## Kontrakt numerowanych linii

- `line_contract.py` jest JEDYNYM właścicielem formatu: wzorca, ucieczki,
  serializacji, parsowania i klasyfikacji naruszeń. Prompty opisują ten sam
  kontrakt słowami, ale niczego nie walidują.
- Wejście jest osobnym `TextPart`: jedna linia `[N] tekst` na napis, gdzie numer
  to indeks w żądaniu. Wyjście musi mieć dokładnie jedną linię `[N] tłumaczenie`
  na każdy żądany numer, w tej samej kolejności.
- Podział wiersza wewnątrz napisu jedzie jako `\n`; nieuciekniony przesunąłby
  każdy następny numer. Odwracanie ucieczki jest JEDNOPRZEBIEGOWE (regex), bo
  dwa kolejne `replace` psują napis z literalnym `\n`.
- `parse_response` nie rzuca wyjątku dla naruszenia: zwraca zaufane wpisy ORAZ
  jedno naruszenie z numerami do powtórzenia, bo pętla naprawy potrzebuje obu.
  Z `partial=False` każde naruszenie unieważnia całą partię.
- Linia niepasująca do wzorca unieważnia numer, który poprzedza — a gdy nie ma
  otwartego numeru, całą partię. Nigdy nie jest cicho pomijana.
- Numer powtórzony i z pustym tłumaczeniem unieważnia siebie; numer brakujący,
  spoza żądania i zła kolejność (`NUMBERING_KINDS`) unieważniają całą partię
  i wygrywają z innym rodzajem naruszenia. Odpowiedź bez żadnego żądanego numeru
  nie jest brakiem numeru, więc nie dzieli partii.
- Kolejność sprawdza się po POZYCJI w żądaniu, nie po wielkości numeru — inaczej
  naprawa podzbioru (`[12]` przed `[7]` w kolejnym żądaniu) odrzucałaby poprawną
  odpowiedź.
- Puste linie i ogrodzenia bloku kodu są pomijane.
- Diagnostyka retry jest po polsku i nie zawiera treści napisów ani surowej
  odpowiedzi; powyżej 20 numerów podaje ich liczbę zamiast listy.

## Prompty

- Prompty są zasobami pakietu w `prompts/`: `system.md`, `translation.md`,
  `retry.md` oraz dokładnie jeden wybrany plik `styles/*.md`.
- `PromptLoader` używa `importlib.resources`, dlatego zasoby muszą działać także
  z zainstalowanego wheel.
- Nazwy trzech promptów bazowych są stałe. UI odkrywa style po nazwach
  bezpośrednich plików Markdown; ustawienia przechowują tylko nazwę stylu.
- Brakujący, pusty, nie-UTF-8 lub wadliwy zasób jest `TranslationConfigError`.
  Nie dodawaj zapasowej treści promptu w stałych ani `config/prompts`.
- `retry.md` musi zawierać dokładnie jeden token `{{validation_error}}`.
