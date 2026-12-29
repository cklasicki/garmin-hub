# ADR 0001: lokalny fundament aplikacji WWW

- Status: zaakceptowana
- Data: 2026-12-29
- Zakres: v0.3, Sprint 0

## Kontekst

Projekt ma już działający klient Garmin, magazyn prywatnych plików i bazę
SQLite v4. Nowy panel ma pokazywać historię treningów i regenerację oraz
docelowo wspierać planowanie pod cel sportowy. Użytkownik synchronizuje dane
ręcznie. Garmin Training API nie jest dostępne dla konta osobistego, więc
aplikacja nie wysyła planów do Garmin Connect.

## Decyzje

1. Zachowujemy modularny monolit Pythona. Obecne moduły pozostają warstwą
   domenową, `HubServices` udostępnia przypadki użycia, a FastAPI jest
   cienką warstwą HTTP. CLI i API korzystają z tych samych usług.
2. Backend używa FastAPI i SQLite. Baza pozostaje lokalną, odtwarzalną
   projekcją istniejącego magazynu JSON/ZIP/FIT. Obecna wersja schematu to 4;
   Sprint 0 nie modyfikuje schematu ani danych użytkownika.
3. Frontend używa React, TypeScript i Vite. W dev Vite przekazuje `/api` do
   FastAPI. Produkcyjne wykresy ECharts i kalendarz FullCalendar dołączymy
   przy implementacji widoków, gdy będą miały rzeczywiste dane do prezentacji.
4. Serwer uruchamiamy na `127.0.0.1`; CLI nie pozwala wystawić go na adres
   sieciowy. Nie konfigurowaliśmy CORS. Nie planujemy publicznego hostingu.
5. Zapisane dane i sekrety zostają w prywatnym katalogu użytkownika poza Git.
   Endpoint statusu zwraca wyłącznie zbiorczy stan bazy. Żadne dane treningowe
   nie są wysyłane do usług zewnętrznych przez API.
6. Ewentualna integracja z OpenAI Responses API będzie jawna i opt-in, z
   minimalizacją danych oraz kluczem poza repozytorium. To osobny zakres.
7. Synchronizacja Garmin pozostaje ręczna w v0.3. Automatyzację harmonogramu
   odkładamy do v0.4. Plan treningowy będzie lokalną propozycją i nie zostanie
   przesłany do zegarka.

## Struktura

```text
garmin_hub/             domena, magazyn, przypadki użycia i adapter FastAPI
frontend/               React + TypeScript + Vite
docs/adr/               decyzje architektoniczne
tests/                  offline testy jednostkowe i API na danych syntetycznych
```

## Konsekwencje

- Testy nadal mogą działać bez klucza Garmin i bez dostępu do realnego konta.
- Wymagania frontendowe mają lockfile npm; Python nadal wymaga 3.12+.
- Backup SQLite nie zastępuje źródłowych plików aktywności, a kopia źródeł nie
  zastępuje backupu bazy.
- Na tym etapie API udostępnia status i health check. Plany, wykresy,
  kalendarz, edycja i eksport będą dodawane w kolejnych taskach.

## Odrzucone na tym etapie

- Oddzielny serwis backendowy lub zdalna baza: zwiększałyby liczbę elementów
  do utrzymania bez korzyści dla aplikacji jednego użytkownika.
- Automatyczny upload danych do ChatGPT: użytkownik chce zachować kontrolę
  nad zakresem udostępnianych informacji.
- Wysyłanie treningów strukturalnych do Garmin Connect: prywatny Training API
  nie jest dostępny dla tego zastosowania.
