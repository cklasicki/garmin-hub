# ADR 0002: utwardzenie prywatności i bezpieczeństwa lokalnego panelu

- Status: zaakceptowana
- Zakres: WEB-037, Sprint 5, issue #44

## Kontekst

ADR 0001 ustanowił lokalny serwer na loopback bez CORS. Przegląd wykazał luki:
walidacja Origin ignorowała port (inna aplikacja na `localhost:3000` mogła
wysyłać mutacje do API na porcie 8000), `testserver` był w produkcyjnej
allowliście Host, odpowiedzi nie miały nagłówków bezpieczeństwa ani
`Cache-Control`, Swagger UI ładował zasoby z CDN, a zależności nie były audytowane.

## Decyzje

1. Host musi być `127.0.0.1`, `localhost` lub `::1` (bez userinfo, ścieżki i
   zapytania). `testserver` jest dostępny wyłącznie przez jawny argument
   `allowed_hosts` w testach.
2. Żądania POST/PUT/PATCH/DELETE z nagłówkiem Origin są przyjmowane tylko, gdy
   Origin (schemat http/https, bez ścieżki, zapytania i userinfo) ma nazwę z
   allowlisty i ten sam port co nagłówek Host. Brak nagłówka Origin nie jest
   blokowany przez ten mechanizm; przeglądarki wysyłają Origin przy cross-site
   mutacjach.
3. Odpowiedzi mają `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`,
   `X-Frame-Options: DENY`. Odpowiedzi `/api/*` mają `Cache-Control: no-store`.
   Odpowiedzi poza `/api` mają CSP: `default-src 'self'`, `script-src 'self'`,
   `style-src 'self' 'unsafe-inline'` (wyjątek tylko dla stylów, bo React ustawia
   style inline), `frame-ancestors 'none'`, `object-src 'none'`, `base-uri 'none'`,
   `form-action 'self'`.
4. Swagger UI i OpenAPI są wyłączone. `serve --dev-api-docs` włącza je lokalnie
   na potrzeby developmentu; wtedy strona dokumentacji korzysta z CDN i CSP jej
   nie obejmuje (ścieżki `/api/*` są poza CSP).
5. Błędy nieoczekiwane zwracają `500` z ogólnym komunikatem, bez treści wyjątku,
   ścieżek i tracebacku.
6. Frontend wysyła żądania z `credentials: 'same-origin'`.
7. CI zawiera job `security` (`pip-audit`, `npm audit --omit=dev --audit-level=high`)
   z `permissions: contents: read`. Zakresy zależności w `pyproject.toml` bez zmian.
8. Bez zmian, zgodnie z ADR 0001: brak CORS, brak endpointu pobierania eksportu,
   brak wysyłania danych do usług zewnętrznych, brak automatycznych zmian planu.
9. Token dostępu pozostaje jawny w pliku 600 z limitem 24 h. Kopie zapasowe nie są
   przycinane automatycznie; retencja jest opisana w README.

## Konsekwencje

- Odpowiedź `GET /api/v1/settings` zwraca `api_docs_path: null`, gdy dokumentacja jest
  wyłączona; panel ukrywa wtedy link do dokumentacji.
- Testy sprawdzają macierz Host/Origin na wszystkich trasach mutujących i wymagają, by
  baza i pliki danych nie zmieniły się po odrzuconym żądaniu.
- Ograniczenia: brak automatycznego sprawdzenia CSP w przeglądarce, `pip-audit` blokuje
  każdą znaną podatność (bez filtra wg severity), a sprawdzenie wycieków opiera się na
  syntetycznych sentinelach, nie na pełnym audycie.
