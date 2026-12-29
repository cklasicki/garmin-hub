# Frontend Garmin Training Data Hub

Frontend React + TypeScript, Vite, Tailwind i komponenty w lokalnym stylu
shadcn/ui. Wykresy korzystają z ECharts. API uruchom poleceniem
`./garmin-hub serve`; proxy dev Vite kieruje `/api` do `127.0.0.1:8000`.

```bash
npm ci
npm run dev
npm run lint
npm run build
```

Po `npm run build` całą aplikację wraz z frontendem uruchomisz z katalogu repo
poleceniem `./garmin-hub serve` pod `http://127.0.0.1:8000`.

Kroki uruchomienia całej aplikacji i wymagane wersje narzędzi są w
[`../docs/DEVELOPMENT.md`](../docs/DEVELOPMENT.md).
