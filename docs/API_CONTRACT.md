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

FastAPI wystawia `/api/v1` i dokumentację OpenAPI pod `/api/docs`. Endpointy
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
- `POST /api/v1/sync` przyjmuje `days` (1–30) i opcjonalne `include_export`.
  Odpowiada identyfikatorem joba; `GET /api/v1/sync` zwraca etap, progress oraz
  oddzielny status aktywności, FIT, regeneracji, stref i opcjonalnego eksportu.
  Proces trzyma ten sam międzyprocesowy lock co CLI, więc refreshy nie nakładają
  się na siebie.
- `GET /api/v1/settings` pokazuje tylko stan konfiguracji; klucz Garmin nigdy
  nie trafia do odpowiedzi.
- `GET/PUT/DELETE /api/v1/goal` obsługuje rodzaj wydarzenia, nazwę, datę i
  czas docelowy. Ustawienie trafia do prywatnego `training-goal.json` z prawami
  `600`; osobiste dane nie są zaszyte w kodzie ani repozytorium.

Wersja lokalna akceptuje hosty loopback i odrzuca modyfikujące żądania z obcego
Origin. Nie konfiguruje CORS. Launcher `./garmin-hub serve` wiąże tylko
`127.0.0.1`; statyczny React jest serwowany z `frontend/dist` po `npm run build`.
