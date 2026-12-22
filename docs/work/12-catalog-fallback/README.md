# 12-catalog-fallback

AniShift działa dalej, gdy AniList nie odpowiada: subskrypcje, lista odcinków, znane wpisy i nazwy serii korzystają
z zapisanej ostatniej odpowiedzi AniList, a panel mówi, z kiedy są dane.

**Status:** decyzje D1–D6 przyjęte, plan sprawdzony z kodem i uproszczony 2026-12-22 (baseline `main` @ `bb03252a`),
kod gotowy na gałęzi `fix/anilist-outage`, czeka na przegląd innego modelu i checkpoint właściciela. Przeglądy w `reviews/` dotyczą pierwszej wersji planu z 2026-10-25.

Wniosek w jednym zdaniu: żaden darmowy serwis bez klucza nie zastępuje AniList (Jikan wyłączono 2026-10-01), więc
najprostsza skuteczna droga to lokalna kopia ostatnich odpowiedzi AniList używana tylko w czasie awarii.

## Kolejność czytania

| Plik | Zawartość |
|---|---|
| [dependency-map.md](dependency-map.md) | każde użycie AniList w kodzie, `anilist_id` w stanie, zachowanie przy awarii, dowód z logu 2026-10-21 |
| [research.md](research.md) | AniList, Jikan, MAL, Kitsu, ani.zip, arm, TVmaze, Shikimori, AnimeSchedule, AniDB, ANN, mapowania ID; tabela i źródła |
| [specification.md](specification.md) | wymagania W1–W13, zakazy, zakres, warunki sukcesu, decyzje D1–D6 z rekomendacją |
| [plan.md](plan.md) | design, pliki, kontrakty, fazy, testy, komendy dowodu, branch i commity |
| [reviews/round-1.md](reviews/round-1.md) | FAIL: kolejność węzłów grafu, przegląd migracji na kopii — naniesione |
| [reviews/round-2.md](reviews/round-2.md) | PASS WITH FINDINGS: drobne poprawki naniesione |

## Powiązane workstreamy

- [18-library-titles-covers](../18-library-titles-covers/README.md) i
  [19-tvmaze-episode-titles](../19-tvmaze-episode-titles/README.md) dołożyły `library_graph`, okładki i tytuły TVmaze
  do tych samych plików.
- [08-acquisition/research](../08-acquisition/research/anime-api-report.md): wcześniejsze badanie API z 2026-09-22.
