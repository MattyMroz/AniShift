# 20 — granice stylów po tłumaczeniu

Zgłoszenie: [#34](https://github.com/MattyMroz/AniShift/issues/34). Etap 3 masterplanu [10-quality](../10-quality/masterplan.md).

**Status:** kod gotowy na gałęzi `fix/style-boundaries`, czeka na ocenę właściciela na obrazach. Zachowanie prawdziwego modelu na nowych znacznikach nie jest sprawdzone.

## W skrócie

- Miejsce, w którym między wierszami źródła zmienia się styl (drugi mówca, treść pod tytułem, imię pod rolą), idzie do modelu jako znacznik `<sN>`, tak jak wcześniej wyróżnione słowo w środku wiersza.
- To samo dotyczy wyróżnienia od pierwszego słowa linii oraz `<i>` w SRT.
- Gdy model zgubi albo pomyli znaczniki, styl trafia na miejsce wyliczone z długości tekstu, a podsumowanie układu w logu liczy takie linie z podziałem na powody.

## Pliki

- [specification.md](specification.md): stan przed zmianą, wymagania W1–W12, przypadki brzegowe, wybrana droga i sposób sprawdzenia.
- [evidence.md](evidence.md): skąd są liczby i jak je powtórzyć.
- [parts.md](parts.md): szyldy z wielu części, każda tłumaczona i układana osobno.
