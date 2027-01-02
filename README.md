# Garmin Training Data Hub v0.2.0 – local training data hub

Lokalny projekt integracji danych treningowych Garmin Connect.
Stack: Python 3.12+, SQLite, WSL2. SQLite jest odtwarzalną projekcją lokalnego magazynu JSON/ZIP/FIT.
Opcjonalny oficjalny Garmin FIT SDK dekoduje sesje, okrążenia, próbki i zdarzenia.

## Wersja v0.2.0 i panel v0.3

v0.2.0 stabilizuje dotychczasowe CLI, eksport i schemat SQLite. Sprint 2 v0.3
rozszerza bazę do schematu v5 o profil zawodnika, wiele celów, plany,
periodyzację, treningi ustrukturyzowane, feedback i dopasowanie do aktywności. Po
opublikowaniu wydania aktualizacja będzie dostępna przez `git pull --ff-only`;
nie wymaga ponownego pobrania aktywności. Ten branch przygotowuje wersję do
wydania razem z fundamentem panelu v0.3.

Panel v0.3 zawiera lokalny dashboard, przeglądarkę aktywności, szczegóły FIT
oraz ręczną synchronizację. Dodaje też stronę planu treningowego z profilem,
celami, kalendarzem, periodyzacją i informacją zwrotną po aktywności. API i UI działają na loopback; dane nie są
automatycznie wysyłane do zewnętrznych usług. Do jednorazowego zbudowania
panelu potrzebujesz dodatku `web` i Node 24 LTS:

```bash
python -m pip install -e '.[fit,web]'
cd frontend
npm ci
npm run build
cd ..
./garmin-hub serve
```

Panel otworzy się pod `http://127.0.0.1:8000`. W trybie pracy z Vite uruchom
`./garmin-hub serve` i `npm run dev` w dwóch terminalach. Dashboard pokazuje
lokalne nazwy aktywności i wybrane metryki, ale nie udostępnia GPS ani surowych
plików FIT. Pełne kroki instalacji, testów i backupu opisuje
[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md), a uzasadnienie decyzji
[docs/adr/0001-web-foundation.md](docs/adr/0001-web-foundation.md).

Kopie SQLite utworzysz i odtworzysz tak:

```bash
./garmin-hub db backup
./garmin-hub db restore --source /sciezka/z/wyniku/polecenia-backup.sqlite3
```

Restore weryfikuje plik, prawa `600` i schemat, a przed podmianą bazy tworzy
kopię bezpieczeństwa. Oryginalne JSON/ZIP/FIT pozostają oddzielnym źródłem.

## v0.2.0 – eksport treningowy do ChatGPT

```bash
git pull --ff-only
./garmin-hub --version
./garmin-hub export chatgpt --days 30
./garmin-hub export validate
```

Domyślnie powstaje kontrakt v2 (`training-context-v2.json`, patrz `docs/AI_EXPORT.md`).
Poprzedni kontrakt: `export chatgpt --context-version 1` (`training-context.json`).

Plik powstaje w prywatnym katalogu:
`~/.local/share/garmin-training-data-hub/exports/training-context-v2.json`
(uprawnienia 600, katalog 700). Nie wymaga sieci ani ponownego pobrania FIT.
Nie przesyłamy danych automatycznie. Po przejrzeniu pliku możesz go załączyć
do własnej rozmowy ChatGPT. W WSL otwórz katalog przez:

```bash
explorer.exe "$(wslpath -w "$HOME/.local/share/garmin-training-data-hub/exports")"
```

Eksport zawiera daty, kategorie, metryki sesji/okrążeń, obciążenie i historyczne
czasy stref, aktualny snapshot stref, dzienne dane regeneracyjne, tygodnie oraz
trendy 7/30 dni ograniczone do wybranego okresu. Świadomie pomija oryginalne
ID (zastępujemy lokalnymi referencjami a0001...), nazwy, lokalizacje, GPS,
dokładne godziny aktywności, surowe próbki i sekrety. Nadal zawiera prywatne
dane zdrowotne. Przed udostępnieniem sprawdź zakres; `--days 7` ogranicza
eksport do tygodnia, `--end-date YYYY-MM-DD` umożliwia powtórzenie okresu.
Polecenie zastępuje poprzedni plik atomowo. Nie jest to kopia bazy ani
automatyczny feed do ChatGPT. Nie potrzebujesz nowych bibliotek ani migracji.
Struktura kontraktu v1 opisana jest w [docs/AI_EXPORT.md](docs/AI_EXPORT.md).

## Aktualizacja z v0.2.0a3 – regeneracja i trendy

```bash
git pull --ff-only
./garmin-hub db status
./garmin-hub recovery sync --days 7
./garmin-hub recovery status --days 7
```

Po potwierdzeniu pierwszej synchronizacji:

```bash
./garmin-hub recovery sync --days 30
./garmin-hub recovery daily --days 7
./garmin-hub report trends
```

Schemat 4 migruje automatycznie, zachowuje aktywności, FIT i strefy. Bez nowych
zależności. Jedynie recovery sync pobiera dane; reszta offline. Używamy sześciu
źródeł: HRV, sleep, Body Battery, stress, daily summary i VO2max; maks. 7 dni
na zapytanie (6 zapytań/7 dni, do 30 zapytań/30 dni). Używamy wcześniejszej
polityki retry/rate limit. Przy 429/401 lub awarii sieci zatrzymujemy kolejne
żądania. Dane wcześniej zapisane pozostają. Brakujące daty i wartości NULL
pozostają jawne; sprzeczne duplikaty oraz rekordy poza zakresem są raportowane
i pomijane. Garmin może zwrócić rekord snu bez daty; jest oznaczany jako
niepoprawny, nie przypisujemy go na podstawie pozycji na liście.
Status complete oznacza wykonanie/zwalidowanie zapytań, nie pokrycie 100% dni.

Zapisujemy jedynie znormalizowane pola dzienne z allowlisty, per źródło/data/
seria, a nie pełne odpowiedzi zdrowotne, ID, komentarze lub surowe próbki.
Powtórne pobranie aktualizuje zwrócone rekordy; brak rekordu/błąd nie usuwa
starszego poprawnego pomiaru (zachowujemy fetched_utc). VO2max generic i cycling
są liczone osobno. Tętno spoczynkowe, kroki oraz min/max/latest Body Battery
pochodzą z daily summary; charged/drained z endpointu Body Battery. Stres
z dwóch źródeł pozostaje rozdzielony. Nie ma jeszcze intraday HR/BB, Training
Readiness ani Recovery Time; nie szacujemy ich na podstawie arbitralnego wzoru.

Raport trends podaje dla 7/30 dni znane sumy treningów, obciążenie Garmin,
czas i dystans i średnie/ostatnie wartości dzienne wraz z liczbą dni z danymi.
Nie jest modelem medycznym ani rekomendacją treningu. Dodatkowo raport
weekly zawiera porównanie sumy czasu w strefach Garmin z czasem timer FIT
tylko dla sparowanych aktywności; brakujący czas nie zostaje przypisany
do żadnej strefy. Jednostki i semantyka wartości wymagają porównania live.
Raporty mogą zawierać dane zdrowotne; nie publikuj ich w repozytorium.

Obciążenie (WEB-022): `./garmin-hub report load --weeks 12` podaje dzienne okna rolling 7 i 28 dni, tygodnie pon–niedz oraz iloraz 7:28. Iloraz to średnie dzienne obciążenie z 7 dni podzielone przez średnie dzienne z 28 dni: wyższa wartość oznacza, że ostatni tydzień był mocniejszy niż przeciętnie w ostatnich 4 tygodniach. To opis, nie ocena ani zalecenie. Iloraz jest liczony tylko wtedy, gdy całe okno 28 dni jest w ostatniej kompletnej synchronizacji i żadna aktywność w nim nie ma brakującego obciążenia Garmin; w przeciwnym razie raport podaje powód braku. Obciążenie to wartość raportowana przez Garmin REST; jednostki wymagają porównania live. Małe grupy sportów (np. spacery) dają niestabilny iloraz.

Efektywność biegu (WEB-023): `./garmin-hub report efficiency --weeks 12` i strona `/analiza/efektywnosc` pokazują wskaźnik efektywności (prędkość [m/min] / średnie tętno [bpm]) per sesja. Bieg na zewnątrz i bieżnia są liczone osobno; „bieg ogółem” to zestawienie informacyjne. Sesja wchodzi do wyniku tylko gdy ma czas ruchu co najmniej 20 min, dystans co najmniej 3 km, dokładnie jedną sesję FIT i średnie tętno; każde wykluczenie ma powód. Trend to mediana ostatnich 28 dni względem poprzednich 28 dni (w %), wymagający minimum 4 sesji w każdym oknie i pełnego okna z synchronizacji. Interwały ani jakość treningu nie są rozpoznawane; pogoda, zmęczenie i sen nie są korygowane. Wynik jest opisem, nie oceną formy.

Panel regeneracji (WEB-025): `./garmin-hub recovery dashboard --days 7` i strona `/zdrowie` pokazują zapisane wartości Garmin (HRV, sen, tętno spoczynkowe, Body Battery, stres, VO2max) z pokryciem dni, źródłem i polem. Średnie liczone są tylko z dni z pomiarem, a brak pomiaru jest pusty, nie zerem. Panel nie tworzy własnego wskaźnika gotowości i nie wykonuje zapytań do Garmin. Okno to 7 lub 30 dni, zgodnie z limitem pobierania regeneracji.

Dekuplaż tlenowy (WEB-024): `./garmin-hub report decoupling --weeks 12` i strona `/analiza/dekuplaz` liczą dekuplaż = (EF pierwszej połowy − EF drugiej połowy) / EF pierwszej połowy × 100, gdzie EF to prędkość [m/min] / tętno [bpm] ważone czasem próbek FIT. Dodatnia wartość oznacza niższą efektywność w drugiej połowie. Sesja wchodzi do wyniku tylko gdy ma czas ruchu co najmniej 30 min, dokładnie jedną sesję FIT, przerwy w próbkach do 10 s i pokrycie prędkością oraz tętnem co najmniej 80 %. Mediana tygodniowa wymaga minimum 4 sesji. Temperatura, nawodnienie i interwały nie są korygowane ani rozpoznawane.

## Aktualizacja z v0.2.0a2 – strefy tętna i tygodnie

W aktywnym środowisku Python 3.12:

```bash
git pull --ff-only
./garmin-hub db import
./garmin-hub zones sync
./garmin-hub zones list
./garmin-hub zones history --limit 3
./garmin-hub report weekly --weeks 4
```

Schemat 3 migruje automatycznie; zachowuje zdekodowane sesje i próbki.
`db import` uzupełnia historyczne czasy stref z lokalnych podsumowań REST.
Tylko `zones sync` wywołuje Garmin API (jedno zapytanie o aktualne strefy);
reszta działa offline. Konfiguracje zachowywane są z czasem pobrania i sportem.
Granice traktujemy jako bpm wg kontraktu i sprawdzamy live z Garmin Connect.
Zapisane strefy historyczne to wartości Garmin `hrTimeInZone_1..5` (założenie:
sekundy; porównanie live oczekuje), historyczne granice pozostają nieznane.

Opcjonalne jawne porównanie przebiegu HR z **aktualnymi** progami:

```bash
./garmin-hub fit summary --limit 3
./garmin-hub zones compare --id ID --sport RUNNING
```

Użyj ID z podsumowania i sportu z zones list. Nie ma cichego przypisywania
stref biegania do CrossFitu ani obecnych granic do historycznych aktywności.
Porównanie dotyczy jednej sesji FIT; wymaga zgodnych zdarzeń timer start/stop
albo zgodności elapsed/timer i granic sesji bez zdarzeń. Czas przypisywany
jest według poprzedniej próbki w odstępie maks. 10 sekund, tylko wewnątrz
aktywnego okna. Przerwy, długie luki i brak HR są jawne; wynik podaje znany
i nieznany czas oraz coverage_pct. Jest to oszacowanie, nie wynik Garmin.

Raport tygodniowy grupuje po lokalnej dacie aktywności pon–niedz i rozróżnia
bieganie, CrossFit, chodzenie i pozostałe kategorie. Czas i dystans pochodzą
wyłącznie z jednej zdekodowanej sesji FIT na aktywność; brak/więcej niż jedna
sesja jest oznaczony jako brak metryki, a nie zero. Training Load tylko z
Garmin REST, bez zastępczych modeli. Raport oddziela znaną sumę, liczbę
aktywności z pomiarem i brakami. Zmiana historycznych granic stref nie jest
znana: sumy historycznych czasów według etykiety Z1–Z5 nie gwarantują wspólnych
progów bpm. Oddzielnie podajemy pokrycie ostatnim kompletnym oknem synchronizacji.
Nie oznacza ono, że każdy dzień bez danych jest dniem odpoczynku.
Domyślnie raport kończy się dzisiaj wg Europe/Warsaw; opcjonalnie
`--end-date YYYY-MM-DD`. Raport może obejmować niepełny bieżący tydzień.
Żadne dane nie są wysyłane automatycznie.

## Aktualizacja FIT z v0.2.0a1 (WSL2)

```bash
git pull --ff-only
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[fit]'
./garmin-hub --version
./garmin-hub fit import
./garmin-hub fit status
./garmin-hub fit summary --limit 3
```

Jeśli masz już środowisko .venv, użyj go. Nie pobieraj ponownie danych z Garmin.
Schemat bazy migruje automatycznie z 1 na 2; zachowuje podsumowania. Oficjalny
SDK jest przypięty wersją w pyproject.toml. Dopóki go nie zainstalujesz,
polecenia dotychczasowe pozostają dostępne. `fit import` przelicza tylko
zmienione pliki oraz te z inną wersją dekodera; `--force` wymusza ponowne
dekodowanie. `sync` i `db import` unieważniają zmienioną projekcję FIT,
ale samo dekodowanie pozostaje jawnym poleceniem `fit import`.

`fit summary` pokazuje osobno sesje (w tym wiele sesji w jednym FIT), a
`fit laps --id ID` okrążenia. Nie publikuj wyników z ID i pomiarami.
Zapisujemy czas aktywny (timer), elapsed, dystans, HR, prędkość, moc,
kadencję, oscylację pionową, czas kontaktu z podłożem, długość kroku i
vertical ratio, o ile występują w pliku. Tempo = czas timer / dystans, nie
moving pace. Kadencja pozostaje w jednostce FIT (cykle/min); nie przeliczamy
automatycznie na kroki/min do czasu porównania z Garmin Connect. Braki to NULL,
nie zero. Próbki bez znacznika czasu pozostają jawnie niekompletne.
GPS nie jest kopiowany do tabel FIT. Nie eksportujemy danych przez sieć.

Import odrzuca zły CRC, niepełne pliki, pliki bez sesji oraz wieloplikowe ZIP
(nie zgadujemy, czy pliki są duplikatami czy segmentami). Wielosesyjny pojedynczy
FIT jest zapisywany jako osobne sesje; na razie bez przypisywania próbek do
sesji, bez sumowania do obciążeń. `fit status` pokazuje stan projekcji z ostatniego
importu, nie weryfikuje plików przy każdym odczycie.

SDK: https://github.com/garmin/fit-python-sdk

## Migracja z v0.1.3 (offline)

```bash
git pull --ff-only
./garmin-hub --version
./garmin-hub db import
./garmin-hub db status
```

Nie potrzeba nowego klucza ani ponownego pobrania FIT. Import skanuje wszystkie
lokalne katalogi aktywności, również starsze niż ostatnie okno synchronizacji.
Baza `~/.local/share/garmin-training-data-hub/training.sqlite3` (600) zawiera
prywatne dane. Nie umieszczaj jej w Git ani nie przesyłaj w całości.
Opcjonalny katalog: `./garmin-hub db --data-dir /prywatna/sciezka import`.
Polecenia `sync` i `reclassify` aktualizują projekcję automatycznie.
`activities` nadal wyświetla ostatni indeks synchronizacji; `db status`
pokazuje całą zachowaną historię, także starsze dni.

Raport importu: `scanned`, `imported`, `invalid`, `total`, `status`.
Importowane rekordy są aktualizowane po ID, bez duplikatów. Błędne rekordy
nie usuwają poprzednich poprawnych wierszy. Status `partial` oznacza
niepełny import, a nie brak treningu; status synchronizacji API i SQLite są
niezależne. Baza nie usuwa automatycznie aktywności skasowanych na Garminie.
Pliki surowe pozostają źródłem do ponownego importu. FIT w podstawowym imporcie DB jest weryfikowany
sumą kontrolną magazynu, a dekodowany osobnym poleceniem fit import. Wskaźniki REST zapisywane są
z założeniem jednostek: metry i sekundy (do sprawdzenia live);
NULL oznacza brak lub niepoprawną wartość, a nie zero.

Backlog i zakres wydania: [docs/ANALYTICS_PLAN.md](docs/ANALYTICS_PLAN.md).

## Aktualizacja w WSL2

Sklonuj repozytorium do systemu plików WSL (np. pod ~/projects).
Przy kolejnych wersjach wykonaj git pull --ff-only z istniejącego klonu.
Nie musisz konfigurować klucza ponownie; znajduje się poza repozytorium.

```bash
mkdir -p ~/projects
cd ~/projects
git clone https://github.com/cklasicki/garmin-hub.git
cd garmin-hub
```

```bash
python3 --version
cd ~/projects/garmin-hub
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

## POC-09–12: pełne okno aktywności i FIT

```bash
./garmin-hub sync --days 30
./garmin-hub activities --limit 10
```

Synchronizacja domyślnie korzysta z 30 dni kalendarzowych (włącznie z dzisiejszym dniem,
według daty lokalnej w WSL). `./garmin-hub sync --days 7|30|90` albo wybór zakresu w panelu
pozwala pobrać historię do 90 dni. Raport zawiera blok `coverage`: okno, pierwszą i ostatnią
datę z aktywnością, liczbę dni z aktywnością i informację, czy okno jest kompletne. Starsze
wiersze w bazie nie są usuwane przez krótsze okno. Pobiera strony po 20 rekordów aż do pustej strony,
deduplikuje identyfikatory, raportuje niekompletne okno lub błędy paginacji.
Pobiera szczegóły wszystkich znalezionych aktywności oraz oryginalne pliki,
jeżeli są dostępne. 404 pliku FIT jest raportowane jako brak pliku, np.
przy ręcznie utworzonej aktywności; nie blokuje pozostałych treningów.
Wynik `complete` oznacza kompletną listę i brak błędów pobierania szczegółów/FIT;
brak dostępnego FIT (404 lub pusta odpowiedź) jest osobno liczony.
Na razie nie porównujemy całej historii z Garmin Connect automatycznie.

Pliki surowe są przechowywane poza Git:

```text
~/.local/share/garmin-training-data-hub/
  activities/<activity_id>/
    summary.json
    detail.json
    original.zip
    activity.fit
    fit-manifest.json
  last-sync-index.json
  sync.lock
```

Katalogi 700, pliki 600. W przypadku kilku FIT nazwy mają kontrolowany numer.
Oryginał ZIP jest zachowany. Cache FIT jest sprawdzany na podstawie sum SHA-256;
kolejna synchronizacja ponownie pobiera listę i szczegóły, ale pomija poprawny
lokalny FIT. Nie jest to jeszcze synchronizacja przyrostowa.
Inny prywatny katalog można podać przez --data-dir; nie wolno umieszczać go w Git.
Dane surowe mogą zawierać pomiary zdrowotne, ID, nazwy oraz GPS. Nie udostępniaj ich.

```bash
./garmin-hub sync --days 30 --skip-fit
./garmin-hub sync --days 30 --refresh-fit
```

Domyślny raport zbiorczy: reports/sync-report.json. Zawiera daty zakresu,
liczby stron i aktywności, liczniki szczegółów/FIT, kategorie oraz błędy,
bez ID, nazw, GPS i pomiarów. Przejrzyj go przed udostępnieniem.
Polecenie activities działa offline i pokazuje datę, kategorię oraz statusy
z ostatniego uruchomienia, także gdy synchronizacja była częściowa.

Klasyfikacja rozróżnia running_outdoor, running_treadmill, crossfit,
running_unspecified, strength_training, hiit, other lub unknown.
Brak danych GPS nie jest automatycznie uznawany za bieżnię. HIIT i trening
siłowy nie są automatycznie klasyfikowane jako CrossFit.

## Klasyfikacja nazwanych profili i korekty lokalne

Profil Garmin zbudowany na indoor cardio może mieć typu `indoor_cardio`
i nazwę `CrossFit`. Jawna nazwa CrossFit w podsumowaniu lub szczegółach
pozwala rozpoznać go jako CrossFit; typ indoor_cardio bez takiej nazwy
pozostaje cardio. Jawny typ walking jest klasyfikowany jako walking.

Po aktualizacji nie trzeba pobierać aktywności ponownie:

```bash
./garmin-hub reclassify
./garmin-hub activities --limit 10
```

Reclassify ponownie wykorzystuje lokalne summary.json/detail.json,
aktualizuje tylko kategorie i źródła klasyfikacji w indeksie. Zachowuje
oryginalne liczniki, zakres dat i status pobierania. Raport zbiorczy
reports/reclassify-report.json nie zawiera ID ani nazw aktywności.

Opcjonalne własne reguły i korekty (offline):

```bash
./garmin-hub activities --limit 10 --show-types
./garmin-hub classify rule-add --type indoor_cardio --name-contains WOD --category crossfit
./garmin-hub classify show
./garmin-hub classify set --id 123 --category crossfit
./garmin-hub classify clear --id 123
./garmin-hub classify rule-remove --type indoor_cardio --name-contains WOD
./garmin-hub reclassify
```

ID 123 jest tylko przykładem. Reguła bez --name-contains dotyczy całego typu;
nie używaj jej do utożsamiania każdego cardio z CrossFitem bez upewnienia się.
Priorytet: ręczne nadpisanie > reguła typu z nazwą > reguła samego typu >
wbudowany klasyfikator. Przy regułach równie szczegółowych wygrywa ostatnia
dodana. Reguły i ręczne korekty przechowujemy w prywatnym pliku
classification.json w magazynie danych, nie w Git. Są stosowane również przy
kolejnych synchronizacjach. Opcja --show-types oraz classify show pokazują
lokalne informacje (w tym ID); nie udostępniaj ich publicznie.

## Prywatność i retencja (WEB-037)

Aplikacja działa lokalnie. Panel i API nasłuchują tylko na `127.0.0.1`, akceptują
Host `127.0.0.1`, `localhost` lub `::1` i nie mają nagłówków CORS. Żądania
zmieniające dane muszą mieć Origin z tym samym hostem i portem co nagłówek Host
(np. panel Vite na `localhost:5173` przez proxy do `localhost:5173`). Odpowiedzi
API mają `Cache-Control: no-store`; HTML ma politykę CSP bez skryptów inline
(`script-src 'self'`) i `frame-ancestors 'none'`. Swagger/OpenAPI jest wyłączony;
w developmencie włączysz go flagą `./garmin-hub serve --dev-api-docs` (wtedy strona
dokumentacji ładuje zasoby z CDN, więc to jedyny tryb z połączeniem zewnętrznym).

Nic nie jest wysyłane automatycznie. Synchronizacja, analityka i odczyty z bazy nie
zapisują planów, celów ani profilu. Eksport `training-context.json` nie ma endpointu
HTTP i nie jest wysyłany do żadnej usługi; przenosisz go ręcznie (zobacz `docs/AI_EXPORT.md`).

| Dane | Lokalizacja (domyślnie) | Uprawnienia | Retencja | Kto usuwa |
|---|---|---|---|---|
| Pliki FIT i JSON aktywności | `~/.local/share/garmin-training-data-hub/activities` | 700 / 600 | bez limitu | użytkownik |
| Baza SQLite | `~/.local/share/garmin-training-data-hub/training.sqlite3` | 600 | bez limitu; odtwarzalna z plików | użytkownik |
| Kopie zapasowe | `~/.local/share/garmin-training-data-hub/backups/` | 700 / 600 | bez limitu, bez automatycznego przycinania | użytkownik (`db backup`, usuwanie plików) |
| Eksport kontekstu AI | `~/.local/share/garmin-training-data-hub/exports/training-context.json` | 700 / 600 | nadpisywany przy kolejnym `export chatgpt` | użytkownik |
| Token dostępu Garmin | `~/.cache/garmin-training-data-hub/access-token.json` | 600 | do 24 h lub `auth clear-cache` | program po wygaśnięciu; użytkownik |
| Klucz API | `~/.config/garmin-training-data-hub/.env` | 600 | do `configure --replace` | użytkownik |
| Logi operacyjne | `~/.local/state/garmin-training-data-hub/client.log` | 600 | rotacja 256 KiB, maks. 3 pliki | rotacja automatyczna |

Sekrety i dane nie trafiają do repozytorium: `.gitignore` obejmuje dane, bazy, FIT,
eksporty, tokeny i `.env`, a testy repozytorium (`tests/test_repo_hygiene.py`) oraz
job `security` w CI sprawdzają śledzone pliki. Klucz może pochodzić z zmiennej
`GARMIN_API_KEY`; nie jest nigdy zwracany przez API ani zapisywany w logach.

Ograniczenia: token dostępu jest zapisany jawnie w pliku 600 (bez keyringu systemowego),
kopie zapasowe nie są przycinane automatycznie, a dane na dysku nie są szyfrowane.
Szyfrowanie i usuwanie w stylu "secure delete" należą do systemu plików i dysku użytkownika.

Zgłaszając problem, nie załączaj plików z `~/.local/share`, tokenów ani logów; opisz
kroki i wersję, a fragmenty danych zastąp syntetycznymi.

## Repozytorium i testy

Kod jest wersjonowany w GitHub. GitHub Actions uruchamia testy offline dla
Pythona 3.12 i 3.13 po push i pull request do main.

Nie publikuj danych. Ignorowane są .env, data/, reports/, token cache,
logi, FIT, SQLite, venv i cache Pythona.
Job `security` w CI audytuje zależności Pythona (`pip-audit`) i npm (`npm audit --omit=dev`).

```bash
python3 -m unittest discover -s tests -v
```

Wszystkie testy są offline. Opcjonalnie: `python3 -m pytest` po instalacji pytest.

## Granice tego etapu

Automatyczna synchronizacja przyrostowa, eksport AI i MCP pozostają poza bieżącym wydaniem alpha. POC-09–12 wymagają akceptacji live. Nie wymuszamy 401/429 na prawdziwym API;
te scenariusze sprawdzamy w testach z symulowanymi odpowiedziami.

## Dokumentacja źródłowa

- https://developer.garmin.com/gc-developer-program/personal/personal-api/
- https://developer.garmin.com/gc-developer-program/personal/personal-faq/
- https://developer.garmin.com/gc-developer-program/personal/swagger-docs/
- https://github.com/garmin/connect-personal-api-python
