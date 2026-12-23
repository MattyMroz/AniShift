---
kind: plan
status: draft
baseline: ea732fe6
created: 2026-12-23
---

# Plan: sezony anime w AniShift

Wymagania: [specification.md](specification.md), części „Sezony” i „Zmiana wpisu”. Zgłoszenie:
[#161](https://github.com/MattyMroz/AniShift/issues/161). Lista ma osobny [plan](plan.md).

## Cel

Właściciel w zakładce Anime przegląda wszystkie anime jednego sezonu, ogląda okładkę i zwiastun, i bez opuszczania
tego widoku subskrybuje tytuł albo dodaje go do swojej Listy.

## Stan aktualny

- AniList oddaje cały sezon bez konta. Próba z 2026-12-23, prawdziwe API, `type: ANIME`, `isAdult: false`, po 50 tytułów:
  - zima 2027: 98 tytułów, 2 zapytania po około 0,3 s i 36 KB; zwiastun ma 91, studio 92, gatunki 95, pełną datę 93,
    datę następnego odcinka 88, numer MAL 88, okładkę wszystkie;
  - jesień 2026: 122 tytuły, 3 zapytania; zwiastun ma 97, numer MAL 115, datę następnego odcinka 46;
  - każdy zwiastun jest na YouTube, żaden tytuł się nie powtórzył, limit AniList to 30 zapytań na minutę.
- Klient AniList: `services/catalog/anilist.py` (`AniListCatalog`, `candidate_from_node`), awaria w `outage.py`. Polecenie
  `acquisition` rezydenta ma operacje `titles`, `franchise`, `offer`. Nazwa `season` jest już zajęta przez kontekst jednego
  tytułu.
- Zakładka Anime pokazuje kandydatów z wyszukiwarki i umie założyć z nich subskrypcję (`cli/interactive/anime.py`).

## Projekt

- `services/catalog/season.py`: zapytanie o sezon, stronicowanie i własny typ `SeasonTitle`: istniejący `TitleCandidate`
  oraz numer MAL, gatunki, studio, data następnego odcinka i identyfikator zwiastuna. `TitleCandidate` się nie zmienia, bo
  wyszukiwarka i subskrypcje tych pól nie potrzebują.
- Sezon to rok i pora roku. Sezon bieżący, poprzedni i następny liczy czysta funkcja z daty; styczeń zaczyna zimę tego
  samego roku, tak jak w AniList.
- Tytuł, który wychodzi drugi sezon, należy do sezonu startu. Tak zapisuje go AniList, więc nie ma osobnej reguły.
- Błąd którejkolwiek strony kończy odczyt błędem, bo niepełny sezon wyglądałby jak pełny. Danych nie ma na dysku;
  rezydent trzyma w pamięci ostatnie 4 sezony przez godzinę, żeby przełączanie w tę i z powrotem nie pytało AniList.
- Zwiastun to adres `https://www.youtube.com/watch?v=<id>`, zbudowany z identyfikatora sprawdzonego wzorcem 11 znaków.
  Innego serwisu ani gotowego adresu z odpowiedzi AniShift nie otwiera, bo adres przychodzi z zewnątrz.
- Rezydent dostaje operację `season_titles`. Odpowiedź ma około 100 KB, więc mieści się w jednej ramce.
- Panel: układ A przyjęty przez właściciela: lista z jedną dużą okładką, data, gatunki i studio.
  `‹` i `›` zmieniają sezon, `T` otwiera zwiastun, `S` subskrybuje, `L` dodaje do Listy jako Planowane, `Enter` otwiera
  odcinki jak w wyszukiwarce. Tytuł bez numeru MAL mówi, że nie da się go dodać do Listy.
- Domyślnie widać TV i krótkie TV; `F` przełącza na wszystkie formaty. Sortowanie: popularność, data startu, tytuł.

## Fazy

1. **Dane sezonu** (Sonnet): `season.py`, pamięć rezydenta, operacja `season_titles`, metoda `ResidentSession`. Nie dotyka
   panelu. Dowód: testy na odpowiedziach o kształcie z próby, w tym brak zwiastuna, studia, daty, formatu i numeru MAL,
   błąd drugiej strony, awaria AniList, zły identyfikator zwiastuna; test sieciowy domyślnie pomijany.
2. **Widok sezonu** (Sonnet): po scaleniu zakładki Lista, bo korzysta z jej tabeli, okładek i filtrów. **Właściciel ocenia
   wygląd w swoim terminalu.**
3. **Akcje** (Opus): subskrypcja i dodanie do Listy z widoku sezonu, kilka naraz po zaznaczeniu.

## Zakazane

- Konto AniList, opisy, obsada, zapis danych sezonu na dysku, nowa zależność.
- Logika sezonu w `automation.py`; zostaje tam tylko przekazanie operacji.
- Otwieranie przeglądarki bez naciśnięcia klawisza.

## Zatrzymaj się i zapytaj, gdy

- klawisz jest w zakładce Anime zajęty przez inną czynność;
- AniList odpowiada inaczej niż w próbie albo odmawia.

## Warunki końcowe

- [ ] Bieżący, poprzedni i następny sezon pokazują wszystkie tytuły AniList z okładką i datą.
- [ ] Zwiastun, subskrypcja i dodanie do Listy działają z widoku sezonu.
- [ ] Właściciel wybrał z niego anime na zimę 2027 bez otwierania strony z sezonami.
