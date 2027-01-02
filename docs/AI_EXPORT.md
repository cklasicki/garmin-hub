# Training context JSON – kontrakt v1

Plik prywatny, generowany offline z SQLite. Polecenie export validate
sprawdza ścisły schemat (typy, dozwolone pola i słowniki, daty zakresu,
unikalne syntetyczne referencje oraz pełny kalendarz wellness).
Walidator nie jest dowodem poprawności fizjologicznej danych źródłowych.

| Sekcja | Treść |
|---|---|
| schema_version / hub_version | Wersja kontraktu i producenta |
| period | Zakres dat, włącznie, 1–30 dni |
| coverage | Ostatnie okno aktywności, status importu, rekordy bez daty, status okien regeneracji |
| latest_zone_profiles | Ostatnio pobrane granice BPM wg sportu, dzień pobrania UTC; nie historia |
| activities | Syntetyczny ref, lokalna data/kategoria, stan FIT, Garmin load/effects, czasy stref, sesje i okrążenia |
| wellness_daily | Każdy dzień, lista rzeczywiście dostępnych źródeł z datą pobrania UTC |
| weekly | Grupy all/running/kategorie wg pon–niedz, klamrowane do zakresu |
| trends | Okna docelowe 7/30 dni, rzeczywisty zakres, grupy treningów, średnie/ostatnie wartości wellness |
| semantics | Jawne ograniczenia interpretacji |

Jednostki: m, s, bpm, m/s, W, mm, ms i procent zgodnie z nazwami pól;
kadencja FIT cykle/min, tempo sekundy/km na podstawie timer time.
Czasy stref REST są mapowane jako sekundy, ale jednostki nie zostały
ostatecznie zweryfikowane live; nie znamy historycznych granic stref.
Porównanie czasu stref z timer jest wyłącznie wskaźnikiem pokrycia.
Body Battery, Training Load, VO2max, HRV status i Sleep Score są raportami
Garmin, nie autorskim wynikiem gotowości. Brak danych to null lub brak
źródła na dany dzień. Sumy i średnie znanych wartości mają liczniki
pokrycia, nie zastępują braków zerami. Wielosesyjne aktywności mają
osobne sesje; ich czas i dystans nie są agregowane jako jedna sesja.

Eksport nie zawiera pliku FIT, GPS, nazw aktywności, ID Garmin, dokładnych
godzin, surowych próbek, danych konta, tokenów ani wolnego tekstu z Garmin.
Ref a0001... jest lokalny dla danego pliku, zmienia się ze zmianą zakresu,
nie służy do identyfikowania aktywności w API. Dane pomiarowe i daty nadal są
wrażliwe, więc użytkownik decyduje osobno o ich udostępnieniu.

Odtworzenie projekcji aktywności: db import, następnie fit import.
Dane wellness i snapshoty stref są przechowywane w SQLite; zachowaj prywatną
kopię bazy (po zamknięciu procesów). Nie każdą historyczną konfigurację
można odzyskać z API. Eksport AI nie jest backupem SQLite.

## Retencja i udostępnianie (WEB-037)

- Plik `exports/training-context.json` jest zapisywany z uprawnieniami 600 w katalogu 700 i
  nadpisywany przy kolejnym `export chatgpt`. Nie jest usuwany automatycznie; usuń go ręcznie,
  gdy nie jest już potrzebny.
- Eksport nie jest wysyłany automatycznie do żadnej usługi. Nie ma endpointu HTTP do pobrania
  pliku, a panel nie wystawia CORS.
- Testy (`tests/test_ai_export.py`) wstrzykują sentinele do nazw, notatek, urządzeń, danych konta,
  współrzędnych i tokena i sprawdzają, że żaden z nich nie trafia do pliku. Walidator odrzuca
  dodatkowe klucze (np. `latitude`, `deviceId`).
