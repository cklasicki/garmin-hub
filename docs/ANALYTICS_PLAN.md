# v0.2 – Training Analytics: backlog

Celem jest lokalny SQL i wiarygodne dane do analizy przygotowań do półmaratonu.
30 dni historii początkowej, zachowanie starszych danych, WSL2, Python 3.12+,
SQLite. Dane i sekrety nie opuszczają lokalnego magazynu bez decyzji użytkownika.

| Task | Zakres | Kryterium akceptacji | Status |
|---|---|---|---|
| ANA-01 | SQLite, migracja schematu | Schema version 1, DB 600 poza Git, przyszła wersja nie jest nadpisywana | alpha – testy offline |
| ANA-02 | Import istniejącego cache | Bez sieci; powtórzenie nie duplikuje; starsze aktywności zachowane; błędne rekordy raportowane | alpha – testy offline |
| ANA-03 | Integracja sync i reclassify | Aktualizacja DB z tymi samymi regułami; błąd DB nie niszczy surowych danych; status DB osobno | alpha – testy offline |
| ANA-04 | Weryfikacja live | Liczby kategorii zgodne z cache, porównanie pól REST z Garmin Connect, zero duplikatów | WSL: 13/13, 7 CF, 4 biegi, 2 spacery; jednostki REST nadal do porównania |
| ANA-05 | FIT SDK i model sesji/lap/record/event | Dekodowanie legalnych syntetycznych fixture, kontrola CRC, brakujące pola NULL, parser wersjonowany | a2 – lokalne testy projekcji, SDK CI i WSL: 13/13 bez błędów |
| ANA-06 | Import FIT | Idempotentny po hash + wersja parsera, pliki wielosesyjne i błędy jawnie oznaczone, bez podwójnego liczenia | a2 – pojedynczy FIT, wiele sesji; wiele plików jawnie odrzucone |
| ANA-07 | Metryki biegu i CrossFit | Czas aktywny/całkowity, dystans, tempo, tętno, kadencja i dynamika jeśli dostępne, jednostki zweryfikowane live | a2 – podstawowe pola; weryfikacja live oczekuje |
| ANA-08 | Strefy tętna | Snapshot granic wg sportu/metody; nie przypisuj obecnych stref wstecz bez danych; przerwy i brak HR osobno | a3 – live: profile DEFAULT/RUNNING i raport tygodniowy; jednostki stref do porównania |
| ANA-09 | Agregacja tygodniowa | Tydzień lokalny pon–niedz, oddzielne outdoor/bieżnia/CF, jawne braki i niekompletne okna | a3 – live: profile DEFAULT/RUNNING i raport tygodniowy; jednostki stref do porównania |
| ANA-10 | Dane regeneracyjne (kontynuacja POC-13–16) | Dzienny HRV, sen, HR spoczynkowe, stres, Body Battery, VO2max jeśli dostępne; NULL i źródło; walidacja okresu | a4 – live: sześć źródeł dostępnych; sen częściowy, pojedyncze dni VO2max |
| ANA-11 | Trendy i obciążenia | 7/30 dni, liczba treningów, czas i dystans, Garmin load tylko gdy dostępny, jawna kompletność | a4 – live: sześć źródeł dostępnych; sen częściowy, pojedyncze dni VO2max |
| ANA-12 | Eksport AI | Wersjonowany JSON, walidacja, brak GPS, ID konta, nazw, kluczy; tylko ręczne udostępnienie | rc1 – testy offline, live oczekuje |
| ANA-13 | Akceptacja wydania | Testy offline, WSL live, instrukcja aktualizacji i odtworzenia bazy | rc1 – testy offline, końcowa akceptacja WSL oczekuje |

## Alpha v0.2.0a1 – ograniczenia

SQLite a1 przechowuje podsumowania i stan cache. A2 dodaje opcjonalne
dekodowanie FIT do osobnych tabel; danych regeneracyjnych nadal brak. Przypisanie REST distance/duration do metrów/sekund wymaga
porównania z Garmin Connect. startTimeGMT jest interpretowany jako UTC, lokalna
data aktywności pochodzi z startTimeLocal. Starsze dane z cache, bez wpisu w
ostatnim indeksie, mogą mieć niezweryfikowaną aktualność szczegółów.
DB status pokazuje stan zachowanej historii, nie gwarantuje kompletności dni.
Nie usuwa automatycznie rekordów usuniętych na Garminie. Ponowny import może
przeliczyć wszystkie reguły, ale ręczny wybór ID przez classify set pozostaje
ograniczony do ostatniego indeksu. Import FIT a2 pomija niezmienione manifesty i wersje dekodera.
Nie ma automatycznej integracji z ChatGPT.

## Kryteria lokalnego testu WSL

1. Aktualizacja i `db import` bez ponownego pobierania danych.
2. `db status` – liczba aktywności/kategorii zgodna z zachowanym cache.
3. Powtórzenie `db import` – ta sama liczba aktywności.
4. `sync --days 30` i `reclassify` aktualizują SQLite, stan błędów jest jawny.
5. Kolejny etap po potwierdzeniu użytkownika: FIT i weryfikacja metryk.

Training Readiness i recovery time nie zostały potwierdzone w API; nie obiecujemy
ich w tej wersji, nie tworzymy zastępczych wyników. Eksport danych osobistych
będzie świadomą decyzją użytkownika, nie automatycznym wysyłaniem.

## a3 – strefy i raport tygodniowy

Migracja schematu 2 → 3 zachowuje FIT. Snapshoty bieżących stref są
wersjonowane po dacie i sporcie; historia REST nie zna historycznych granic.
Porównanie bieżących stref jest wyraźnie hipotetyczne, z pokryciem HR i
przerwami. Tygodnie grupowane według dat lokalnych, FIT single-session jest
źródłem timer/distance, Garmin REST źródłem Training Load i raportowanych
czasów stref. Kryterium live: strefy zgodne z Connect, 13 aktywności zachowane,
raport bez błędów i porównanie jednej aktywności ze znanymi wartościami.

## a4 – dane regeneracyjne i trendy 7/30

Schemat 4, sześć źródeł dziennych w oknach maksymalnie 7 dni; prywatne
projekcje wybranych pól. Status źródeł i liczba dni z danymi osobno.
Porównanie czasu raportowanych stref z FIT timer, bez przypisywania
różnicy do Z1 ani odpoczynku. Trendy 7/30 opisowe, bez wyliczania
Training Readiness. Akceptacja live: recovery sync --days 7, recovery
status --days 7, następnie 30 dni i report trends.

## rc1 – eksport AI

Kontrakt v1: prywatny plik JSON, stała lista pól, walidacja przed zapisem
i przy ponownym odczycie, brak sieci. Testy obejmują syntetyczny eksport,
nieznane pola, puste dni, uprawnienia, symlinki, powtórzenie i wykluczenie ID,
nazw, GPS oraz znaczników czasu. Ostateczne przyjęcie v0.2 po wygenerowaniu
i świadomym przesłaniu pliku przez użytkownika oraz sprawdzeniu jego zakresu.
