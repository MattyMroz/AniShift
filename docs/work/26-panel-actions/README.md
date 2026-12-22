# Akcje panelu dla każdego stanu odcinka

Stan: propozycja, czeka na właściciela. Zgłoszenie: [#97](https://github.com/MattyMroz/AniShift/issues/97). Fakty z kodu
`main` @ `bb03252a`, z plikami i liniami: [facts.md](facts.md).

## Cel

W każdym stanie odcinka właściciel może go usunąć albo ponowić, także kilka naraz, a pomyłkę cofnąć.

## Co działa dziś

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

## Do sprawdzenia przed kodem

- Czy po anulowaniu pobierania zostają na dysku częściowe pliki.
- Co robi zaplanowane ponowienie, gdy właściciel usunie pliki odcinka.
