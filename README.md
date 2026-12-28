# Garmin Training Data Hub v0.1 – etap POC-01–POC-04

Prywatny, lokalny projekt przygotowań do półmaratonu 19.06.2027, cel <1:55.
Stack docelowy: Python 3.12+, SQLite, WSL2. Ta wersja to **diagnostyka API**, nie pełna synchronizacja.

## 1. Przygotowanie WSL2

Rozpakuj ZIP w systemie plików WSL (np. w ~/projects), nie w repozytorium zdalnym ani w publicznym katalogu. Z terminala WSL:

```bash
python3 --version
cd ~/projects/garmin-training-data-hub
chmod +x garmin-hub
./garmin-hub --help
```

Wymagany jest Python 3.12 lub nowszy. Na Ubuntu 24.04 domyślny Python to 3.12.
Jeśli go brakuje, w tej dystrybucji można użyć `sudo apt update && sudo apt install python3`.
W innej dystrybucji sprawdź właściwy pakiet przed instalacją.

W tej wersji nie potrzebujesz żadnych bibliotek z PyPI. Opcjonalnie można zainstalować projekt w aktywnym venv przez `python3 -m pip install -e .`, co udostępni polecenie `garmin-hub` bez ./.

## 2. POC-01: klucz API

1. Otwórz https://connect.garmin.com/app/settings/personalApiToken w zwykłej przeglądarce.
2. Zaloguj się na swoje konto, wybierz Create Key, zaakceptuj warunki, ustaw ważność.
3. Zapisz klucz w menedżerze haseł. Garmin pokazuje go tylko raz.
4. Uruchom:

```bash
./garmin-hub configure
```

Wklej klucz do niewidocznego promptu terminala. Nie wklejaj go do polecenia,
chatu, pliku w repozytorium, logu ani zrzutu ekranu.

Klucz zostaje lokalnie w ~/.config/garmin-training-data-hub/.env (uprawnienia 600).
Zmienna środowiskowa GARMIN_API_KEY, jeśli ustawiona, ma pierwszeństwo.
Rotacja: `./garmin-hub configure --replace`. Usuń/revoke stary klucz w Garmin Connect.
Token pozostaje w pamięci procesu, nie jest zapisywany na dysku.

## 3. POC-02: test konta

```bash
./garmin-hub auth test
```

Oczekiwany rezultat:
- OK: Garmin zwrócił access token.
- OK: Bearer token działa – activity_types HTTP 200.

Każde uruchomienie pobiera nowy token. Docelowy cache, automatyczne odnawianie
i retry zostaną zaimplementowane w POC-05–08.

## 4. POC-03: sprawdzenie kontraktów rzeczywistych odpowiedzi

```bash
./garmin-hub probe --days 30 --include-fit
```

To polecenie:
- odpytuje historię z 30 dni (limit **5** rekordów; to próbka, nie pełne pobranie),
- sprawdza szczegóły i powiązane workouty jednej znalezionej aktywności,
- testuje pobranie jednego oryginalnego pliku ZIP/FIT bez ekstrakcji i zapisu,
- sprawdza strefy tętna oraz próbkę do 7 dni HRV, VO2max, snu, Body Battery, stresu i podsumowań dziennych,
- zapisuje wyłącznie nazwy pól, typy, liczebność na poziomie głównym i statusy endpointów.

Domyślny raport: reports/probe-report.json (0600).
Nie zawiera wartości pomiarów, surowych danych, współrzędnych GPS, ID aktywności,
kluczy, tokenów ani nazw plików FIT. Dynamiczne klucze w strukturze JSON są
częściowo uogólniane; przejrzyj raport przed udostępnieniem, bo nietypowe nazwy
pól mogą zawierać dane specyficzne dla konta. Nie udostępniaj plików .env ani FIT.

Prześlij do projektu **tylko reports/probe-report.json**, abyśmy mogli
potwierdzić POC-03 i dostosować model danych dla następnych zadań.

Bez testu pliku: `./garmin-hub probe --days 30`.
HTTP 401, 429 lub błąd sieci zatrzymuje dalsze zapytania. Nie ma ponawiania
automatycznego. HTTP 403/404 pojedynczego endpointu jest raportowany, a reszta
diagnostyki jest kontynuowana. W razie pustej historii details/workouts/FIT będą
pominięte. Status 'empty' oznacza brak danych, nie brak dostępu.
Kod wyjścia 2 oznacza co najmniej jeden błąd endpointu; częściowy raport nadal
jest zapisywany. Kod 1 oznacza błąd autoryzacji lub konfiguracji.

## 5. POC-04: repozytorium

Archiwum zawiera gotowy szkielet repozytorium bez historii .git. Po rozpakowaniu:

```bash
git init -b main
git add .
git status --short
git commit -m "POC-01–04: Garmin Personal API diagnostics"
```

Sprawdź git status przed commitem. Ignorowane są m.in. .env, data/, reports/,
pliki FIT i SQLite, cache Pythona oraz venv. Nie publikuj raportów ani danych.

```
garmin-training-data-hub/
  garmin_hub/
    __init__.py
    __main__.py
    api.py       # minimalny klient REST i wymiana klucza na token
    config.py    # bezpieczna konfiguracja
    probe.py     # diagnostyka schematów odpowiedzi
    cli.py       # configure / auth test / probe
  tests/test_poc.py
  docs/STATUS.md
  .env.example
  .gitignore
  garmin-hub
  pyproject.toml
  README.md
```

## 6. Testy

```bash
python3 -m unittest discover -s tests -v
```

Testy działają bez konta Garmin i sieci (mock transport).
Opcjonalnie po instalacji pytest: `python3 -m pytest`.

## Granice tego etapu

Bez prawdziwego klucza i dostępu do Twojego konta nie potwierdziliśmy żadnego
rzeczywistego wywołania. Publiczna dokumentacja i oficjalny kod przykładowy
potwierdzają ścieżki, nagłówki i podstawowe parametry; rzeczywiste odpowiedzi
mogą zależeć od konta, urządzenia oraz bieżącej wersji API.
SQLite, pełna paginacja 30 dni, zapisywanie FIT, synchronizacja przyrostowa,
analityka, cache tokenów, retry i MCP są poza tym etapem.

## Dokumentacja źródłowa

- https://developer.garmin.com/gc-developer-program/personal/personal-api/
- https://developer.garmin.com/gc-developer-program/personal/personal-faq/
- https://developer.garmin.com/gc-developer-program/personal/swagger-docs/
- https://github.com/garmin/connect-personal-api-python (oficjalny klient referencyjny)
