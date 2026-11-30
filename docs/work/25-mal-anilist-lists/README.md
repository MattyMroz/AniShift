# 25-mal-anilist-lists

Listy MyAnimeList i AniList w AniShift: konta w Ustawieniach, zakładka Lista w stylu listy MAL, synchronizacja obu
serwisów, oznaczanie obejrzanych z Biblioteki, spis sezonu i szczegóły tytułu w zakładce Anime. Anime, manga i
manhwa. Zgłoszenia: [#160](https://github.com/MattyMroz/AniShift/issues/160),
[#161](https://github.com/MattyMroz/AniShift/issues/161).

Status: **niezaczęte**. Specyfikacja i plan czekają na decyzje właściciela D-01–D-09 i na próbę na prawdziwych
serwisach (etap 0 planu). Baseline: `origin/main` @ `70e90d31`.

| Plik | Zawartość |
|---|---|
| [specification.md](specification.md) | cel, model danych, wymagania W-1–W-51, inwarianty, zakazy, warunki sukcesu, decyzje właściciela D-01–D-09 z rekomendacjami, ustalenia techniczne T-1–T-4 |
| [research/api-and-sync.md](research/api-and-sync.md) | API MAL v2 i AniList, regulaminy, Jikan, mapowanie identyfikatorów, istniejące narzędzia, warianty architektury, ryzyka, niewiadome do próby |
| [plan.md](plan.md) | moduły i pliki, kontrakty IPC, algorytm synchronizacji, etapy 0–6 z bramkami i checkpointami właściciela |
| [reviews/round-1.md](reviews/round-1.md) | niezależny przegląd krytyczny specyfikacji i planu, z rozstrzygnięciem każdego znaleziska |

Następny krok: decyzje D-01, D-02 i D-03 z właścicielem, potem etap 0.
