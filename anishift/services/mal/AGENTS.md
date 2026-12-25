# mal

Rozmowa z API MyAnimeList v2: logowanie właściciela, odczyt jego list anime i mangi, zmiana, usunięcie i wyszukiwanie. Nie zna panelu, rezydenta, kolejki zmian ani ścieżek plików; dostaje je od wywołującego.

## Składanie

`MalClient(MalSession(MalConnection(http, control), client_id, MalTokenStore(path)))`, gdzie `client_id` to funkcja, bo właściciel zmienia go w panelu bez restartu rezydenta, a `control` to transport klienta `http`; z niego pochodzi koniec wstrzymania w `MalPausedError.until`.

## Reguły

- Token, kod, weryfikator, Client ID, nazwa konta i tytuły nie trafiają do logu, tekstu wyjątku ani `repr`; nowe pole z taką treścią dostaje `repr=False`, a błąd dekodowania odpowiedzi nie jest przyczyną wyjątku, bo trzyma jej treść. Pilnuje tego `test_secrets_and_titles_stay_out_of_logs_errors_and_repr`.
- Adres z tokenem zaczyna się od `https://api.myanimelist.net/v2/`, a przekierowań nie śledzisz, bo token trafiłby na obcy serwer.
- Błąd albo zły kształt którejkolwiek strony listy to błąd całego odczytu, bo brakująca strona wygląda jak usunięte wpisy.
- Atrapa MAL w testach ma tylko pola potwierdzone prawdziwym odczytem albo dokumentacją (`docs/work/25-mal-anilist-lists/`).

- `MalRefusedError` to tylko 400 i 404; każdy inny nieoczekiwany kod jest `MalUnavailableError`, bo po trwałej odmowie wywołujący cofa zmianę właściciela.

## Zachowanie MAL

- Średniej, sezonu, dat, okładki, studia i liczby odcinków brakuje w pojedynczych wpisach; 0 odcinków znaczy „nieznane” i daje `None`.
- Studia (`studios`) mają kształt gatunków: lista obiektów z `id` i `name`. Pytasz o nie tylko dla anime, bo mangi ich nie mają.
- MAL po cichu przycina za duży postęp, a `completed` ustawia pełną liczbę odcinków, dlatego `save` po zapisie czyta wpis i zwraca jego prawdziwy stan. Gdy zapis przeszedł, a odczyt po nim nie, `save` daje `MalUnconfirmedError`: zmiany nie cofa się, a powtórzenie tych samych wartości jest bezpieczne.
- Pełna liczba odcinków nie zmienia statusu na `completed`; status wysyła wywołujący.
- Usunięcie wpisu, którego nie ma, zwraca 200, a dokumentacja mówi o 404; obie odpowiedzi znaczą „usunięte”.
- Angielska nazwa (`english`) stoi też w `other_names`, bo po nich szuka się tytułu. `airing` pochodzi z pola `status`
  tytułu, nie wpisu: `currently_airing` albo `currently_publishing`.
- Nazwa postępu w odczycie anime to `num_episodes_watched`, a w zapisie `num_watched_episodes`.

## Logowanie

- Adres odbioru `http://127.0.0.1:47821/callback` jest zarejestrowany w aplikacji MAL i musi się zgadzać co do znaku.
- `allow_reuse_address = False` zostaje, bo zwykłe `HTTPServer` pozwala na Windows dwóm procesom słuchać na jednym porcie i nie widzi, że jest zajęty.
- Token odnawia się po 401 oraz wcześniej, gdy zostało mu mniej niż 14 dni, bo według dokumentacji token odświeżania żyje tylko miesiąc, czyli tyle co token dostępu. Nieudane wczesne odnowienie nie psuje zapytania i wraca po godzinie.
- Odnowienie unieważnia starą parę od razu, więc nowa, której nie dało się zapisać, zostaje w pamięci sesji, a zapis powtarza każde następne zapytanie. Plik zmieniony w tym czasie przez inną sesję wygrywa z pamięcią.
- Po odmowie odnowienia sesja czyta plik jeszcze raz i bierze parę, którą zapisała tam inna sesja; dopiero ta sama para daje `MalLoginRequiredError`.
- `MalLoginRequiredError` nie kasuje pliku tokenu, bo odmowę daje też literówka w Client ID.

## Testy

```sh
uv run pytest -n 2 tests/services/mal
uv run pytest -m network tests/services/mal  # prawdziwe konto, tylko odczyt; wymaga config/mal/token.bin
```
