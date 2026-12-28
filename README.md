# Garmin Training Data Hub v0.1.1 – POC-01–08

Lokalny projekt integracji danych treningowych Garmin Connect.
Stack docelowy: Python 3.12+, SQLite, WSL2. Obecna wersja to klient REST
i diagnostyka, nie pełna synchronizacja. Pierwsze wywołania API zostały zweryfikowane; zmiany POC-05–08 przetestowano
lokalnie z symulowanym transportem.

## Aktualizacja w WSL2

Rozpakuj ZIP do nowego katalogu w systemie plików WSL (np. pod ~/projects).
Nie musisz konfigurować klucza ponownie. Poprzedni klucz pozostaje w katalogu
użytkownika. Nie nadpisuj niezatwierdzonych lokalnych zmian w istniejącym repo.

```bash
python3 --version
cd ~/projects/garmin-training-data-hub
chmod +x garmin-hub
./garmin-hub --version
```

Wymagany jest Python 3.12+. W tej wersji nie potrzebujesz bibliotek z PyPI.
Opcjonalnie w aktywnym venv: `python3 -m pip install -e .`.

## POC-01: klucz API (tylko gdy nie został jeszcze ustawiony)

1. Otwórz https://connect.garmin.com/app/settings/personalApiToken.
2. Zaloguj się, wybierz Create Key, zaakceptuj warunki, ustaw ważność.
3. Zapisz klucz w menedżerze haseł. Garmin pokazuje go tylko raz.
4. Uruchom `./garmin-hub configure` i wklej klucz do niewidocznego promptu.

Klucz zostaje lokalnie w ~/.config/garmin-training-data-hub/.env (600).
Zmienna GARMIN_API_KEY, jeśli ustawiona, ma pierwszeństwo. Rotacja:
`./garmin-hub configure --replace`. Usuń/revoke stary klucz w Garmin Connect.
Nie udostępniaj klucza, tokena, pliku .env, cache ani danych FIT.

## POC-02 i POC-06: autoryzacja i cache

```bash
./garmin-hub auth test
./garmin-hub auth test
```

Pierwszy test powinien wskazać nową autoryzację (jeśli nie ma ważnego cache),
drugi – cache lokalny. Oba powinny potwierdzić activity_types HTTP 200.
Wymuszenie odnowienia: `./garmin-hub auth test --force-refresh`.
Usunięcie tylko lokalnego tokena: `./garmin-hub auth clear-cache`
(nie unieważnia tokena po stronie Garmin ani nie usuwa klucza API).

Cache: ~/.cache/garmin-training-data-hub/access-token.json (600).
Katalog 700, atomic write, blokada plikowa podczas wymiany tokena, odrzucanie
symlinków i zbyt szerokich praw do plików. Powiązanie cache z odciskiem klucza
i hostem, nie z plaintext klucza. Cache przechowuje token w postaci jawnej
chronionej uprawnieniami systemu; nie jest to szyfrowany magazyn sekretów.
Token automatycznie wymieniany 5 minut przed exp lub po 401 (jeden replay).
JWT exp służy wyłącznie do planowania odnowienia; autentyczność weryfikuje Garmin.

## POC-03: diagnostyka rzeczywistych odpowiedzi

```bash
./garmin-hub probe --days 30 --include-fit
```

- historia z 30 dni, limit 5 rekordów (próbka, nie pełne pobranie),
- szczegóły i powiązane workouty jednej znalezionej aktywności,
- pobranie jednego oryginalnego pliku ZIP/FIT bez ekstrakcji i zapisu,
- strefy tętna i do 7 dni HRV, VO2max, snu, Body Battery, stresu i podsumowań.

Domyślny raport: reports/probe-report.json (600). Tylko nazwy i typy pól,
liczebności na poziomie głównym i statusy endpointów. Przejrzyj go przed
udostępnieniem – nietypowe nazwy pól mogą zawierać dane specyficzne dla konta.
Na etapie POC-03 uzyskano 13/13 HTTP 200. Dokumentacja obserwacji:
docs/API_CONTRACT.md. Nie udostępniaj plików .env, cache, FIT ani pełnych logów.

## POC-05–07: klient REST i polityka błędów

| Zasada | Zachowanie |
|---|---|
| TLS | HTTPS, standardowa weryfikacja certyfikatu, brak przekierowań |
| Timeout | 25 s na operacje sieciowe (nie globalny deadline) |
| Limity | limit odpowiedzi 25 MiB, minimum 250 ms pomiędzy startami zapytań |
| Retry | 3 próby łącznie dla 408, 429, 500, 502, 503, 504 oraz błędu sieci |
| Backoff | wykładniczy, jitter do 1 s, opóźnienie backoff maks. 8 s |
| Retry-After | sekundy lub HTTP-date; czeka co najmniej tyle, ile wskazuje serwer; przy >30 s kończy próbę bez ponawiania |
| 401 | jedna wymiana tokena i ponowne GET; brak nieskończonej pętli |
| 403/404 | bez ponawiania |
| Błąd TLS | bez ponawiania |

Diagnostyka zatrzymuje dalsze żądania po wyczerpaniu prób dla 429/401/błędu
sieci/TLS; inne błędy zasobów raportuje i kontynuuje.
Limit 250 ms to konserwatywne ustawienie klienta, a nie deklaracja limitu Garmin.
Mechanizm ogranicza lokalny proces, nie jest rozproszonym rate limiterem.
Kod wyjścia 2: błąd któregoś endpointu (raport częściowy zachowany).
Kod 1: błąd autoryzacji lub konfiguracji.

## POC-08: logi

```bash
tail -n 25 ~/.local/state/garmin-training-data-hub/client.log
```

Log 600, katalog 700; rotacja do 256 KiB i 2 kopii. Wpisy obejmują UTC,
stały alias zasobu, metodę, kod HTTP, numer próby i czas retry.
Nie logujemy URL-i z identyfikatorami, parametrów zapytań, nagłówków,
tokenów, kluczy ani treści odpowiedzi. Cache i logi nie są w repozytorium.

## Repozytorium i testy

Archiwum zawiera pełny szkielet bez historii .git. Jeśli nie masz repozytorium:

```bash
git init -b main
git add .
git status --short
git commit -m "POC-01-08: Garmin Personal API client"
```

Nie publikuj danych. Ignorowane są .env, data/, reports/, token cache,
logi, FIT, SQLite, venv i cache Pythona.

```bash
python3 -m unittest discover -s tests -v
```

Wszystkie testy są offline. Opcjonalnie: `python3 -m pytest` po instalacji pytest.

## Granice tego etapu

SQLite, pełna paginacja 30 dni, magazyn FIT, synchronizacja przyrostowa, analityka
i MCP pozostają poza tym etapem. Nie wymuszamy 401/429 na prawdziwym API;
te scenariusze sprawdzamy w testach z symulowanymi odpowiedziami.

## Dokumentacja źródłowa

- https://developer.garmin.com/gc-developer-program/personal/personal-api/
- https://developer.garmin.com/gc-developer-program/personal/personal-faq/
- https://developer.garmin.com/gc-developer-program/personal/swagger-docs/
- https://github.com/garmin/connect-personal-api-python
