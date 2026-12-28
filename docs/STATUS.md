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

Weryfikacja nowej wersji live: uruchomić dwukrotnie auth test (drugie powinno użyć
cache), następnie probe. Retry i 401 sprawdzono na symulacjach, nie wymuszamy
błędów na prawdziwym API. Kolejny etap: POC-09–12, pełna historia 30 dni.
