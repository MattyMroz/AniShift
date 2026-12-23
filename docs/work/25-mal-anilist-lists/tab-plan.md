---
kind: plan
status: draft
baseline: 55c17b97
created: 2026-12-23
---

# Plan: kompletna zakładka Lista

Wymagania: [tab-specification.md](tab-specification.md) (W1–W27). Zastępuje fazy 4–7 z [plan.md](plan.md). Jeden rezultat:
zakładka, którą właściciel otwiera raz i w której wszystko działa. Wszystko powstaje na gałęzi `feat/mal-list-tab` i trafia
do właściciela jako całość.

## Stan aktualny

- Gałąź ma działający odczyt, filtry, sortowanie, szukanie, okładki i logowanie: `cli/interactive/mal_list.py`,
  `mal_list_view.py`, podłączenie w `state.py`, `settings.py`, `app.py`. Commit `55c17b97` ukrył kolumny i jest cofany.
- Rezydent ma całą logikę zmian: `application/mal_list/` (`list_change`, `list_add`, `list_remove`, `list_find`), z kolejką
  sprawdzoną na prawdziwym koncie.
- Wspólna tabela to `anime_view.render_anime` ze `_spec` na ekran; Subskrypcje i Biblioteka mają w niej kolumny
  „Odcinki”, „Gotowe” i „Stan”. Zaznaczenie `[x]` rysuje `_Canvas.box`.
- Tytuł w panelu daje `episode_selection.entry_title`: angielski, inaczej romaji. `MalTitle.other_names` miesza dziś
  angielski, japoński i synonimy, więc nie wiadomo, która nazwa jest angielska.
- Gotowe odcinki znają `library.downloaded_episodes` i `DownloadedEpisode.number` (numer w obrębie wpisu AniList). Parę
  numerów daje ARM (`services/catalog/arm.py`), dziś bez pola `myanimelist` i tylko w jedną stronę.
- Zakładkę Anime otwiera z zewnątrz `AnimeController.open_subscription`; wejścia „pokaż odcinki tego wpisu z
  zaznaczonymi” nie ma. Subskrypcję zakłada `ResidentSession.subscription_add`.
- Gałąź `feat/panel-actions` zmienia ten sam `state.py`, zaznaczanie w Przetwarzaniu i `Ctrl+Z`.

## Decyzje

- **D1.** Najpierw dołączamy `feat/panel-actions` po jej recenzji, żeby Lista korzystała z tego samego zaznaczania i nie
  rozwiązywać konfliktów dwa razy. Gdy recenzja się przeciąga, krok 1 i 2 idą bez niej.
- **D2.** Tabela Listy zostaje ekranem `render_anime`. Różnice idą do `_spec`, a nie do osobnego malowania.
- **D3.** `MalTitle` dostaje pole `english`. Kopia `list.json` dostaje nową wersję schematu, a starą rezydent czyta z MAL
  od nowa, bo kopię zawsze da się odtworzyć.
- **D4.** Pary numerów trzyma rezydent w `config/mal/ids.json` (`application/mal_list/ids.py`): dla wpisów, które AniShift
  pobierał albo subskrybuje, i dla wpisu, z którego właściciel właśnie pobiera. Brak pary jest pamiętany tydzień. Zapytania
  idą na wątku listy, pojedynczo, nigdy w odpowiedzi na klawisz inny niż `D` i `S`.
- **D5.** `list_show` oddaje przy wpisie liczbę gotowych odcinków, najwyższy gotowy numer, numer AniList i czy jest
  subskrypcja. Fakty podaje owner jedną funkcją; `automation.py` nie dostaje logiki.
- **D6.** Cofanie (`Ctrl+Z`) żyje w panelu: wartości wpisów sprzed zmiany, w kolejności. Cofnięcie to zwykła zmiana przez
  `list_change` albo `list_add`, więc działa też bez sieci i po konflikcie.
- **D7.** Zmiana kilku wpisów to jedno polecenie `list_change_many`, zapisane w kolejce jednym zapisem pliku, bo 100
  osobnych poleceń to 100 zapisów i połowicznie wykonana zmiana po zerwaniu połączenia.
- **D8.** Formularz to ekran wewnątrz zakładki w układzie wierszy Ustawień (`←→` zmienia wartość), bez okna na wierzchu.

## Kroki

Każdy krok kończy się testami, zrzutami porównanymi z istniejącą zakładką i commitem.

1. **Widok (W1–W9, W24, W26).** Cofnięcie `55c17b97` w części kolumn, `english` w `services/mal`, nagłówki, zapis `2/13`,
   kolumna Gotowe (puste dane do kroku 3), linia pod tabelą, sortowanie po średniej MAL, znikanie kolumn. Dowód: zestawienie
   zrzutów z Subskrypcjami i Biblioteką z tych samych rozmiarów.
2. **Zmiany (W10–W17, W25, W27).** `application/mal_list`: `list_change_many`. Panel: klawisze, zaznaczanie, formularz,
   cofanie, dodawanie, usuwanie, komunikaty `notices` pokazywane raz (znacznik ostatniego pokazanego w ustawieniach panelu
   nie powstaje: rezydent dostaje `list_notices_seen`). Dowód: testy każdego klawisza na atrapie rezydenta i na prawdziwym
   `MalList`, szybkie `+` naciśnięte 20 razy, cofnięcie zmiany zbiorowej, odmowa MAL w trakcie.
3. **Połączenie (W18–W22).** `ids.py`, ARM w obie strony z polem `myanimelist`, fakty o gotowych i subskrypcjach, wejście
   do odcinków wpisu z zaznaczonymi trzema następnymi, `E` w Bibliotece i odcinkach subskrypcji. Dowód: testy z parą, bez
   pary, z dwiema parami i bez sieci; żadne pobranie ani usunięcie nie zmienia listy.
4. **Mangi (W23).** Przełącznik `G`, rozdziały i tomy w tabeli, formularzu, `C` i cofaniu.
5. **Odbiór.** Prowadzący przechodzi drogę z warunków przyjęcia w prawdziwej konsoli Windows i na prawdziwym koncie, potem
   niezależna recenzja zgodności ze specyfikacją. Znalezisko wraca do kroku, w którym powstało, i recenzja powtarza się do
   czystego wyniku.

Kroki 1 i 2 robi jeden wykonawca (Opus), bo dzielą stan zakładki. Krok 3 zaczyna drugi wykonawca od strony rezydenta
(`ids.py`, ARM, `list_show`) równolegle z krokiem 2, a panel podłącza po nim. Krok 4 po kroku 2.

## Mapa plików

```text
anishift/services/mal/types.py, client.py                 MODIFY  english
anishift/services/catalog/arm.py                          MODIFY  myanimelist, obie strony
anishift/application/mal_list/{types,rules,store,service,commands}.py   MODIFY
anishift/application/mal_list/ids.py                      CREATE
anishift/application/automation.py, library.py            MODIFY  samo podanie faktów, numer w obrębie wpisu dla Biblioteki
anishift/cli/interactive/mal_list.py, mal_list_view.py    MODIFY
anishift/cli/interactive/mal_list_edit.py                 CREATE  zmiany, zaznaczanie, cofanie, formularz
anishift/cli/interactive/anime_view.py, anime_state.py    MODIFY  _spec ekranu LIST i mang
anishift/cli/interactive/anime.py                         MODIFY  wejście do odcinków wpisu z zaznaczeniem, E
anishift/cli/interactive/state.py, state_library.py, actions.py   MODIFY  podłączenie, E, opisy klawiszy
README.md, README.pl.md, config/README.md, AGENTS.md katalogów    MODIFY
```

## Zakazane

- Zmiana wyglądu albo zachowania innych zakładek poza `E`.
- Ukrycie, skrócenie albo dodanie informacji wobec W3 bez słowa właściciela.
- Znak ★, paski przy okładkach Listy, opisy, obsada.
- Nowa zależność, logika listy w `automation.py`, zmiana schematu `state.json`.
- Dane właściciela w kodzie, testach, zrzutach w repozytorium i logach.

## Zatrzymaj się, gdy

- wymagania nie da się spełnić bez zmiany innej zakładki;
- ARM nie zna pary dla większości pobranych tytułów (zmierz na początku kroku 3 na numerach z biblioteki, bez tytułów);
- `render_anime` nie mieści kolumn z W3 przy 120 kolumnach.

## Ryzyka

- **Zła zmiana na prawdziwej liście.** Testy na atrapie serwera MAL; prawdziwe konto dopiero w kroku 5, tytuł spoza listy.
- **Podwójny klawisz.** `C`, `D`, `S`, `F` i `T` znaczą co innego w innych zakładkach; test sprawdza, że każda zakładka
  odpowiada tylko na swoje.
- **Zderzenie z PR #200 i poprawką ustawień** w `settings.py`: dołączane przed krokiem 5.
