import { useCallback, useEffect, useState } from 'react'
import './App.css'

type HubStatus = {
  total: number
  with_fit: number
  start_date: string | null
  end_date: string | null
  schema_version: number
  classification: Record<string, number>
  metadata: Record<string, string | null>
}

const numberFormat = new Intl.NumberFormat('pl-PL')

function displayDate(value: string | null | undefined) {
  if (!value) return '—'
  return value.slice(0, 10)
}

function App() {
  const [status, setStatus] = useState<HubStatus | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)

  const loadStatus = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const response = await fetch('/api/v1/status')
      if (!response.ok) {
        const payload = (await response.json()) as { detail?: string }
        throw new Error(payload.detail ?? `API zwróciło HTTP ${response.status}`)
      }
      setStatus((await response.json()) as HubStatus)
    } catch (reason) {
      setStatus(null)
      setError(reason instanceof Error ? reason.message : 'Nie udało się połączyć z lokalnym API.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    let active = true
    async function fetchInitialStatus() {
      try {
        const response = await fetch('/api/v1/status')
        if (!response.ok) {
          const payload = (await response.json()) as { detail?: string }
          throw new Error(payload.detail ?? `API zwróciło HTTP ${response.status}`)
        }
        const payload = (await response.json()) as HubStatus
        if (active) setStatus(payload)
      } catch (reason) {
        if (active) {
          setStatus(null)
          setError(reason instanceof Error ? reason.message : 'Nie udało się połączyć z lokalnym API.')
        }
      } finally {
        if (active) setLoading(false)
      }
    }
    void fetchInitialStatus()
    return () => { active = false }
  }, [])

  const categories = Object.entries(status?.classification ?? {}).sort((a, b) => b[1] - a[1])
  const lastSync = status?.metadata.last_sync_status ?? 'brak danych'

  return (
    <main className="app-shell">
      <header className="topbar">
        <a className="brand" href="#overview" aria-label="Garmin Hub — strona główna">
          <span className="brand-mark" aria-hidden="true">G</span>
          <span>Garmin <strong>Hub</strong></span>
        </a>
        <div className="local-badge"><span />Dane lokalne</div>
      </header>

      <section className="intro" id="overview">
        <div>
          <p className="eyebrow">PRZEGLĄD TRENINGÓW</p>
          <h1>Twoje treningi,<br /><span>w jednym miejscu.</span></h1>
          <p className="lede">Historia z Garmin Connect i stan lokalnej bazy treningowej.</p>
        </div>
        <button className="refresh-button" onClick={() => void loadStatus()} disabled={loading}>
          <span aria-hidden="true" className={loading ? 'refresh-icon spinning' : 'refresh-icon'}>↻</span>
          {loading ? 'Odświeżam…' : 'Odśwież dane'}
        </button>
      </section>

      {error && (
        <section className="notice" role="status">
          <div className="notice-icon" aria-hidden="true">!</div>
          <div>
            <strong>Nie udało się odczytać lokalnej bazy</strong>
            <p>{error}</p>
            <code>./garmin-hub db import</code> <span>·</span> <code>./garmin-hub web</code>
          </div>
        </section>
      )}

      <section className="metric-grid" aria-label="Podsumowanie danych">
        <article className="metric-card metric-primary">
          <span className="metric-label">Aktywności</span>
          <strong className="metric-value">{status ? numberFormat.format(status.total) : '—'}</strong>
          <span className="metric-note">zaimportowane do bazy</span>
          <span className="metric-icon" aria-hidden="true">◷</span>
        </article>
        <article className="metric-card">
          <span className="metric-label">Pliki FIT</span>
          <strong className="metric-value">{status ? numberFormat.format(status.with_fit) : '—'}</strong>
          <span className="metric-note">dostępne lokalnie</span>
          <span className="metric-icon fit-icon" aria-hidden="true">⌁</span>
        </article>
        <article className="metric-card">
          <span className="metric-label">Zakres historii</span>
          <strong className="metric-value metric-date">{displayDate(status?.start_date)}</strong>
          <span className="metric-note">do {displayDate(status?.end_date)}</span>
          <span className="metric-icon calendar-icon" aria-hidden="true">▦</span>
        </article>
        <article className="metric-card">
          <span className="metric-label">Ostatnia synchronizacja</span>
          <strong className="metric-value metric-status">{lastSync}</strong>
          <span className="metric-note">ręczna synchronizacja Garmin</span>
          <span className="metric-icon sync-icon" aria-hidden="true">↗</span>
        </article>
      </section>

      <section className="lower-grid">
        <article className="panel categories-panel">
          <div className="panel-heading">
            <div>
              <p className="eyebrow">AKTYWNOŚCI</p>
              <h2>Podział treningów</h2>
            </div>
            <span className="panel-count">{categories.length} kategorii</span>
          </div>
          {categories.length ? (
            <ul className="category-list">
              {categories.map(([name, count], index) => {
                const percent = status?.total ? Math.round((count / status.total) * 100) : 0
                return (
                  <li className="category-row" key={name}>
                    <span className={`category-dot category-dot-${index % 4}`} />
                    <span className="category-name">{name.replaceAll('_', ' ')}</span>
                    <span className="category-bar"><span style={{ width: `${percent}%` }} /></span>
                    <strong className="category-count">{numberFormat.format(count)}</strong>
                  </li>
                )
              })}
            </ul>
          ) : (
            <div className="empty-state">Po zaimportowaniu bazy zobaczysz tu podział aktywności.</div>
          )}
        </article>

        <article className="panel next-panel">
          <div className="panel-heading">
            <div>
              <p className="eyebrow">NASTĘPNY KROK</p>
              <h2>Panel treningowy</h2>
            </div>
            <span className="coming-soon">W PRZYGOTOWANIU</span>
          </div>
          <p className="next-copy">Fundament aplikacji jest gotowy. Kolejne widoki połączą obciążenie, regenerację i plan pod Twój cel.</p>
          <div className="roadmap-pills">
            <span>Historia</span><span>Regeneracja</span><span>Plan adaptacyjny</span>
          </div>
          <div className="privacy-line"><span className="privacy-check">✓</span> Dane pozostają na tym komputerze</div>
        </article>
      </section>

      <footer className="footer">
        <span>Garmin Training Data Hub <b>v0.3</b></span>
        <span>API lokalne · schemat SQLite {status?.schema_version ?? '—'}</span>
      </footer>
    </main>
  )
}

export default App
