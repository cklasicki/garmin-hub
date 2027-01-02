# Development: lokalny panel WWW

## Wymagania

- WSL2 z Pythonem 3.12 lub nowszym
- Node.js 24 LTS i npm

## Pierwsze uruchomienie

W katalogu repozytorium:

```bash
source ~/.venvs/garmin-hub-py312/bin/activate
python -m pip install -e '.[dev,fit,web]'
./garmin-hub db import
cd frontend
npm ci
npm run build
cd ..
./garmin-hub serve
```

Panel jest pod `http://127.0.0.1:8000`. Swagger/OpenAPI pod `/api/docs` jest
wyłączony domyślnie; włącz go tylko lokalnie flagą `--dev-api-docs`.
Serwer nasłuchuje wyłącznie na loopback. Nie uruchamiaj go z `--host 0.0.0.0`.

## Tryb developerski React

Po zbudowaniu panelu możesz zmieniać UI przez Vite. Uruchom backend w jednym
terminalu:

```bash
./garmin-hub serve
```

W drugim:

```bash
cd frontend
npm run dev
```

Vite przekazuje `/api` do backendu na `127.0.0.1:8000`. W przeglądarce użyj
adresu wyświetlonego przez Vite. Serwer odrzuca hosty spoza localhost oraz
żądania modyfikujące dane z obcego Origin.

## API dashboardu

- `GET /api/v1/dashboard` zwraca KPI, dzienny trend, podział kategorii i
  informacje o świeżości. Zakres domyślny to 30 dni, maksymalny to 366 dni.
- `GET /api/v1/activities` obsługuje daty, kategorię, wyszukiwanie po nazwie,
  dostępność FIT, sortowanie i paginację.
- `GET /api/v1/activities/{id}` zwraca dane aktywności, sesje, okrążenia,
  strefy Garmin i maksymalnie 1200 próbek wykresu. Przerwy ponad 10 sekund są
  oznaczone; UI nie łączy linii przez przerwę.
- `POST /api/v1/sync` rozpoczyna ręczny refresh, a `GET /api/v1/sync` podaje
  postęp i status każdego źródła. Refresh obejmuje do 30 dni aktywności, FIT,
  regenerację i aktualny snapshot stref. Eksport kontekstu jest opcjonalny.
- `GET /api/v1/settings` pokazuje stan konfiguracji bez ujawniania klucza.
- `GET/PUT/DELETE /api/v1/goal` odczytuje i zmienia cel wydarzenia. Cel jest
  zgodnym wstecz interfejsem do celu głównego przechowywanego w SQLite.
- `/api/v1/profile`, `/api/v1/goals`, `/api/v1/plans`, `/api/v1/workouts` i
  `/api/v1/calendar` obsługują lokalny profil zawodnika, wiele celów,
  periodyzację i ustrukturyzowany plan sesji. Możesz planować bieganie,
  CrossFit, marsz, trening siłowy i odpoczynek.
- `GET/PUT/DELETE /api/v1/activities/{id}/feedback` zapisuje odczucie treningu
  osobno dla każdej aktywności. `/api/v1/matches` pokazuje dopasowanie planu do
  aktywności; niejednoznaczne wpisy trzeba połączyć ręcznie.

Nowe dane planowania są przechowywane w SQLite v5. Stary endpoint `/goal` nadal
działa, a zapisany wcześniej cel zostaje zaimportowany do listy celów. Planowane
treningi pozostają lokalne — integracja wysyłająca je do Garmin Connect nie jest
dostępna w tym wydaniu.

Dashboard czyta istniejącą bazę SQLite. Brak lub wiele sesji FIT pozostaje
jawne i nie jest sumowane do jednej metryki. `NULL` nie jest prezentowany jako
zero. Synchronizacja z Garmin jest zawsze uruchamiana przez użytkownika.

## Weryfikacja

```bash
python -m unittest discover -s tests -v
cd frontend
npm run lint
npm run build
```

Testy są offline i używają wyłącznie tymczasowych, syntetycznych danych.
Integracyjne wywołania Garmin nie są wymagane. FIT SDK pozostaje dodatkiem
opcjonalnym dla testów/dekodowania FIT.

## Backup i restore SQLite

Kopia jest zapisywana w prywatnym katalogu danych:

```bash
./garmin-hub db backup
./garmin-hub db restore --source /path/to/the/backup/file.sqlite3
```

Restore wymaga zwykłego pliku z uprawnieniami `600`, poprawnego
`integrity_check` i obsługiwanej wersji schematu. Przed podmianą bazy tworzy
automatyczną kopię bezpieczeństwa. Oryginalne JSON/ZIP/FIT pozostają osobnym
źródłem danych.

## Testy bezpieczeństwa i prywatności (WEB-037)

- Dane w testach są wyłącznie syntetyczne: ID typu `900000001`, nazwy `SYNTH ...`,
  sentinele `SENTINEL_NOT_EXPORTED_*` i klucz `SYNTHETIC_TEST_KEY_NOT_REAL`.
- Testy używają katalogów tymczasowych i podmieniają `HOME`; nie dotykają
  `~/.config`, `~/.cache` ani `~/.local/share`.
- Uruchomienie: `python -m unittest discover -s tests -v`. Obejmuje Host/Origin na
  wszystkich trasach mutujących, nagłówki, błędy 500 bez szczegółów, ścieżki statyczne,
  konfigurację klucza, wycieki sekretów, sentinele eksportu AI, higienę repozytorium,
  rotację logów i uprawnienia kopii zapasowych.
- Audyt zależności: `python -m pip_audit` (po instalacji `.[dev,fit,web]` i `pip-audit`)
  oraz `npm audit --omit=dev --audit-level=high` w `frontend/`.
- CSP sprawdzaj w przeglądarce (konsola DevTools), a nie tylko nagłówkami:
  panel nie może logować naruszeń CSP po zmianach w UI.
