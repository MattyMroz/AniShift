# Akcje panelu dla każdego stanu odcinka

Stan: zrobione w kodzie, czeka na ocenę właściciela w panelu. Zgłoszenie:
[#97](https://github.com/MattyMroz/AniShift/issues/97). Fakty z kodu sprzed zmiany (`main` @ `bb03252a`), z plikami i
liniami: [facts.md](facts.md).

## Cel

W każdym stanie odcinka właściciel może go usunąć albo ponowić, także kilka naraz, a pomyłkę cofnąć.

## Co działało przed zmianą

- `Del` w Przetwarzaniu anuluje trwające pobieranie i przetwarzanie, a w Bibliotece przenosi pliki do Kosza.
- `P` ponawia nieudany odcinek od razu.
- `Ctrl+Z` cofa ostatnie usunięcie plików.

## Luki i propozycje

1. **Są stany, w których odcinka nie da się usunąć:** jeszcze niewysłany do qBittorrenta, pobrany i czekający, z błędem
   pobierania oraz „do sprawdzenia”, na przykład bez napisów. Propozycja: `Del` działa w każdym z nich, bo dziś zostaje
   czekanie albo ręczne kasowanie pliku.
2. **Kilku odcinków nie da się anulować naraz.** Zaznaczanie jest tylko w Anime i Bibliotece. Propozycja: `Spacja` i `A` w
   Przetwarzaniu, potem jedno `Del` albo `P`, bo dziesięć zamówionych odcinków to dziś dziesięć naciśnięć.
3. **Anulowania nie da się cofnąć,** a `Ctrl+Z` przywraca wtedy wcześniejsze usunięcie plików, czyli co innego, niż
   właściciel chciał. Propozycja: `Ctrl+Z` cofa ostatnią czynność, także anulowanie, i zamawia ten odcinek ponownie.
4. **Anulowany odcinek z subskrypcji może sam pobrać się z innego wydania.** Propozycja: po anulowaniu czeka, aż właściciel
   naciśnie `P`, bo anulowanie znaczy „nie chcę”, a nie „weź inne”.
5. **`Spacja` w Subskrypcjach wstrzymuje subskrypcję bez słowa.** Propozycja: komunikat z tytułem i nowym stanem, bo łatwo
   zrobić to przypadkiem i przegapić odcinki.
6. **Panel odsyła do miejsca, w którym nic nie ma.** Przy niewysłanym odcinku zakładka Anime mówi „Del usuń w
   Przetwarzaniu”, a wiersza tam nie ma. Znika razem z punktem 1.

## Świadomie bez zmian

- Wstrzymywanie jednego przetwarzanego odcinka: wystarcza wstrzymanie wszystkich klawiszem `O`.
- Widok Kosza: wystarcza `Ctrl+Z` i systemowy Kosz.

## Odpowiedzi na niewiadome

- **Częściowe pliki po anulowaniu:** zostawały w `workspace/tmp/.acquisition/<operacja>/`. Ten folder należy tylko do
  jednej operacji, więc po anulowaniu przez właściciela jego pliki idą do Kosza. Pliki sprzed tej zmiany i z prób
  zamkniętych przez automat zostają na miejscu.
- **Zaplanowane ponowienie po usunięciu plików:** nie odtwarza ich i niczego nie zgłasza. W swoim terminie nie znajduje
  materiału, więc znika z wpisem w logu.

## Niezawodne usuwanie

11 grudnia o 23:47 przyjęto 27 usunięć na 71 plików, a do Kosza trafiło 37. Przyczyna: Windows po każdym zabranym pliku
zgłasza też zmianę samego folderu. Przy zestawie w podfolderze (nie wprost w `ready/`) program brał to za zmianę
wszystkich pozostałych plików i kończył po jednym pliku, bez wpisu w logu. Próba na prawdziwym obserwatorze folderu daje
ten sam obraz.

- Usuwanie przerywa tylko zmiana usuwanego zestawu. Panel mówi wtedy, ile plików zostało i dlaczego.
- Kosz i polecenia Del nie czekają już na siebie ani na pobieranie; naraz idą 4 zestawy zamiast 2. Pomiar na atrapie
  Kosza (20 zestawów po 3 pliki, 0,5 s na plik): 15,9 s przed zmianą, 8,1 s po niej.
- Plik otwarty w innym programie jest sprawdzany ponownie przez 7,5 s, zanim usuwanie stanie.
- Trzymane Del kończy się na ostatnim odcinku tytułu i nie przechodzi na następny tytuł.
- Odmowy i zatrzymane usunięcia zbierają się do pierwszego klawisza innego niż Del, więc późniejsze udane Del ich nie
  zasłania: „Usunięto 1 · Ctrl+Z cofnij · Nie usunięto 1 · <powód>”. Liczba obejmuje wszystkie, powód jest najczęstszy.
- Bez otwartego panelu o tym, co zostało na dysku, mówi jedno powiadomienie po końcu ostatniego usuwania. Pliki, które
  zostały po anulowanym pobieraniu, dają je zawsze, bo panel nie ma dla nich wiersza.

## Anulowanie w chwili zapisu odcinka

- Odcinek zapisany w całości, zanim doszło anulowanie, jest gotowy: zostaje wierszem, panel mówi „Odcinek był już
  gotowy · Del usunie jego pliki”, a Ctrl+Z odpowiada, że nie ma czego cofać.
- Odcinek zapisany w części trafia do Kosza razem z plikami pobierania. Plik, którego nie da się zabrać, ma wiersz
  „Zostało po anulowaniu”, działa na nim Del i automat nigdy go nie zaczyna.
- Ctrl+Z nie zamawia pobrań, które nie udały się przed tym Del, bo Del tylko zamknęło ich wiersz.
- Stare pobrania zamknięte anulowaniem nie mają wiersza. Na kopii stanu właściciela lista Przetwarzania jest taka sama
  przed zmianą i po niej.
