# Obserwacje z testu live (POC-03)

Źródło: diagnostyka schematów API. Dokumentacja nie zawiera wartości pomiarów,
identyfikatorów konta ani dat rzeczywistych aktywności.
Nie kopiujemy raportu ani danych konta do repozytorium.

Wszystkie 13 endpointów zwróciło HTTP 200: 12 z danymi i jeden pusty (workouts).
Wyniki są dowodem dostępności w tej próbce, nie gwarancją kompletności każdego
rekordu i każdego okresu. Liczba kluczy obiektu głównego nie jest liczbą
dni ani pomiarów.

| Resource | Kształt | Pola do dalszej implementacji |
|---|---|---|
| activity_types | tablica obiektów | key |
| activities | tablica obiektów | activityId, activityType.typeKey, startTimeGMT, startTimeLocal, distance, duration, elapsedDuration, movingDuration, averageHR, maxHR, averageSpeed, activityTrainingLoad, aerobicTrainingEffect, anaerobicTrainingEffect, hrTimeInZone_1–5, averageRunningCadenceInStepsPerMinute, avgStrideLength, avgGroundContactTime, avgVerticalOscillation, avgVerticalRatio, avgPower, normPower, vO2MaxValue |
| activity_detail | obiekt | activityTypeDTO, summaryDTO, metadataDTO; summaryDTO zawiera m.in. minHR i trainingEffect |
| activity_workouts | pusta tablica | kontrakt pól niepotwierdzony |
| activity_file | ZIP, 1 wpis .fit | oryginalny plik potwierdzony, zawartość FIT nieparsowana |
| heart_rate_zones | tablica obiektów | sport, trainingMethod, maxHeartRateUsed, restingHeartRateUsed, lactateThresholdHeartRateUsed, zone1Floor–zone5Floor |
| hrv_daily | obiekt hrvSummaries[] | calendarDate, lastNightAvg, lastNight5MinHigh, weeklyAvg, status, baseline.balancedLow, baseline.balancedUpper |
| vo2max | tablica obiektów | generic.calendarDate, generic.sport, generic.vo2MaxPreciseValue, generic.vo2MaxValue; cycling null w próbce |
| sleep | tablica obiektów | calendarDate, sleepTimeSeconds, deepSleepSeconds, lightSleepSeconds, remSleepSeconds, sleepScores.overall.value, sleepNeed, nextSleepNeed |
| body_battery | tablica obiektów | date, charged, drained, bodyBatteryValueDescriptorDTOList, bodyBatteryValuesArray |
| stress | tablica obiektów | calendarDate, values.overallStressLevel i czasy stresu |
| daily_summary | obiekt data[] | calendarDate, heartRate.restingValue, bodyBattery.latestValue/maxValue/minValue, stress.avgLevel, movement.steps.value |
| daily_heart_rate | obiekt | calendarDate, restingHeartRate, lastSevenDaysAvgRestingHeartRate, maxHeartRate, minHeartRate, heartRateValueDescriptors, heartRateValues |

## Wnioski dla POC-09+

- Listę aktywności i szczegóły mapować osobno: activityType vs activityTypeDTO,
  płaska lista vs summaryDTO.
- Próbka 5 aktywności nie dowodzi pełnej dostępności 30 dni. Potrzebna paginacja
  i sprawdzenie zakresu dat (POC-09).
- Dla HRV/daily_summary korzystać z tablic wewnątrz wrapperów; NULL jest brakiem,
  nie wartością 0.
- Strefy tętna wersjonować po dacie pobrania i sporcie. Nie przypisywać obecnych
  granic wstecz bez historycznych danych.
- Parsowanie FIT musi respektować scale/offset/unit i deskryptory; porównywać
  z Garmin Connect przed ustaleniem jednostek pól REST.
- Plik FIT może zawierać dane GPS: nie eksportować ich domyślnie.
- Nie potwierdzono Training Readiness ani czasu do regeneracji jako osobnych
  pól. Nie obiecujemy ich bez dalszej weryfikacji.
- Brak mapowania faktycznych wartości sportu z powodu raportu bez wartości.
  Rozróżnienie bieżni, outdoor i CrossFit wymaga następnego etapu.

## Zasady ingestu v0.1.2

- API listy: startDate/endDate (włącznie), start jako offset, limit 20,
  kontynuacja do pustej strony, nawet gdy strona jest krótka. Limit 200 stron;
  duplikaty, brak daty lokalnej, rekord poza oknem i brak postępu zostają
  oznaczone w raporcie jako niepełna synchronizacja.
- Activity ID: dodatni identyfikator liczbowy, walidowany przed zapisem i
  wstawieniem do ścieżki REST. Szczegóły muszą mieć zgodny identyfikator.
- FIT: ZIP zachowywany w oryginale, wyłącznie pasujące rekordy FIT są wyjmowane
  pod kontrolowanymi nazwami; limit liczby i rozmiaru wpisów, podstawowa
  weryfikacja nagłówka i suma SHA-256. Pełny parser rekordów FIT dopiero później.
- Klasyfikacja: jawny typeKey > zgodny tytuł aktywności / metadane GPS >
  running_unspecified albo other/unknown. HIIT/strength nie jest automatycznie CF.

## Lokalny dashboard v0.3

FastAPI wystawia `/api/v1`. Dokumentacja OpenAPI pod `/api/docs` jest wyłączona domyślnie
(`serve --dev-api-docs`); `GET /api/v1/settings` zwraca `api_docs_path: null`, gdy jest wyłączona.
Odpowiedzi API mają `Cache-Control: no-store` i nie mają nagłówków CORS. Endpointy
odczytowe używają wyłącznie lokalnego SQLite; dashboard nie pyta Garmin API
przy otwarciu widoku. Synchronizację rozpoczyna wyłącznie `POST /api/v1/sync`.

- `GET /api/v1/dashboard?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD` podaje
  aktywności, dystans i czas wyłącznie dla jednej sesji FIT, Training Load
  Garmin, podział kategorii, dzienne punkty trendu oraz świeżość danych.
  Zakres jest ograniczony do 366 dni. Sumy wskazują liczbę znanych i brakujących
  wartości; nie zamieniamy NULL na zero.
- `GET /api/v1/activities` przyjmuje `start_date`, `end_date`, `category`,
  `search`, `fit`, `sort`, `page` i `page_size`. Sortowanie kończy się stabilnym
  tie-breakerem po dacie i lokalnym activity ID.
- `GET /api/v1/activities/{id}` zwraca podsumowanie, sesje i okrążenia FIT,
  próbki HR/prędkości/kadencji oraz czasy stref raportowane przez Garmin.
  Wykres dostaje najwyżej 1200 próbek. Przerwy powyżej 10 sekund są jawnie
  oznaczone, a wiele sesji nie jest sklejane w jeden dystans lub czas.
- `POST /api/v1/sync` przyjmuje `days` (1–90, domyślnie 30) i opcjonalne `include_export`. Recovery i eksport pozostają na 1–30.
- `GET /api/v1/load?weeks=1..52&end_date=` zwraca tylko odczyt: okna rolling 7/28 dni, tygodnie pon–niedz i iloraz 7:28 (opisowy, z `ratio_status`). Brak wartości jest `null` z powodem, nie zerem.
- `GET /api/v1/running-efficiency?weeks=1..52&end_date=` zwraca tylko odczyt (WEB-023): `groups` dla `outdoor`, `treadmill`, `all` z tygodniami, medianami, `summary` i `trend` (`change_pct`, `reason`); `sessions` z `included` i `exclusion_reason` (np. `too_short_time`, `too_short_distance`, `missing_heart_rate`, `not_single_fit_session`, `unspecified_category`); jednostki: `speed_kmh`, `pace_s_per_km`, `efficiency` (m/min na 1 bpm). Brak wartości jest `null`.
- `GET /api/v1/aerobic-decoupling?weeks=1..52&end_date=` zwraca tylko odczyt (WEB-024): `groups` dla `outdoor`, `treadmill`, `all` z `summary` i tygodniami (`median_decoupling_pct`, `reason`); `sessions` z `first_half_efficiency`, `second_half_efficiency`, `decoupling_pct`, `included`, `exclusion_reason` (np. `too_short_time`, `sample_gap`, `insufficient_samples`, `no_samples`). Jednostka dekuplażu: %. Brak wartości jest `null`.
- `GET /api/v1/recovery/dashboard?days=1..30&end_date=` zwraca tylko odczyt z lokalnej bazy (WEB-025): `metrics` (źródło, pole, `known_days`, `missing_days`, `mean` z dni z wartością, `latest`, `latest_date`), `daily` z wartościami lub `null`, `vo2max_points` osobno per kanał sportu, `last_sync_utc`. Brak własnego wskaźnika gotowości.
  Odpowiada identyfikatorem joba; `GET /api/v1/sync` zwraca etap, progress oraz
  oddzielny status aktywności, FIT, regeneracji, stref i opcjonalnego eksportu.
  Proces trzyma ten sam międzyprocesowy lock co CLI, więc refreshy nie nakładają
  się na siebie.
- `GET /api/v1/settings` pokazuje tylko stan konfiguracji; klucz Garmin nigdy
  nie trafia do odpowiedzi.
- `GET/PUT/DELETE /api/v1/goal` obsługuje rodzaj wydarzenia, nazwę, datę i
  czas docelowy jako zgodny wstecz interfejs do celu głównego.
- `GET/PUT /api/v1/profile` zapisuje lokalną dostępność, preferowane pory,
  preferencje, ograniczenia i sporty uzupełniające.
- `GET/POST /api/v1/goals`, `PUT/DELETE /api/v1/goals/{id}` oraz
  `POST /api/v1/goals/{id}/primary` obsługują wiele celów, priorytet, dystans,
  czas docelowy, wybór celu głównego i archiwizację. Starszy `/goal` pozostaje
  zgodny wstecz; dotychczasowy cel jest importowany do nowych tabel przy
  pierwszym odczycie.
- `/api/v1/plans`, `/api/v1/plans/{id}/cycles` i `/api/v1/cycles/{id}` zapisują
  plany powiązane z celem oraz hierarchię makrocykl–faza–mezocykl–mikrocykl.
  Daty cyklu podrzędnego muszą mieścić się w cyklu nadrzędnym.
- `/api/v1/workouts` tworzy, edytuje, listuje i usuwa lokalne sesje biegania,
  CrossFitu, marszu, siłowe i odpoczynku. Kroki są walidowanym JSON-em z czasem
  albo dystansem, celem i jednostką oraz powtórzeniami. Dane nie są wysyłane do
  Garmin Connect.
- `GET /api/v1/calendar` zwraca plan i aktywności rzeczywiste. Dopasowanie
  automatyczne wymaga zgodności sportu i daty w tolerancji jednego dnia; wynik
  niejednoznaczny wymaga ręcznego wskazania przez `/api/v1/matches/{workout_id}`.
  Ręczne powiązanie można usunąć przez DELETE.
- `GET /api/v1/zones/profiles?sport=` zwraca ostatnią zaobserwowaną konfigurację
  stref dla każdego sportu (WEB-026): granice `z1_floor`–`z5_floor`, `captured_utc`
  (pierwsza synchronizacja tej konfiguracji), `first_seen_utc`, `last_seen_utc`,
  `observations`, `boundary_basis`, `valid_from` i `valid_to` (zawsze `null`).
- `GET /api/v1/zones/history?limit=1..200&sport=` zwraca najnowsze aktywności z
  czasami stref Garmin (`garmin_reported`), `zone_reference` (konfiguracja
  obowiązująca w chwili startu), `fit_estimate` z `coverage_pct`, `rest_vs_fit`
  z `difference_s`, `difference_pct_points` i `uncertainty` oraz `quality_flags`.
- `GET /api/v1/zones/compare?activity_id=&sport=` zwraca dwa osobne widoki:
  `what_if_current_snapshot` (jawne porównanie z bieżącą konfiguracją, źródło
  `fit_estimate_using_current_snapshot`) oraz `rest_vs_fit` (konfiguracja
  zaobserwowana w czasie aktywności). Nieznana aktywność daje 404.
- `GET /api/v1/zones/quality?start_date=&end_date=` zlicza flagi jakości,
  powody braku wartości i stany konfiguracji w zakresie dat (domyślnie 30 dni).

Zasady kontraktu stref: brak wartości to `null` z polem `reason` (np.
`before_first_zone_sync`, `no_zone_snapshot`, `change_window_between_syncs`,
`after_last_zone_sync`, `zone_reference_unknown`, `no_fit_session`,
`no_fit_samples`, `garmin_zone_values_missing`), nigdy `0`. Pole `source`
wskazuje `garmin_rest_reported`, `fit_estimate_using_observed_snapshot` albo
`fit_estimate_using_current_snapshot`. Flagi jakości (`zone_sum_exceeds_active_time`,
`possible_milliseconds`, `negative_zone_time`, `zone_time_not_numeric`,
`floor_out_of_range`, `floors_not_increasing`) opisują problem, ale nie zmieniają
wartości. Tolerancja sumy stref wobec czasu aktywnego to max(5 s, 1 %).

Ograniczenia historii stref:
- Garmin zwraca tylko bieżącą konfigurację, więc historyczne granice są znane
  wyłącznie jako obserwacje między własnymi synchronizacjami. Pole
  `boundary_basis` przyjmuje `unproven` albo `observed_between_syncs`; wartość
  `proven` nie jest używana. `valid_from` i `valid_to` są zawsze `null`.
- Data `captured_utc` oznacza, kiedy konfiguracja została zobaczona, nie od kiedy
  obowiązywała.
- Aktywność przed pierwszą synchronizacją dostaje `none`; aktywność w oknie
  zmiany między synchronizacjami albo po ostatniej synchronizacji dostaje
  `unknown`. Bieżąca konfiguracja nie jest przypisywana wstecz.
- Mapowanie kategorii na sport strefowy (bieg → `RUNNING`, spacer → `WALKING`,
  pozostałe → `DEFAULT`) jest przybliżeniem; Garmin go nie publikuje.
- Szacunek FIT używa progu 10 s przerwy między próbkami, jak w istniejącym kodzie.
  `coverage_pct` poniżej 100 podnosi niepewność wyniku.
- Czasy stref Garmin są raportowane przez Garmin; ich algorytmu nie weryfikujemy.
  Założenie, że są w sekundach, czeka na porównanie na żywych danych.

- `GET/PUT/DELETE /api/v1/activities/{id}/feedback` przechowuje RPE,
  samopoczucie, zmęczenie, ból i notatkę pod lokalnym ID aktywności. Dzięki temu
  aktywności z jednego dnia zachowują oddzielne wpisy.

Profil, cele, plany, periodyzacja, treningi, dopasowania i feedback są w
SQLite (schemat v6), więc pozostają po restarcie i kopii zapasowej. Widoki nie
wykonują automatycznej synchronizacji Garmin.

Wersja lokalna akceptuje hosty loopback i odrzuca modyfikujące żądania z obcego
Origin. Nie konfiguruje CORS. Launcher `./garmin-hub serve` wiąże tylko
`127.0.0.1`; statyczny React jest serwowany z `frontend/dist` po `npm run build`.
