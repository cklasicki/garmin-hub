# Uruchomienie w kontenerach (Docker Compose)

Backend (FastAPI) i frontend (nginx z zbudowanym React) działają w dwóch kontenerach.
Panel jest dostępny tylko z tego komputera: `http://127.0.0.1:8000`.

## Wymagania

- Docker Desktop z włączoną integracją WSL 2 dla tej dystrybucji
  (Settings → Resources → WSL Integration). Bez tego polecenie `docker` nie działa w WSL.
- Repozytorium sklonowane w systemie plików WSL.

## Katalogi danych (raz, przed pierwszym startem)

Kontenery montują katalogi użytkownika z hosta. Jeśli nie istnieją, Docker utworzy je
jako `root`, a aplikacja nie będzie mogła w nich zapisywać.

```bash
mkdir -p ~/.local/share/garmin-training-data-hub \
         ~/.config/garmin-training-data-hub \
         ~/.cache/garmin-training-data-hub \
         ~/.local/state/garmin-training-data-hub
chmod 700 ~/.local/share/garmin-training-data-hub ~/.cache/garmin-training-data-hub
```

Istniejąca baza i pliki FIT z lokalnej instalacji są używane bez zmian. Klucz API
(`~/.config/garmin-training-data-hub/.env`) jest montowany tylko do odczytu.

## Start

```bash
docker compose up --build -d
docker compose ps
```

Panel: `http://127.0.0.1:8000`. Dokumentacja API: `http://127.0.0.1:8000/api/docs`.
Jeśli port 8000 jest zajęty (np. działa `./garmin-hub serve` albo `npm run dev`), wybierz inny:
`HUB_PORT=8010 docker compose up --build -d`, a panel będzie pod `http://127.0.0.1:8010`.
Kontener backendu startuje jako pierwszy i jest sprawdzany przez `/api/v1/health`;
frontend startuje dopiero po jego poprawnym zdrowiu.

## Pierwsza baza (jeśli nie masz jeszcze lokalnej bazy)

```bash
docker compose exec backend python -m garmin_hub db import
```

Polecenie działa offline. Synchronizacja z Garmin (`sync`, `recovery sync`, przycisk w panelu)
wymaga klucza w `~/.config/garmin-training-data-hub/.env`.

## Logi, zatrzymanie, aktualizacja

```bash
docker compose logs -f backend
docker compose down                 # zatrzymuje kontenery, dane zostają na hoście
docker compose up --build -d        # po zmianie kodu
```

## Bezpieczeństwo

- Port jest publikowany wyłącznie na `127.0.0.1` (`127.0.0.1:8000:8080` w `docker-compose.yml`).
- Backend wewnątrz kontenera słucha na `0.0.0.0`, ale jest osiągalny tylko przez sieć compose.
  Nie ma publikacji na inne interfejsy hosta.
- Nginx przekazuje `Host` z żądania przeglądarki, więc middleware backendu akceptuje
  tylko `127.0.0.1` i `localhost`.
- Obrazy nie zawierają `.env`, baz SQLite, plików FIT, `reports/` ani `node_modules`
  (zob. `.dockerignore`).
- Kontenery działają jako użytkownik `hub` o UID/GID 1000. Jeśli Twój użytkownik WSL ma inny
  UID (`id -u`), zbuduj z `HUB_UID=$(id -u) HUB_GID=$(id -g) docker compose up --build -d`.

## Ograniczenia

- Nie publikujemy obrazów do rejestru; budowa jest lokalna.
- Brak automatycznej synchronizacji harmonogramem (v0.4 wg ADR-0001).
