# Status POC-01–08 (v0.1.1)

| Zadanie | Status | Kryterium zamknięcia |
|---|---|---|
| POC-01 | Potwierdzone | Personal API Key skonfigurowany lokalnie; autoryzacja potwierdzona. |
| POC-02 | Potwierdzone live | Raport wykazał HTTP 200. |
| POC-03 | Potwierdzone live | 13/13 endpointów HTTP 200, 12 z danymi, workouts puste, ZIP z 1 FIT. |
| POC-04 | Gotowe | Repozytorium, README, testy, pliki konfiguracyjne. |
| POC-05 | Kod gotowy | Klient REST z walidacją błędów, limitem odpowiedzi i bezpiecznym transportem. |
| POC-06 | Kod gotowy | Cache JWT 600, blokada procesu, wygaśnięcie z exp, odnowienie 5 minut przed wygaśnięciem i pojedynczy replay dla 401. |
| POC-07 | Kod gotowy | Timeout, minimum 250 ms między startami zapytań, backoff, jitter, Retry-After, maks. 3 próby. |
| POC-08 | Kod gotowy | Klucz poza repozytorium, prywatny cache i rotowane logi bez ścieżek z ID lub danych odpowiedzi. |
| WEB-037 | Kod gotowy | Host/Origin z portem, brak testserver w produkcji, nagłówki i CSP, Swagger wyłączony domyślnie, testy sekretów i eksportu, higiena repozytorium, audyt zależności w CI, sekcja retencji w README (#44). |

Weryfikacja nowej wersji live: uruchomić dwukrotnie auth test (drugie powinno użyć
cache), następnie probe. Retry i 401 sprawdzono na symulacjach, nie wymuszamy
błędów na prawdziwym API. Kolejny etap: POC-09–12, pełna historia 30 dni.

## POC-09–12 (v0.1.2)

| Zadanie | Status | Kryterium zamknięcia |
|---|---|---|
| POC-09 | Kod gotowy – test live oczekuje | Pełna historia ostatnich 30 dni z paginacją do pustej strony, raport kompletności. |
| POC-10 | Kod gotowy – test live oczekuje | Zapis szczegółów aktywności po walidacji ID, raport brakujących szczegółów. |
| POC-11 | Kod gotowy – test live oczekuje | ZIP/FIT zapisany poza Git, kontrolowana ekstrakcja, SHA-256, cache plików. |
| POC-12 | Kod gotowy – test live oczekuje | Klasyfikacja running_outdoor, running_treadmill, crossfit, running_unspecified i pozostałe. |

Akceptacja: lokalny `./garmin-hub sync --days 30`, następnie powtórzenie
dla potwierdzenia cache FIT oraz sprawdzenie raportu zbiorczego.
Kolejny etap: POC-13–16 – pobieranie danych regeneracyjnych.

## v0.1.3 – korekta POC-12

- Nazwa CrossFit rozpoznawana dla typu indoor_cardio, niezależnie od klucza typu bazowego.
- Osobne kategorie walking i cardio.
- Reclassify offline oraz prywatne reguły i ręczne nadpisania stosowane przy sync.
- Oczekuje na test akceptacyjny po aktualizacji lokalnego indeksu.
