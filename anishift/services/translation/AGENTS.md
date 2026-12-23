# translation

Serwis tłumaczenia: synchroniczna fasada `TranslationService` nad jednym silnikiem z łańcuchem fallbacku. Cel zawsze polski.

## Mapa katalogów

- `service.py` — fasada `TranslationService`, łańcuch fallbacku silników
- `config.py` — `TranslationConfig` (forward-compatible, nieznane klucze ignorowane z warnem)
- `constants.py` — stałe domeny (`TARGET_LANG="pl"`, batch, retries); bez nazw silników i sekretów
- `protocols.py` — kontrakty `TranslationEngine` i `LlmCompleter` (DI z composition root)
- `chunking.py` — domenowe cięcie dokumentu (`chunk_text`); wspólne granice i grafemy są w `anishift/text/`
- `chunk_config.py` — `ChunkConfig`: rozmiar requestu tłumaczenia wybrany dla przebiegu (`chunk_chars`, `chunk_pieces`)
- `_retry.py` — retry z wykładniczym backoffem (sync), bez tenacity
- `types.py` — dataclassy wartości (`BatchedLine`, `TranslatedLine`, `FileTranslation`)
- `errors.py` — hierarchia wyjątków domeny; każda klasa ma własny `error_code`, z którego owner poznaje błąd przejściowy
- `engines/` — rejestr i implementacje silników (deepl/google/llm); ma własny AGENTS.md

## Pułapki

- `TranslationConfig` NIE waliduje typów ani nieznanych kluczy błędem — nieznane klucze tylko logują warning i są ignorowane; brak/pusty `engine` to jedyny warunek rzucający `TranslationConfigError`. `config.py`
- `TranslationConfig` używa `init=False` + ręcznego `__init__` przepisującego pola; `MISSING` default staje się `None` — pominięte pole bez defaultu wyląduje jako `None`, nie rzuci. `config.py`
- Composition wstrzykuje `engine_factory=`, nie gotowy engine. Factory dostaje każdy wpis fallback chain i bazowy `TranslationConfig`; to jedyne wspierane spięcie silnika LLM. `service.py`
- Silnik jest zawsze zamykany w `finally` po każdej próbie, także po sukcesie — `close()` wykona się przed zwrotem. `service.py`
- `translate_file` łapie bazowy `TranslationError`, zachowuje `ErrorContext` w wyniku i natychmiast przepuszcza `CANCELLED`; błędy programistyczne nadal przebijają. `service.py`
- Anulowanie sprawdzane tylko na starcie każdej iteracji łańcucha, nie w trakcie tłumaczenia pliku; rzuca `TranslationError` z `ErrorCode.CANCELLED`. `service.py`
- `_prepare_file` pomija puste/whitespace linie (mapa `-1`); pominięte pozycje przechodzą bez tłumaczenia jako sukces. `service.py`
- `chunk_text` gwarantuje, że konkatenacja kawałków odtwarza wejście DOKŁADNIE (separatory po lewej stronie) — nie wolno trymować kawałków. `chunking.py`
- Tekst dla silnika może zawierać znaczniki stylu `<sN>…</sN>`. LLM ma je zachować (`prompts/system.md`), a Google i DeepL usuwają je przed wysłaniem, więc ich wynik wraca do proporcjonalnego mapowania tagów. `anishift/text/markers.py`
- Efektywny limit cięcia to `min(chunk_limit, char_limit)` — sam duży `char_limit` bez zmiany `chunk_limit` nie da większych kawałków. `chunking.py`

## Konwencje

- Separatory fraz, domknięcia, skróty EN+PL i grafemy pochodzą z bezdomenowego `anishift/text/`; tutaj zostaje hierarchia i pakowanie requestów translation. `chunking.py`
- Heurystyka „fałszywego końca zdania" jest współdzielona z TTS; adapter translation przekazuje jej całe fragmenty przed i po potencjalnej granicy. `chunking.py`
- `_retry` świadomie bez tenacity — nie jest zależnością projektu. `_retry.py`
- `api_calls` w `FileTranslation` liczy logiczne wywołania `translate_batch` (zwykle 1 na wspólny strumień pliku), nie surowe HTTP. `types.py`
- Części jednego szyldu idą w jednym zapytaniu: `translate_batch(tied=...)` niesie indeksy tekstów związanych z poprzednim, a LLM tnie paczki (`max_batch_lines`) i połówki `_split` tylko przed tekstem niezwiązanym. Wyjątki: szyld dłuższy od limitu modelu dzieli się na pół, a naprawa po drugiej usterce wysyła same wadliwe rekordy. Google i DeepL nie używają sąsiednich linii jako kontekstu, więc `tied` pomijają. `service.py`, `engines/llm/service.py`
- Anulowanie dochodzi do silnika: `translate_batch(cancel=...)` sprawdza je przed każdym zapytaniem LLM i każdą próbą `call_with_retry`
  (`_retry.raise_if_cancelled`), więc trwające żądanie HTTP może dobiec, ale następne już nie rusza. Ukończonych partii
  nikt nie zapisuje; przerwane tłumaczenie po wznowieniu idzie od początku pliku.

## Decyzje

- `translation` NIGDY nie importuje `anishift.services.llm` — silnik LLM dostaje protokół `LlmCompleter` przez DI. `protocols.py`
- Per-request limit znaków NIE jest w `TranslationConfig` — to twardy limit silnika (Google 15000, DeepL 128 KiB), by fasada nie mogła go zaniżyć. `config.py`
- `TARGET_LANG = "pl"` zawsze — config nie niesie języka docelowego. `constants.py`
- `_run` scala `spoken` i tekstowe `displayed` chronologicznie do jednego wywołania. LLM zachowuje każde `spoken` i deduplikuje `displayed`; Google/DeepL deduplikują oba. Powtórkę `displayed` rozpoznaje `DisplayedLine.identity` (puste: sam tekst), więc część szyldu wieloczęściowego powtarza się tylko z całym szyldem. `service.py`
