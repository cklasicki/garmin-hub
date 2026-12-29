# Development: lokalny panel WWW

## Wymagania

- WSL2 z Pythonem 3.12 lub nowszym
- Node.js 24 LTS i npm

## Instalacja i uruchomienie

W katalogu repozytorium:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev,fit,web]'
./garmin-hub db import
./garmin-hub web
```

API i dokumentacja OpenAPI będą dostępne lokalnie pod
`http://127.0.0.1:8000/api/docs`. W drugim terminalu uruchom frontend:

```bash
cd frontend
npm ci
npm run dev
```

Vite przekazuje wywołania `/api` do lokalnego backendu. Panel działa pod
adresem wyświetlonym przez Vite. Backend wiąże się tylko z loopback; nie
zmieniaj hosta na `0.0.0.0`.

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
