# songs

Polskie napisy openingów, endingów i piosenek w scenach: tekst z czasami i nagranie z Karaoke Mugen, miejsce w odcinku z porównania dźwięku, przekład przez domenę `llm`, linie dopisane do gotowego pliku ASS. Kontrakt: `docs/work/28-opening-songs/specification.md`.

## Składanie

`SongService(KaraokeMugen(http), SongModels(writer, editor), ffmpeg)`, gdzie transportem klienta `http` jest `RequestControl`, a `writer` i `editor` to dwa `LlmService` z `WRITER_TEMPERATURE` i `EDITOR_TEMPERATURE`, bo temperatura należy do całej konfiguracji usługi. Kolejność: `update_season` (raz na serię), `episode_lines` (odcinek), `write_songs` (każdy z dwóch plików napisów).

## Reguły

- Tekst piosenki, przekład, tytuł, nagranie i odpowiedź bazy nie trafiają do logu, tekstu wyjątku, `repr` ani repozytorium; test używa zmyślonych słów i sztucznego dźwięku.
- Wygląd zmieniasz tylko w `look.py`: `render(line, palette, frame)` daje dowolną liczbę zdarzeń, a `song_styles` ich style. Nazwa każdego stylu zaczyna się od `SONG_STYLE`, bo po niej podział napisów i `without_songs` rozpoznają nasze wiersze.
- Zdarzenie w innym stylu odrzuca `with_songs` (`SongLookError`), a pusta lista z `render` znaczy, że linia się nie pokazuje.
- Treść promptów zmieniasz tylko w `prompts/*.md`; lista nastrojów w `rules.md` i `Mood` mają te same słowa.
- `render` jest czystą funkcją, a losowość efektu ma stałe ziarno, bo inaczej drugi przebieg zmienia plik.
- Plik ASS zmieniasz wierszami tekstu, nie zapisem przez pysubs2, bo ten przepisuje nagłówek i pozostałe wiersze.
- Wzorcem dźwięku jest nagranie z Karaoke Mugen, bo do niego są policzone czasy linii; nagranie z innej bazy dało przesunięcie 3,25 s.

## Pułapki

- Czas śpiewu stoi w liniach `Comment` z efektem `karaoke`; gotowe linie `Dialogue` pojawiają się do 0,9 s wcześniej. Sylaby bez liter tylko przesuwają następne.
- libass liczy `\blur` w pikselach `LayoutResY`, a bez tego nagłówka w pikselach filmu, nie skryptu, więc rozmycie skaluje `Frame.blurred`, a resztę rozmiarów `Frame.scaled`.
- Piosenka zapisana w pliku sezonu nie jest więcej pobierana ani tłumaczona, bo właściciel poprawia w tym pliku przekład (`polish`) i barwy.
- Plik sezonu czytasz ponownie tuż przed zapisem, bo przygotowanie piosenki trwa minuty, a właściciel mógł go w tym czasie poprawić.
- Odpowiedź autora ma dwie listy o tych samych numerach: `parse_response` dostaje tylko część po „# Piosenka”, bo inaczej dosłowny sens trafiłby na ekran.
- Nagranie pobierasz częściami po `MAX_BODY_BYTES`, bo `RequestControl` odrzuca większą odpowiedź.
- `ShownLine.syllables` to sylaby oryginału w czasie odcinka; ich liczba nie zgadza się z sylabami polskiej linii.

## Testy

```sh
uv run pytest -n 2 tests/services/songs
uv run pytest -m network tests/services/songs
```
