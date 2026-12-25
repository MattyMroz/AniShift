# Próby typesettingu: archiwum kodu

Gałąź przechowuje skrypty z prób automatycznego typesettingu i efektów do piosenek (24 i 25 grudnia 2026), żeby było do czego wrócić. Nie wchodzi na `main`. Co próbowano i czemu odłożono: `docs/work/30-sign-typesetting/README.md`.

## Foldery

- `frames-and-fonts/`: poprawki ramek i czcionek szyldów oraz ślepe porównania.
- `screen-reading/`: czytanie ekranu przez OneOCR i dokładanie brakujących napisów.
- `hand-made/`: wzory szyldów zrobione ręcznie, silnik pomiaru i rysowania (`silnik.py`).
- `pairing/`: łączenie napisów z japońskim na ekranie przez model.
- `other-track/`: szyldy z innej ścieżki napisów tego samego pliku.
- `in-place/`: ostatni program: napis w miejscu japońskiego, dobór pisma, plansze z tytułem.
- `songs/`: efekty do piosenek; pakiet `songfx/`.
- `fansub-count/`: zliczenie czcionek i nawyków grupy Shisha.

## Od czego zacząć

1. **Szyldy z innej ścieżki:** `other-track/extract.py` (wyciąga ścieżki i czcionki), potem `other-track/pairing.py` (decyzja bez modelu) i `other-track/borrow.py` (gotowe napisy).
2. **Pętla z oceną obrazu:** `in-place/wmiejscu.py` (ostatnia wersja decyzji), `in-place/proba.py` i `in-place/przebieg.py` (rysują nową klatkę, czytają ją OCR i cofają nieczytelne), `in-place/model.py` (zapytanie do modelu).
3. **Efekty do piosenek:** `songs/songfx/song.py`, dalej `songs/build.py`, `songs/check.py` i `songs/measure.py`. Kod do programu czeka na gałęzi `feat/opening-songs`.

## Przed uruchomieniem

- `SIGN_TRIAL_DIR`: folder z danymi prób (indeks ścieżek, klatki, wcześniejsze wyniki).
- `ANISHIFT_WORKSPACE_ROOT`: workspace z gotowymi odcinkami (`songs/build.py`).
- `SHISHA_FOLDER` i `SHISHA_KEY`: publiczny folder grupy Shisha (`fansub-count/shisha-all.py`).
- `SIGN_TRIAL_SERIES`: początek nazw plików porównywanej serii (`in-place/shisha_obok.py`).
- Uzupełnij nazwy i opisy zastępcze: `series-NN`, `SERIES A`, `SERIA A`, `song-NN`, `karaoke-id-NN`, `opis sceny N`, `signNN` i teksty w `hand-made/wersje.py`.
- Popraw korzeń repozytorium: skrypty z `ROOT = HERE.parents[2]` albo `parents[3]` liczą go od dawnego miejsca, stąd właściwy to `parents[4]`.
- Ułóż dawne foldery, które skrypty czytają obok siebie (np. `szyldy-ladniejsze`, `raport`).
- Potrzebne osobno: OneOCR w repozytorium obok, FFmpeg w `external/bin`, mpv, czcionki Windows i Office, klucz Gemini.
- Danych (`.json`, klatek, napisów, czcionek) tu nie ma. Część powstaje od nowa, a spisane ręcznie oceny i prawdy zostały tylko na komputerze właściciela.
- `in-place/slepe.py` (pary dla ślepego sędziego) nie ma na gałęzi, bo kontrola literówek odrzuca jego nazwę.

## Stan kodu

Teksty z odcinków, tytuły i imiona zastąpiono przykładami zmyślonymi. Skrypty po oczyszczeniu nie były uruchamiane: sprawdzono tylko, że się kompilują.
