# Training context JSON – kontrakty v1 i v2

Kontrakt v2 (`schema_version` 2, plik `exports/training-context-v2.json`) jest domyślny w CLI.
Kontrakt v1 (`--context-version 1`, plik `exports/training-context.json`) nie zmienił się;
test porównuje go z syntetycznym plikiem `tests/fixtures/ai_export_v1_expected.json`.
Poniżej sekcja v2; sekcja v1 opisuje pozostałe pola wspólne.

## Kontrakt v2 – skrót

| Sekcja | Treść |
|---|---|
| period / budget | Zakres (1–30 dni) oraz `coverage.budget`: limit znaków i liczba przyciętych elementów |
| source_freshness | `activities` (ostatni sync), `wellness`, `zones`: `as_of`, `age_days` względem końca okna, status fresh/stale/missing |
| coverage | Jak w v1 (statusy syncu, okna regeneracji) plus budżet |
| athlete | Cel: typ, data, dni do wydarzenia, docelowy czas (bez nazwy wydarzenia); profil: tylko liczby (sesje/tydzień, liczba dni) |
| plans | Plany draft/active jako `p0001…` z typem celu i zakresami cykli (bez tytułów); `planned_weeks` tygodniowo od początku okna do końca okna + 28 dni (plany z przyszłości dozwolone) |
| activities | Jak w v1 plus `feedback`: RPE, nastrój, zmęczenie, ból (bez notatek); `status` recorded/not_entered |
| wellness_daily, weekly | Jak w v1 |
| training_history | Miesięczne podsumowanie aktywności sprzed okna (`deterministic_v1`, patrz niżej) |
| semantics | Jawne ograniczenia, w tym `free_text_included: false` i `stale_sources: export_fails` |

**Pseudonimy:** `a0001…` i `p0001…` są unikalne tylko w obrębie jednego pliku. Nie ma klucza
ani stałych ID między eksportami; referencja nie odpowiada ID Garmin ani ID planu.

**Freshness (progi od końca okna):** `activities` 2 dni (od `last_sync_end_date`), `wellness` 2 dni
(najnowsze pobranie), `zones` 30 dni (najnowszy snapshot stref). Źródło starsze niż próg powoduje
**błąd eksportu** i brak pliku. Źródło bez danych oznaczone jest `missing` i nie blokuje eksportu;
wartości nie są zastępowane zerami.

**Podsumowanie historii (tabela `training_summary`, migracja 7):** po każdym imporcie
(sync i `db import`) baza przelicza miesięczne wiersze z tabeli `activities`: liczba aktywności,
kategorie, sumy znanych czasu/dystansu/training load wraz z licznikami braków. Nie wymaga modelu.
Kolumna `method` pozwala później zapisać podsumowanie wygenerowane przez model obok
`deterministic_v1`, bez zmiany schematu. Eksport używa tylko pełnych miesięcy sprzed początku
okna, najwyżej 24 ostatnich (`HISTORY_MONTHS`); miesiąc na granicy okna nie jest dołączany.

**Budżet rozmiaru:** domyślnie 60000 znaków (`--max-chars`, zakres 5000–200000). Przycinanie w stałej
kolejności, aż plik się zmieści; każde usunięcie jest liczone w `coverage.budget.trimmed`:
1. `laps_older` – laps aktywności starszych niż 7 dni przed końcem okna (najstarsze najpierw);
2. `wellness_days` – źródła wellness dnia (najstarsze najpierw; dzień zostaje z `sources: []`);
3. `laps_recent` – laps pozostałych aktywności (najstarsze najpierw);
4. `planned_weeks` – tygodnie planu od najdalszej przyszłości;
5. `history_months` – miesiące historii, najstarsze najpierw.
Sesje, sumy aktywności, coverage, freshness i semantics nie są przycinane. Jeśli nadal nie mieści się
w limicie, eksport kończy się błędem zamiast cichego obcięcia.

**Wyłączone z v2:** GPS, współrzędne, nazwy aktywności i wydarzeń, tytuły planów, notatki (feedback
i opisy), ID Garmin i konta, tokeny, klucze API, godziny, surowe próbki, preferencje i ograniczenia
profilu (wolny tekst). Walidator `validate_context_v2` odrzuca nieznane klucze i złe typy.

**Uprawnienia i retencja:** jak w WEB-037 (600 w katalogu 700, nadpisywany przy kolejnym eksporcie,
bez HTTP i bez UI). Eksport v2 nie jest wywoływany przez synchronizację z panelu (nadal v1).

## Kontrakt v1 – pola wspólne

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
