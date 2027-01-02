import { lazy, Suspense, useCallback, useEffect, useMemo, useState } from 'react'
import type { FormEvent } from 'react'
import { BrowserRouter, Link, Navigate, NavLink, Outlet, Route, Routes, useLocation, useNavigate, useParams } from 'react-router-dom'
import { api, categoryName, distance, duration, formatDate, number, preciseDistance, preciseDuration } from './api'
import type { Activity, ActivityDetail, EfficiencyScope, FitRecord, FitSession, RecoveryMetric, Settings, SyncStatus, ZoneActivity, ZoneSnapshot } from './api'
import { Badge, Button, Card, EmptyState, ErrorState, MetricCard, PageHeader } from './components/ui'
import { ChartCard, ChartFrame } from './components/ChartFrame'
import { METRIC_COLOR, axisLine, categoryAxis, plainGrid, tickLabel, tooltipStyle, valueAxis } from './components/charts'
import { useReport } from './useReport'
import { color } from './theme'
import type { ColorToken } from './theme'
import './App.css'

const TrainingPage = lazy(() => import('./TrainingPage'))

function localDate(date: Date) {
  const y = date.getFullYear()
  const m = String(date.getMonth() + 1).padStart(2, '0')
  const d = String(date.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}
function recentRange(days: number) {
  const end = new Date()
  const start = new Date(end)
  start.setDate(end.getDate() - days + 1)
  return [localDate(start), localDate(end)]
}
function ActivityLink({ item, compact = false, showFit = false }: { item: Activity; compact?: boolean; showFit?: boolean }) {
  return <Link className={`activity-link ${compact ? 'compact' : ''}`} to={`/trening/aktywnosci/${encodeURIComponent(item.activity_id)}`}>
    <span className="activity-type-icon">{item.category.startsWith('running') ? '↗' : item.category === 'crossfit' ? '✳' : '◷'}</span>
    <span className="activity-link-main"><strong>{item.activity_name || categoryName(item.category)}</strong><small>{formatDate(item.local_date)} <span>·</span> {categoryName(item.category)}{showFit && <> <span>·</span> FIT: {FIT_STATUS_LABEL[item.fit_status] ?? 'nieznany'}</>}</small></span>
    <span className="activity-link-stat">{distance(item.distance_m)}<small>{duration(item.timer_s)}</small></span>
    <span className="row-arrow">›</span>
  </Link>
}
function stageLabel(name: string) { return ({ authentication: 'Autoryzacja', activities: 'Aktywności i FIT', fit: 'Dekodowanie FIT', recovery: 'Regeneracja', zones: 'Strefy tętna', export: 'Eksport kontekstu' } as Record<string, string>)[name] ?? name }

function SyncPanel({ onFinished }: { onFinished: () => void }) {
  const [sync, setSync] = useState<SyncStatus | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [starting, setStarting] = useState(false)
  const [includeExport, setIncludeExport] = useState(false)
  const [syncDays, setSyncDays] = useState(30)
  const refresh = useCallback(async () => {
    try { setSync(await api.syncStatus()) } catch (reason) { setError(reason instanceof Error ? reason.message : 'Błąd połączenia') }
  }, [])
  useEffect(() => {
    const timer = window.setTimeout(() => { void refresh() }, 0)
    return () => window.clearTimeout(timer)
  }, [refresh])
  useEffect(() => {
    if (sync?.status !== 'running') return
    const timer = window.setInterval(() => { void refresh() }, 1000)
    return () => window.clearInterval(timer)
  }, [sync?.status, refresh])
  const finished = Boolean(sync?.finished_utc) && sync?.status !== 'running' && sync?.status !== 'idle'
  useEffect(() => { if (finished) onFinished() }, [finished, onFinished])
  async function start() {
    setStarting(true); setError(null)
    try { setSync(await api.startSync(syncDays, includeExport)) }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Synchronizacja nie wystartowała') }
    finally { setStarting(false) }
  }
  const running = sync?.status === 'running'
  const stages = sync ? Object.entries(sync.stages) : []
  const progress = sync?.progress
  return <Card className="sync-card">
    <div className="panel-heading"><div><p className="eyebrow">RĘCZNA SYNCHRONIZACJA</p><h2>Odśwież Garmin Connect</h2></div><Badge tone={running ? 'blue' : sync?.status === 'complete' ? 'green' : sync?.status === 'partial' || sync?.status === 'error' ? 'amber' : 'neutral'}>{running ? 'w toku' : sync?.status === 'idle' ? 'gotowe' : sync?.status ?? '…'}</Badge></div>
    <p className="muted sync-copy">Pobiera do 30 dni aktywności, FIT, danych regeneracji i aktualnych stref tętna.</p>
    <label className="check-row">Zakres historii <select value={syncDays} onChange={(event) => setSyncDays(Number(event.target.value))} disabled={running}><option value={7}>7 dni</option><option value={30}>30 dni</option><option value={90}>90 dni</option></select></label>
    <label className="check-row"><input type="checkbox" checked={includeExport} onChange={(event) => setIncludeExport(event.target.checked)} disabled={running} /> Zaktualizuj też lokalny eksport kontekstu treningowego</label>
    <Button className="sync-start" onClick={() => void start()} disabled={running || starting}>{running ? 'Synchronizuję…' : starting ? 'Uruchamiam…' : 'Synchronizuj teraz'} <span aria-hidden="true">↻</span></Button>
    {running && <div className="sync-progress"><div className="progress-copy"><span>{sync.stage || 'Przygotowanie'}</span><span>{progress?.total ? `${progress.current} / ${progress.total}` : 'praca w toku'}</span></div><div className="progress-track"><i style={{ width: progress?.total ? `${Math.min(100, progress.current / progress.total * 100)}%` : '32%' }} /></div></div>}
    {stages.length > 0 && <div className="stage-list">{stages.map(([name, value]) => <div key={name}><span className={`stage-dot ${value.status}`} />{stageLabel(name)}<Badge tone={value.status === 'complete' ? 'green' : value.status === 'error' || value.status === 'partial' ? 'amber' : 'neutral'}>{value.status}</Badge></div>)}</div>}
    {error && <p className="inline-error">{error}</p>}{sync?.error && <p className="inline-error">Synchronizacja przerwana: {sync.error}</p>}
  </Card>
}

const FIT_STATUS_LABEL: Record<string, string> = {
  decoded: 'zdekodowany', downloaded: 'pobrany', cached: 'pobrany', unavailable: 'brak pliku FIT',
  error: 'błąd', skipped: 'pominięty', pending_or_unavailable: 'oczekuje',
}
const SYNC_STATUS_LABEL: Record<string, string> = { complete: 'zakończona', partial: 'częściowa', error: 'błąd', running: 'w toku', idle: 'gotowa' }
const SPORT_LABEL: Record<string, string> = { running: 'Bieg', crossfit: 'CrossFit', walking: 'Spacer', strength: 'Siła', rest: 'Odpoczynek', other: 'Inne' }
const RECOVERY_TILES: [string, string][] = [['hrv_night_ms', 'HRV nocne'], ['sleep_s', 'Sen'], ['resting_hr_bpm', 'Tętno spoczynkowe']]
// Day arithmetic on ISO dates in UTC, so the result does not depend on the local time zone or DST.
const dayNumber = (iso: string) => { const [y, m, d] = iso.slice(0, 10).split('-').map(Number); return Date.UTC(y, m - 1, d) / 86400000 }
const isoFromDay = (day: number) => new Date(day * 86400000).toISOString().slice(0, 10)
const todayIso = () => localDate(new Date())
const recoveryMeanText = (key: string, mean: number | null) => {
  if (mean == null) return '—'
  if (key === 'sleep_s') return `${(mean / 3600).toFixed(1).replace('.', ',')} h`
  if (key === 'hrv_night_ms') return `${number.format(mean)} ms`
  if (key === 'resting_hr_bpm') return `${number.format(mean)} bpm`
  return number.format(mean)
}

// Sync controls live behind one quiet header button; the panel stays mounted so a running sync keeps polling.
function SyncButton({ onFinished }: { onFinished: () => void }) {
  const [open, setOpen] = useState(false)
  return <div className="sync-menu">
    <Button variant="outline" aria-expanded={open} aria-controls="sync-popover" onClick={() => setOpen((value) => !value)}>Synchronizacja <span aria-hidden="true">↻</span></Button>
    <div id="sync-popover" className="sync-popover" hidden={!open}><SyncPanel onFinished={onFinished} /></div>
  </div>
}

function TodayPage() {
  const [days, setDays] = useState(30)
  const range = useMemo(() => recentRange(days), [days])
  const [trendRange] = useState(() => recentRange(30))
  const summaryReport = useReport(() => api.dashboard(range[0], range[1]), range.join('|'), 'Błąd odczytu lokalnej bazy')
  const trendReport = useReport(() => api.dashboard(trendRange[0], trendRange[1]), trendRange.join('|'), 'Błąd odczytu wykresu')
  const loadReport = useReport(() => api.load(4), 'load-4', 'Błąd odczytu obciążenia')
  const recoveryReport = useReport(() => api.recoveryDashboard(7), 'recovery-7', 'Błąd odczytu regeneracji')
  const goalsReport = useReport(() => api.goals(), 'goals', 'Błąd odczytu celów')
  const workoutsReport = useReport(() => { const today = todayIso(); return api.workouts(today, isoFromDay(dayNumber(today) + 30)) }, 'workouts-30', 'Błąd odczytu planu')
  const recentReport = useReport(() => api.activities(new URLSearchParams({ page: '1', page_size: '6', sort: 'date_desc', fit: 'any' })), 'recent-6', 'Błąd odczytu aktywności')
  const { retry: retrySummary } = summaryReport
  const { retry: retryTrend } = trendReport
  const { retry: retryLoad } = loadReport
  const { retry: retryRecovery } = recoveryReport
  const { retry: retryRecent } = recentReport
  // Stable callback: SyncPanel calls it from an effect whenever its identity changes.
  const refreshAfterSync = useCallback(() => { retrySummary(); retryTrend(); retryLoad(); retryRecovery(); retryRecent() },
    [retrySummary, retryTrend, retryLoad, retryRecovery, retryRecent])

  const summary = summaryReport.data
  const trend = trendReport.data
  const freshness = summary?.freshness
  const ratio = loadReport.data?.latest.groups.all
  const primaryGoal = goalsReport.data?.items.find((item) => item.is_primary) ?? null
  const today = todayIso()
  const nextWorkout = (workoutsReport.data ?? [])
    .filter((item) => item.status === 'planned' && item.sport !== 'rest' && item.local_date >= today)
    .slice().sort((a, b) => a.local_date.localeCompare(b.local_date))[0] ?? null
  const goalDays = primaryGoal ? dayNumber(primaryGoal.event_date) - dayNumber(today) : null
  const rangeText = `${formatDate(range[0])} – ${formatDate(range[1])}`
  const pendingText = (loading: boolean) => loading ? '…' : '—'

  // Distance (km) and training load have different units, so each gets its own single-axis chart.
  const dates = useMemo(() => trend?.history.map((item) => item.date) ?? [], [trend])
  const distanceChart = useMemo(() => ({
    animationDuration: 300,
    tooltip: tooltipStyle(),
    grid: { top: 12, left: 48, right: 16, bottom: 24 },
    xAxis: categoryAxis(dates, { formatter: (value: string) => value.slice(5) }),
    yAxis: valueAxis('km'),
    series: [{ name: 'Dystans [km]', type: 'bar', barMaxWidth: 12,
      itemStyle: { color: color(METRIC_COLOR.distance) },
      data: trend?.history.map((item) => item.distance_m.known_sum == null ? null : Math.round(item.distance_m.known_sum / 100) / 10) ?? [] }],
  }), [trend, dates])
  const loadChart = useMemo(() => ({
    animationDuration: 300,
    tooltip: tooltipStyle(),
    grid: { top: 12, left: 48, right: 16, bottom: 24 },
    xAxis: { ...categoryAxis(dates, { formatter: (value: string) => value.slice(5) }), boundaryGap: false, axisLine: axisLine() },
    yAxis: valueAxis('obciążenie'),
    series: [{ name: 'Obciążenie Garmin', type: 'line', smooth: false, connectNulls: false, symbolSize: 6, showSymbol: true,
      lineStyle: { width: 2, color: color(METRIC_COLOR.load) }, itemStyle: { color: color(METRIC_COLOR.load) },
      data: trend?.history.map((item) => item.training_load.known_sum) ?? [] }],
  }), [trend, dates])

  const syncText = freshness?.last_sync_status ? (SYNC_STATUS_LABEL[freshness.last_sync_status] ?? freshness.last_sync_status) : 'brak danych'
  return <>
    <PageHeader title="Dziś" subtitle={`Ostatni import: ${freshness?.last_import_utc ? new Date(freshness.last_import_utc).toLocaleString('pl-PL') : 'brak danych'} · synchronizacja: ${syncText}`}
      action={<SyncButton onFinished={refreshAfterSync} />} />
    {summaryReport.error && <ErrorState error={summaryReport.error} retry={retrySummary} />}
    <div className="today-toolbar">
      <span className="muted small">Zakres: {rangeText}</span>
      <div className="segmented" role="group" aria-label="Zakres danych">
        {[7, 30, 90].map((value) => <button key={value} type="button" aria-pressed={days === value} onClick={() => setDays(value)}>{value} dni</button>)}
      </div>
    </div>
    <div className="metric-grid">
      <MetricCard label="Aktywności" value={summary ? number.format(summary.summary.activities) : pendingText(summaryReport.loading)} note={`ostatnie ${days} dni`} icon="◷" />
      <MetricCard label="Dystans z FIT" value={summary ? distance(summary.summary.distance_m.known_sum) : pendingText(summaryReport.loading)} note={`${summary?.summary.distance_m.known_activities ?? 0} aktywności z danymi`} icon="↗" />
      <MetricCard label="Czas treningu" value={summary ? duration(summary.summary.timer_s.known_sum) : pendingText(summaryReport.loading)} note="pojedyncze sesje FIT" icon="◷" />
      <MetricCard label="Obciążenie 7:28" value={ratioText(ratio?.ratio ?? null)}
        note={ratio ? (ratio.ratio == null ? (RATIO_STATUS[ratio.ratio_status] ?? ratio.ratio_status) : `7 dni: ${loadText(ratio.acute_7d.training_load.known_sum)} · 28 dni: ${loadText(ratio.chronic_28d.training_load.known_sum)}`) : pendingText(loadReport.loading)}
        icon="⌁" />
    </div>
    <div className="today-row">
      <div className="today-main">
        <ChartCard eyebrow="TREND · 30 DNI" title="Dystans i obciążenie" note={<span className="muted small">{formatDate(trendRange[0])} – {formatDate(trendRange[1])}</span>}>
          {trend?.history.length
            ? <>
              <ChartFrame option={distanceChart} height={150} />
              <ChartFrame option={loadChart} height={120} />
            </>
            : <EmptyState title={trendReport.loading ? 'Wczytuję dane…' : trendReport.error ? 'Nie udało się wczytać wykresu' : 'Brak treningów w tym okresie'} text={trendReport.loading ? 'Za chwilę pokażę wykres.' : trendReport.error ? 'Spróbuj ponownie, gdy połączenie z lokalnym serwisem będzie działać.' : 'Uruchom synchronizację Garmin, aby pobrać treningi.'} />}
        </ChartCard>
        <Card className="detail-chart-card today-section">
          <div className="panel-heading"><div><p className="eyebrow">OSTATNIE</p><h2>Ostatnie treningi</h2></div><Link className="text-link" to="/trening/aktywnosci">Wszystkie →</Link></div>
          {recentReport.data?.items.length
            ? <div className="recent-list">{recentReport.data.items.map((item) => <ActivityLink item={item} key={item.activity_id} compact showFit />)}</div>
            : <EmptyState title={recentReport.loading ? 'Wczytuję aktywności…' : recentReport.error ? 'Nie udało się wczytać aktywności' : 'Nie ma jeszcze aktywności'} text={recentReport.loading ? ' ' : recentReport.error ? 'Spróbuj ponownie później.' : 'Po synchronizacji pojawią się tutaj treningi.'} />}
        </Card>
      </div>
      <div className="today-side">
        <Card className="detail-chart-card">
          <p className="eyebrow">PLAN</p><h2>Następny trening</h2>
          {nextWorkout
            ? <div className="next-workout"><strong>{nextWorkout.name || SPORT_LABEL[nextWorkout.sport] || 'Trening'}</strong><span>{formatDate(nextWorkout.local_date)} · {SPORT_LABEL[nextWorkout.sport] ?? nextWorkout.sport}</span></div>
            : <EmptyState title={workoutsReport.loading ? 'Wczytuję plan…' : workoutsReport.error ? 'Nie udało się wczytać planu' : 'Brak zaplanowanego treningu'} text={workoutsReport.loading ? ' ' : 'Najbliższe 30 dni jest puste.'} />}
          <Link className="text-link" to="/trening/plan">Otwórz plan →</Link>
          <div className="today-section">
            <p className="eyebrow">CEL GŁÓWNY</p>
            {primaryGoal
              ? <div className="goal-summary"><strong>{primaryGoal.event_name}</strong><span>{formatDate(primaryGoal.event_date)} · cel {duration(primaryGoal.target_time_s)}</span>
                <b>{goalDays == null ? '' : goalDays >= 0 ? `${goalDays} dni do startu` : `start ${Math.abs(goalDays)} dni temu`}</b></div>
              : <p className="muted small">Brak celu głównego. Cel ustawisz w Planie.</p>}
          </div>
        </Card>
        <Card className="detail-chart-card today-section">
          <div className="panel-heading"><div><p className="eyebrow">REGENERACJA · 7 DNI</p><h2>Zdrowie</h2></div><Link className="text-link" to="/zdrowie">Szczegóły →</Link></div>
          {RECOVERY_TILES.map(([key, label]) => {
            const metric = recoveryReport.data?.metrics.find((item) => item.key === key)
            return <div className="today-health-row" key={key}>
              <span>{label}</span>
              <strong>{metric ? recoveryMeanText(key, metric.mean) : pendingText(recoveryReport.loading)}</strong>
              <small>{metric ? `${metric.known_days} z ${metric.window_days} dni` : 'brak danych'}</small>
            </div>
          })}
        </Card>
      </div>
    </div>
    <details className="today-notes">
      <summary>Skąd te dane?</summary>
      <p className="data-note">Źródło: lokalna baza SQLite. Dane zostają na tym komputerze.</p>
      <p className="data-note">Ostatni import: {freshness?.last_import_utc ? new Date(freshness.last_import_utc).toLocaleString('pl-PL') : 'brak danych'} · ostatnia synchronizacja: {syncText}.</p>
      <p className="data-note">Brak pomiaru to kreska, nie zero. Iloraz 7:28 i pokrycie dni opisują dane, nie oceniają formy.</p>
    </details>
  </>
}
const LOAD_GROUPS: [string, string][] = [['all', 'Wszystkie'], ['running', 'Bieg'], ['crossfit', 'CrossFit'], ['walking', 'Spacery'], ['other', 'Inne']]
const RATIO_STATUS: Record<string, string> = {
  ok: 'wyliczony',
  incomplete_window: 'okno 28 dni nie jest w ostatniej kompletnej synchronizacji',
  missing_training_load: 'część aktywności nie ma obciążenia Garmin',
  no_load_in_chronic_window: 'brak zarejestrowanego obciążenia w 28 dniach',
}
const ratioText = (value: number | null) => value == null ? '—' : value.toFixed(2).replace('.', ',')
const loadText = (value: number | null) => value == null ? '—' : number.format(Math.round(value))

function LoadPage() {
  const [weeks, setWeeks] = useState(12)
  const { data: report, error, loading, retry } = useReport(() => api.load(weeks), weeks, 'Błąd odczytu obciążenia')
  const weeklyChart = useMemo(() => {
    const weeklyRows = report?.weekly ?? []
    return {
      animationDuration: 300,
      tooltip: tooltipStyle(),
      grid: plainGrid,
      xAxis: categoryAxis(weeklyRows.map((row) => row.week_start)),
      yAxis: valueAxis('obciążenie'),
      series: [{
        name: 'Obciążenie (znane wartości)', type: 'bar',
        data: weeklyRows.map((row) => ({
          value: row.groups.all.training_load.known_sum,
          itemStyle: { color: row.window_complete ? color(METRIC_COLOR.load) : color('border-strong') },
        })),
      }],
    }
  }, [report])
  const ratioChart = useMemo(() => {
    const days = report?.daily_rolling ?? []
    return {
      animationDuration: 300,
      tooltip: tooltipStyle(),
      grid: plainGrid,
      xAxis: categoryAxis(days.map((day) => day.date)),
      yAxis: valueAxis('iloraz'),
      series: [{
        name: 'Iloraz 7:28 (wszystkie)', type: 'line', connectNulls: false, symbolSize: 6, showSymbol: true,
        lineStyle: { width: 2, color: color(METRIC_COLOR.ratio) }, itemStyle: { color: color(METRIC_COLOR.ratio) },
        data: days.map((day) => day.groups.all.ratio),
      }],
    }
  }, [report])
  return <>
    <PageHeader title="Obciążenie treningowe" subtitle="Okna 7 i 28 dni, tygodnie i iloraz 7:28. To opis danych, nie ocena ani zalecenie." action={
      <label className="check-row">Tygodnie <select value={weeks} onChange={(event) => setWeeks(Number(event.target.value))} disabled={loading}>
        <option value={4}>4</option><option value={12}>12</option><option value={26}>26</option><option value={52}>52</option>
      </select></label>
    } />
    {error && <ErrorState error={error} retry={retry} />}
    {loading && !report && <Card><p className="muted">Wczytuję obciążenie…</p></Card>}
    {report && <>
      <div className="metric-grid">
        {LOAD_GROUPS.map(([key, label]) => {
          const group = report.latest.groups[key]
          const status = RATIO_STATUS[group.ratio_status] ?? group.ratio_status
          return <MetricCard key={key} label={`Iloraz 7:28 · ${label}`} value={ratioText(group.ratio)}
            note={group.ratio == null ? status : `7 dni: ${loadText(group.acute_7d.training_load.known_sum)} · 28 dni: ${loadText(group.chronic_28d.training_load.known_sum)}`}
            icon="⌁" />
        })}
      </div>
      <div className="detail-grid">
        <Card className="detail-chart-card">
          <div className="panel-heading"><div><p className="eyebrow">TYGODNIE</p><h2>Obciążenie Garmin</h2></div><span className="muted small">szare = okno niekompletne</span></div>
          {report.weekly.some((row) => row.groups.all.training_load.known_sum != null)
            ? <ChartFrame option={weeklyChart} />
            : <EmptyState title="Brak obciążenia" text="W wybranym zakresie nie ma aktywności z wartością obciążenia." />}
        </Card>
        <Card className="detail-chart-card">
          <div className="panel-heading"><div><p className="eyebrow">ILORAZ</p><h2>Iloraz 7:28 w czasie</h2></div><span className="muted small">puste = brak wyniku</span></div>
          {report.daily_rolling.some((day) => day.groups.all.ratio != null)
            ? <ChartFrame option={ratioChart} />
            : <EmptyState title="Brak ilorazu" text={RATIO_STATUS[report.latest.groups.all.ratio_status] ?? 'Brak kompletnych danych do wyliczenia.'} />}
        </Card>
        <Card className="fit-source-card">
          <div className="panel-heading"><div><p className="eyebrow">JAK CZYTAĆ</p><h2>Definicje</h2></div></div>
          <p className="data-note">{report.latest.groups.all.ratio_reading}</p>
          {Object.entries(report.definitions).map(([key, text]) => <p className="data-note" key={key}><b>{key}:</b> {text}</p>)}
          {report.unknown_local_date_activities > 0 && <p className="data-note">Aktywności bez daty lokalnej (poza wykresami): {report.unknown_local_date_activities}.</p>}
        </Card>
      </div>
    </>}
  </>
}

const EFFICIENCY_SCOPES: [EfficiencyScope, string][] = [['outdoor', 'Bieg na zewnątrz'], ['treadmill', 'Bieżnia'], ['all', 'Bieg ogółem']]
const EFFICIENCY_SCOPE_OF_SESSION: Record<EfficiencyScope, string[]> = { outdoor: ['outdoor'], treadmill: ['treadmill'], all: ['outdoor', 'treadmill'] }
const EFFICIENCY_REASON: Record<string, string> = {
  unspecified_category: 'kategoria biegu nieokreślona',
  missing_time: 'brak czasu ruchu',
  missing_distance: 'brak dystansu',
  missing_heart_rate: 'brak średniego tętna',
  not_single_fit_session: 'nie ma dokładnie jednej sesji FIT',
  too_short_time: 'czas ruchu poniżej 20 min',
  too_short_distance: 'dystans poniżej 3 km',
}
const TREND_REASON: Record<string, string> = {
  incomplete_window: 'okno 56 dni nie jest w ostatniej kompletnej synchronizacji',
  insufficient_samples: 'za mało sesji w oknie (minimum 4)',
}
const EFFICIENCY_DEFINITION_LABEL: Record<string, string> = {
  efficiency: 'Wskaźnik efektywności', speed: 'Prędkość', trend: 'Trend', scopes: 'Zakresy', missing: 'Brakujące dane', limits: 'Ograniczenia',
}
const SESSION_TYPE: Record<string, string> = { outdoor: 'Na zewnątrz', treadmill: 'Bieżnia', unspecified: 'Nieokreślony' }
const efficiencyText = (value: number | null) => value == null ? '—' : value.toFixed(2).replace('.', ',')
const paceText = (seconds: number | null) => {
  if (seconds == null) return '—'
  const total = Math.round(seconds)
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`
}
const speedText = (kmh: number | null, pace: number | null, unit: 'kmh' | 'pace') => unit === 'kmh'
  ? (kmh == null ? '—' : `${number.format(kmh)} km/h`)
  : (pace == null ? '—' : `${paceText(pace)} min/km`)
const percentText = (value: number | null) => value == null ? '—' : `${value > 0 ? '+' : ''}${value.toFixed(1).replace('.', ',')} %`

function EfficiencyPage() {
  const [weeks, setWeeks] = useState(12)
  const [scope, setScope] = useState<EfficiencyScope>('outdoor')
  const [unit, setUnit] = useState<'kmh' | 'pace'>(() => {
    try { return window.localStorage.getItem('efficiencySpeedUnit') === 'pace' ? 'pace' : 'kmh' } catch { return 'kmh' }
  })
  const { data: report, error, loading, retry } = useReport(() => api.efficiency(weeks), weeks, 'Błąd odczytu efektywności')
  const changeUnit = (value: 'kmh' | 'pace') => {
    setUnit(value)
    try { window.localStorage.setItem('efficiencySpeedUnit', value) } catch { /* storage unavailable: keep in memory */ }
  }
  const group = report?.groups[scope]
  const efficiencyChart = useMemo(() => {
    const rows = group?.weekly ?? []
    return {
      animationDuration: 300,
      tooltip: tooltipStyle(),
      grid: plainGrid,
      xAxis: categoryAxis(rows.map((row) => row.week_start)),
      yAxis: valueAxis('m/min na 1 bpm', { scale: true }),
      series: [{
        name: 'Mediana wskaźnika efektywności', type: 'line', connectNulls: false,
        lineStyle: { width: 2, color: color(METRIC_COLOR.efficiency) }, itemStyle: { color: color(METRIC_COLOR.efficiency) },
        data: rows.map((row) => ({
          value: row.median_efficiency,
          itemStyle: { color: row.window_complete ? color(METRIC_COLOR.efficiency) : color('border-strong') },
        })),
      }],
    }
  }, [group])
  const speedChart = useMemo(() => {
    const rows = group?.weekly ?? []
    const values = rows.map((row) => unit === 'kmh' ? row.median_speed_kmh : row.median_pace_s_per_km)
    return {
      animationDuration: 300,
      tooltip: tooltipStyle(),
      grid: plainGrid,
      xAxis: categoryAxis(rows.map((row) => row.week_start)),
      yAxis: valueAxis(unit === 'kmh' ? 'km/h' : 'min/km', { scale: true,
        axisLabel: tickLabel({ formatter: (value: number) => unit === 'kmh' ? String(value) : paceText(value) }) }),
      series: [{
        name: unit === 'kmh' ? 'Mediana prędkości [km/h]' : 'Mediana tempa [min/km]', type: 'line', connectNulls: false,
        lineStyle: { width: 2, color: color(METRIC_COLOR.speed) }, itemStyle: { color: color(METRIC_COLOR.speed) }, data: values,
      }],
    }
  }, [group, unit])
  const sessions = (report?.sessions ?? []).filter((item) => EFFICIENCY_SCOPE_OF_SESSION[scope].includes(item.scope)).slice().reverse()
  return <>
    <PageHeader title="Efektywność biegu" subtitle="Prędkość przy danym tętnie w porównywalnych sesjach. To opis danych, nie ocena formy." action={
      <div className="check-row">
        <label>Tygodnie <select value={weeks} onChange={(event) => setWeeks(Number(event.target.value))} disabled={loading}>
          <option value={4}>4</option><option value={12}>12</option><option value={26}>26</option><option value={52}>52</option>
        </select></label>
        <label>Jednostki <select value={unit} onChange={(event) => changeUnit(event.target.value as 'kmh' | 'pace')}>
          <option value="kmh">km/h</option><option value="pace">min/km</option>
        </select></label>
        <label>Zakres <select value={scope} onChange={(event) => setScope(event.target.value as EfficiencyScope)}>
          {EFFICIENCY_SCOPES.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select></label>
      </div>
    } />
    {error && <ErrorState error={error} retry={retry} />}
    {loading && !report && <Card><p className="muted">Wczytuję efektywność…</p></Card>}
    {report && group && <>
      <div className="metric-grid">
        <MetricCard label={`Wskaźnik efektywności · ${group.label}`} value={efficiencyText(group.summary.median_efficiency)}
          note={`mediana z ${group.summary.sessions} sesji w ${report.weeks} tyg.`} icon="⌁" />
        <MetricCard label="Prędkość (mediana)" value={speedText(group.summary.median_speed_kmh, group.summary.median_pace_s_per_km, unit)}
          note={group.summary.median_avg_hr_bpm == null ? 'brak tętna w wynikach' : `mediana tętna ${number.format(group.summary.median_avg_hr_bpm)} bpm`} icon="⇢" />
        <MetricCard label="Zmiana w ostatnich 28 dniach" value={percentText(group.trend.change_pct)}
          note={group.trend.reason ? (TREND_REASON[group.trend.reason] ?? group.trend.reason)
            : `ostatnie 28 dni: ${group.trend.recent_28d.sessions} sesji · poprzednie 28 dni: ${group.trend.previous_28d.sessions}`} icon="↗" />
      </div>
      <div className="detail-grid">
        <Card className="detail-chart-card">
          <div className="panel-heading"><div><p className="eyebrow">TYGODNIE</p><h2>Wskaźnik efektywności</h2></div><span className="muted small">szare = okno niekompletne</span></div>
          {group.weekly.some((row) => row.median_efficiency != null)
            ? <ChartFrame option={efficiencyChart} />
            : <EmptyState title="Brak porównywalnych sesji" text="W wybranym zakresie nie ma sesji spełniających kryteria." />}
        </Card>
        <Card className="detail-chart-card">
          <div className="panel-heading"><div><p className="eyebrow">TYGODNIE</p><h2>{unit === 'kmh' ? 'Prędkość [km/h]' : 'Tempo [min/km]'}</h2></div></div>
          {group.weekly.some((row) => row.median_speed_kmh != null)
            ? <ChartFrame option={speedChart} />
            : <EmptyState title="Brak prędkości" text="W wybranym zakresie nie ma sesji spełniających kryteria." />}
        </Card>
        <Card className="activity-table-card">
          <div className="panel-heading"><div><p className="eyebrow">SESJE</p><h2>{group.label}</h2></div><span className="muted small">{sessions.length} sesji w zakresie</span></div>
          {sessions.length
            ? <div className="table-scroll"><table><thead><tr><th>Data</th><th>Typ</th><th>Dystans [km]</th><th>Czas ruchu</th><th>{unit === 'kmh' ? 'Prędkość [km/h]' : 'Tempo [min/km]'}</th><th>Średnie tętno [bpm]</th><th>Wskaźnik efektywności</th><th>Uwzględniona w wyniku</th><th>Powód wykluczenia</th></tr></thead>
              <tbody>{sessions.map((item) => <tr key={item.activity_id}>
                <td><Link to={`/trening/aktywnosci/${item.activity_id}`}>{formatDate(item.local_date)}</Link></td>
                <td>{SESSION_TYPE[item.scope] ?? item.scope}</td>
                <td>{item.distance_km == null ? '—' : number.format(item.distance_km)}</td>
                <td>{item.moving_s == null ? '—' : preciseDuration(item.moving_s)}</td>
                <td>{unit === 'kmh' ? (item.speed_kmh == null ? '—' : number.format(item.speed_kmh)) : paceText(item.pace_s_per_km)}</td>
                <td>{item.avg_hr_bpm == null ? '—' : number.format(item.avg_hr_bpm)}</td>
                <td>{efficiencyText(item.efficiency)}</td>
                <td>{item.included ? 'tak' : 'nie'}</td>
                <td>{item.exclusion_reason ? (EFFICIENCY_REASON[item.exclusion_reason] ?? item.exclusion_reason) : '—'}</td>
              </tr>)}</tbody></table></div>
            : <EmptyState title="Brak sesji" text="Brak biegów w wybranym zakresie dat." />}
        </Card>
        <Card className="fit-source-card">
          <div className="panel-heading"><div><p className="eyebrow">JAK CZYTAĆ</p><h2>Definicje i kryteria</h2></div></div>
          <p className="data-note"><b>Kryteria porównywalności:</b> czas ruchu co najmniej {Math.round(report.criteria.min_moving_s / 60)} min, dystans co najmniej {(report.criteria.min_distance_m / 1000).toFixed(0)} km, dokładnie jedna sesja FIT, obecne tętno.</p>
          {Object.entries(report.definitions).map(([key, text]) => <p className="data-note" key={key}><b>{EFFICIENCY_DEFINITION_LABEL[key] ?? key}:</b> {text}</p>)}
          {Object.keys(report.exclusion_counts).length > 0 && <p className="data-note"><b>Wykluczone w zakresie dat:</b> {Object.entries(report.exclusion_counts).map(([key, count]) => `${EFFICIENCY_REASON[key] ?? key}: ${count}`).join('; ')}.</p>}
          {report.unknown_local_date_activities > 0 && <p className="data-note">Aktywności bez daty lokalnej (poza wynikami): {report.unknown_local_date_activities}.</p>}
        </Card>
      </div>
    </>}
  </>
}

const DECOUPLING_REASON: Record<string, string> = {
  unspecified_category: 'kategoria biegu nieokreślona',
  missing_time: 'brak czasu ruchu',
  not_single_fit_session: 'nie ma dokładnie jednej sesji FIT',
  too_short_time: 'czas ruchu poniżej 30 min',
  no_samples: 'brak próbek FIT',
  sample_gap: 'przerwa w próbkach dłuższa niż 10 s',
  insufficient_samples: 'za mało próbek z prędkością i tętnem (poniżej 80 % czasu)',
}
const DECOUPLING_DEFINITION_LABEL: Record<string, string> = {
  decoupling: 'Dekuplaż', efficiency: 'Wskaźnik efektywności', halves: 'Połowy sesji', coverage: 'Pokrycie próbkami', missing: 'Brakujące dane', limits: 'Ograniczenia',
}
const WEEK_REASON: Record<string, string> = {
  insufficient_samples: 'za mało sesji w tygodniu (minimum 4)',
  no_sessions: 'brak uwzględnionych sesji',
}

function DecouplingPage() {
  const [weeks, setWeeks] = useState(12)
  const [scope, setScope] = useState<EfficiencyScope>('outdoor')
  const { data: report, error, loading, retry } = useReport(() => api.decoupling(weeks), weeks, 'Błąd odczytu dekuplażu')
  const group = report?.groups[scope]
  const weeklyChart = useMemo(() => {
    const rows = group?.weekly ?? []
    return {
      animationDuration: 300,
      tooltip: tooltipStyle(),
      grid: plainGrid,
      xAxis: categoryAxis(rows.map((row) => row.week_start)),
      yAxis: valueAxis('%'),
      series: [{
        name: 'Mediana dekuplażu [%]', type: 'line', connectNulls: false,
        lineStyle: { width: 2, color: color(METRIC_COLOR.efficiency) }, itemStyle: { color: color(METRIC_COLOR.efficiency) },
        data: rows.map((row) => ({
          value: row.median_decoupling_pct,
          itemStyle: { color: row.window_complete ? color(METRIC_COLOR.efficiency) : color('border-strong') },
        })),
      }],
    }
  }, [group])
  const sessions = (report?.sessions ?? []).filter((item) => EFFICIENCY_SCOPE_OF_SESSION[scope].includes(item.scope)).slice().reverse()
  const included = sessions.filter((item) => item.included).length
  return <>
    <PageHeader title="Dekuplaż tlenowy" subtitle="Czy tempo przy tym samym tętnie spada w drugiej połowie sesji. To opis danych, nie ocena formy." action={
      <div className="check-row">
        <label>Tygodnie <select value={weeks} onChange={(event) => setWeeks(Number(event.target.value))} disabled={loading}>
          <option value={4}>4</option><option value={12}>12</option><option value={26}>26</option><option value={52}>52</option>
        </select></label>
        <label>Zakres <select value={scope} onChange={(event) => setScope(event.target.value as EfficiencyScope)}>
          {EFFICIENCY_SCOPES.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select></label>
      </div>
    } />
    {error && <ErrorState error={error} retry={retry} />}
    {loading && !report && <Card><p className="muted">Wczytuję dekuplaż…</p></Card>}
    {report && group && <>
      <div className="metric-grid">
        <MetricCard label={`Mediana dekuplażu · ${group.label}`} value={percentText(group.summary.median_decoupling_pct)}
          note={`z ${group.summary.sessions} uwzględnionych sesji w ${report.weeks} tyg.`} icon="◐" />
        <MetricCard label="Sesje uwzględnione" value={`${included} z ${sessions.length}`}
          note={`minimum ${Math.round(report.criteria.min_moving_s / 60)} min czasu ruchu`} icon="▤" />
        <MetricCard label="Tygodnie z wynikiem" value={`${group.weekly.filter((row) => row.median_decoupling_pct != null).length} z ${group.weekly.length}`}
          note={`minimum ${report.criteria.min_week_samples} sesje w tygodniu`} icon="▦" />
      </div>
      <div className="detail-grid">
        <Card className="detail-chart-card">
          <div className="panel-heading"><div><p className="eyebrow">TYGODNIE</p><h2>Mediana dekuplażu</h2></div><span className="muted small">szare = okno niekompletne · dodatnia = spadek w 2. połowie</span></div>
          {group.weekly.some((row) => row.median_decoupling_pct != null)
            ? <ChartFrame option={weeklyChart} />
            : <EmptyState title="Brak wyniku" text="W wybranym zakresie nie ma sesji spełniających kryteria w żadnym tygodniu." />}
        </Card>
        <Card className="fit-source-card">
          <div className="panel-heading"><div><p className="eyebrow">TYGODNIE</p><h2>Powody braku wyniku</h2></div></div>
          {group.weekly.filter((row) => row.reason).length
            ? group.weekly.filter((row) => row.reason).map((row) => <p className="data-note" key={row.week_start}><b>{formatDate(row.week_start)}:</b> {WEEK_REASON[row.reason ?? ''] ?? row.reason}</p>)
            : <p className="data-note">Każdy tydzień ma wynik.</p>}
        </Card>
        <Card className="activity-table-card">
          <div className="panel-heading"><div><p className="eyebrow">SESJE</p><h2>{group.label}</h2></div><span className="muted small">{sessions.length} sesji w zakresie</span></div>
          {sessions.length
            ? <div className="table-scroll"><table><thead><tr><th>Data</th><th>Typ</th><th>Czas ruchu</th><th>Próbki</th><th>Efektywność 1. połowy</th><th>Efektywność 2. połowy</th><th>Dekuplaż [%]</th><th>Uwzględniona w wyniku</th><th>Powód wykluczenia</th></tr></thead>
              <tbody>{sessions.map((item) => <tr key={item.activity_id}>
                <td><Link to={`/trening/aktywnosci/${item.activity_id}`}>{formatDate(item.local_date)}</Link></td>
                <td>{SESSION_TYPE[item.scope] ?? item.scope}</td>
                <td>{item.moving_s == null ? '—' : preciseDuration(item.moving_s)}</td>
                <td>{number.format(item.samples)}</td>
                <td>{efficiencyText(item.first_half_efficiency)}</td>
                <td>{efficiencyText(item.second_half_efficiency)}</td>
                <td>{item.decoupling_pct == null ? '—' : item.decoupling_pct.toFixed(1).replace('.', ',')}</td>
                <td>{item.included ? 'tak' : 'nie'}</td>
                <td>{item.exclusion_reason ? (DECOUPLING_REASON[item.exclusion_reason] ?? item.exclusion_reason) : '—'}</td>
              </tr>)}</tbody></table></div>
            : <EmptyState title="Brak sesji" text="Brak biegów w wybranym zakresie dat." />}
        </Card>
        <Card className="fit-source-card">
          <div className="panel-heading"><div><p className="eyebrow">JAK CZYTAĆ</p><h2>Definicje i kryteria</h2></div></div>
          <p className="data-note"><b>Kryteria:</b> czas ruchu co najmniej {Math.round(report.criteria.min_moving_s / 60)} min, dokładnie jedna sesja FIT, przerwy w próbkach do {report.criteria.max_sample_gap_s} s, pokrycie prędkością i tętnem co najmniej {Math.round(report.criteria.min_coverage * 100)} %.</p>
          {Object.entries(report.definitions).map(([key, text]) => <p className="data-note" key={key}><b>{DECOUPLING_DEFINITION_LABEL[key] ?? key}:</b> {text}</p>)}
          {Object.keys(report.exclusion_counts).length > 0 && <p className="data-note"><b>Wykluczone w zakresie dat:</b> {Object.entries(report.exclusion_counts).map(([key, count]) => `${DECOUPLING_REASON[key] ?? key}: ${count}`).join('; ')}.</p>}
          {report.unknown_local_date_activities > 0 && <p className="data-note">Aktywności bez daty lokalnej (poza wynikami): {report.unknown_local_date_activities}.</p>}
        </Card>
      </div>
    </>}
  </>
}

const RECOVERY_SOURCE: Record<string, string> = {
  hrv: 'HRV', sleep: 'Sen', daily_summary: 'Podsumowanie dnia', body_battery: 'Body Battery', stress: 'Stres', vo2max: 'VO2max',
}
const RECOVERY_DAILY_COLUMNS: [string, string][] = [
  ['hrv_night_ms', 'HRV nocne [ms]'], ['hrv_weekly_ms', 'HRV tygodniowe [ms]'],
  ['hrv_baseline_low_ms', 'Baseline HRV dolna [ms]'], ['hrv_baseline_upper_ms', 'Baseline HRV górna [ms]'],
  ['sleep_s', 'Sen [h]'], ['sleep_score', 'Wynik snu'], ['resting_hr_bpm', 'Tętno spoczynkowe [bpm]'],
  ['body_battery_charged', 'Body Battery naładowanie'], ['body_battery_drained', 'Body Battery rozładowanie'],
  ['stress_avg', 'Średni stres'],
]
const recoveryValue = (key: string, value: number | null) => {
  if (value == null) return '—'
  return key === 'sleep_s' ? (value / 3600).toFixed(1).replace('.', ',') : number.format(value)
}
// Multi-series charts on this page: the legend is needed, so it is added here on top of the shared axes.
const recoveryChartBase = () => ({
  animationDuration: 300,
  tooltip: tooltipStyle(),
  grid: { top: 44, left: 8, right: 16, bottom: 12, containLabel: true },
  legend: { type: 'scroll' as const, top: 0, left: 0, right: 0, textStyle: { color: color('text-muted'), fontSize: 12 } },
})

function RecoveryPage() {
  const [days, setDays] = useState(7)
  const { data: report, error, loading, retry } = useReport(() => api.recoveryDashboard(days), days, 'Błąd odczytu regeneracji')
  const dates = useMemo(() => (report?.daily ?? []).map((row) => row.date), [report])
  const series = (key: string, scale = 1) => (report?.daily ?? []).map((row) => row.values[key] == null ? null : Number(row.values[key]) / scale)
  const chart = (name: string, lines: { label: string; data: (number | null)[]; color: string; dashed?: boolean }[], unit: string) => ({
    ...recoveryChartBase(),
    xAxis: categoryAxis(dates),
    yAxis: valueAxis(unit, { scale: true }),
    series: lines.map((line) => ({ name: line.label, type: 'line', connectNulls: false, showSymbol: true, symbolSize: 5,
      lineStyle: { width: 2, color: line.color, type: line.dashed ? 'dashed' : 'solid' }, itemStyle: { color: line.color }, data: line.data })),
    title: { text: name, show: false },
  })
  const hrvOption = chart('HRV', [
    { label: 'HRV nocne [ms]', data: series('hrv_night_ms'), color: color(METRIC_COLOR.hrv) },
    { label: 'HRV tygodniowe [ms]', data: series('hrv_weekly_ms'), color: color('accent-light') },
    { label: 'Baseline dolna', data: series('hrv_baseline_low_ms'), color: color('border-strong'), dashed: true },
    { label: 'Baseline górna', data: series('hrv_baseline_upper_ms'), color: color('border-strong'), dashed: true },
  ], 'ms')
  const sleepOption = chart('Sen', [
    { label: 'Czas snu [h]', data: series('sleep_s', 3600), color: color(METRIC_COLOR.sleep) },
  ], 'h')
  const batteryOption = chart('Body Battery', [
    { label: 'Naładowanie', data: series('body_battery_charged'), color: color('accent') },
    { label: 'Rozładowanie', data: series('body_battery_drained'), color: color('amber') },
  ], 'pkt')
  const stressOption = chart('Stres', [
    { label: 'Średni stres', data: series('stress_avg'), color: color(METRIC_COLOR.stress) },
  ], 'pkt')
  const metricByKey = (key: string) => report?.metrics.find((m) => m.key === key)
  const card = (key: string, label: string, value: (m: RecoveryMetric) => string) => {
    const m = metricByKey(key)
    return <MetricCard key={key} label={label} value={m ? value(m) : '—'}
      note={m ? `${m.known_days} z ${m.window_days} dni · ${RECOVERY_SOURCE[m.source] ?? m.source}` : 'brak danych'} icon="♥" />
  }
  const hasAny = report?.metrics.some((m) => m.known_days > 0)
  return <>
    <PageHeader title="Regeneracja" subtitle="Wartości Garmin z lokalnej bazy, z pokryciem dni. Brak pomiaru to brak, nie zero. To opis, nie ocena gotowości." action={
      <label className="check-row">Dni <select value={days} onChange={(event) => setDays(Number(event.target.value))} disabled={loading}>
        <option value={7}>7</option><option value={30}>30</option>
      </select></label>
    } />
    {error && <ErrorState error={error} retry={retry} />}
    {loading && !report && <Card><p className="muted">Wczytuję regenerację…</p></Card>}
    {report && <>
      {!hasAny && <Card><EmptyState title="Brak danych regeneracji" text="W wybranym oknie nie ma zapisanych wartości. Uruchom synchronizację regeneracji." /></Card>}
      <div className="metric-grid">
        {card('hrv_night_ms', 'HRV nocne · średnia', (m) => m.mean == null ? '—' : `${number.format(m.mean)} ms`)}
        {card('sleep_s', 'Sen · średnia', (m) => m.mean == null ? '—' : `${(m.mean / 3600).toFixed(1).replace('.', ',')} h`)}
        {card('resting_hr_bpm', 'Tętno spoczynkowe · średnia', (m) => m.mean == null ? '—' : `${number.format(m.mean)} bpm`)}
        {card('body_battery_charged', 'Body Battery · naładowanie', (m) => m.mean == null ? '—' : number.format(m.mean))}
        {card('stress_avg', 'Stres · średni', (m) => m.mean == null ? '—' : number.format(m.mean))}
      </div>
      <div className="detail-grid">
        <Card className="detail-chart-card">
          <div className="panel-heading"><div><p className="eyebrow">HRV</p><h2>HRV i baseline Garmin</h2></div><span className="muted small">przerwy = brak pomiaru</span></div>
          <ChartFrame option={hrvOption} />
        </Card>
        <Card className="detail-chart-card">
          <div className="panel-heading"><div><p className="eyebrow">SEN</p><h2>Czas snu</h2></div></div>
          <ChartFrame option={sleepOption} />
        </Card>
        <Card className="detail-chart-card">
          <div className="panel-heading"><div><p className="eyebrow">BODY BATTERY</p><h2>Naładowanie i rozładowanie</h2></div></div>
          <ChartFrame option={batteryOption} />
        </Card>
        <Card className="detail-chart-card">
          <div className="panel-heading"><div><p className="eyebrow">STRES</p><h2>Średni poziom stresu</h2></div></div>
          <ChartFrame option={stressOption} />
        </Card>
        <Card className="activity-table-card">
          <div className="panel-heading"><div><p className="eyebrow">DZIENNIE</p><h2>Wartości dzień po dniu</h2></div><span className="muted small">— = brak pomiaru</span></div>
          <div className="table-scroll"><table><thead><tr><th>Data</th>{RECOVERY_DAILY_COLUMNS.map(([, label]) => <th key={label}>{label}</th>)}</tr></thead>
            <tbody>{[...report.daily].reverse().map((row) => <tr key={row.date}><td>{formatDate(row.date)}</td>
              {RECOVERY_DAILY_COLUMNS.map(([key]) => <td key={key}>{recoveryValue(key, row.values[key] ?? null)}</td>)}</tr>)}</tbody></table></div>
          {report.vo2max_points.length > 0 && <>
            <p className="data-note"><b>VO2max</b> (osobno dla każdego sportu, bez mieszania kanałów):</p>
            <div className="table-scroll"><table><thead><tr><th>Data</th><th>Kanał</th><th>VO2max [ml/kg/min]</th></tr></thead>
              <tbody>{[...report.vo2max_points].reverse().map((point) => <tr key={`${point.date}-${point.series}`}><td>{formatDate(point.date)}</td><td>{point.series}</td><td>{number.format(point.value)}</td></tr>)}</tbody></table></div>
          </>}
        </Card>
        <Card className="fit-source-card">
          <div className="panel-heading"><div><p className="eyebrow">ŹRÓDŁA</p><h2>Ostatnia synchronizacja</h2></div></div>
          <p className="data-note">{report.last_sync_utc ? `Ostatni przebieg: ${report.last_sync_utc}` : 'Brak zapisanego przebiegu synchronizacji regeneracji.'}</p>
          {report.last_sync_chunks.map((item) => <p className="data-note" key={`${item.source}-${item.status}`}><b>{RECOVERY_SOURCE[item.source] ?? item.source}:</b> {item.status} ({item.chunks})</p>)}
          {Object.entries(report.definitions).map(([key, text]) => <p className="data-note" key={key}><b>{key}:</b> {text}</p>)}
        </Card>
      </div>
    </>}
    <ZonesSection refreshToken={report?.last_sync_utc ?? null} />
  </>
}

const ZONE_SPORT_LABEL: Record<string, string> = { RUNNING: 'Bieg', WALKING: 'Spacer', DEFAULT: 'Pozostałe (domyślna)' }
const ZONE_REFERENCE_LABEL: Record<string, string> = { observed_snapshot: 'zaobserwowana konfiguracja' }
const ZONE_REASON_LABEL: Record<string, string> = {
  before_first_zone_sync: 'aktywność sprzed pierwszej synchronizacji stref',
  no_zone_snapshot: 'brak zapisanej konfiguracji stref',
  change_window_between_syncs: 'konfiguracja mogła się zmienić między synchronizacjami',
  after_last_zone_sync: 'aktywność po ostatniej synchronizacji stref',
  activity_start_unknown: 'brak czasu startu aktywności',
  zone_reference_unknown: 'nieznana konfiguracja w czasie aktywności',
  garmin_zone_values_missing: 'brak czasów stref Garmin',
  garmin_zone_values_incomplete: 'niepełne czasy stref Garmin',
  no_fit_session: 'brak sesji FIT',
  multiple_fit_sessions: 'więcej niż jedna sesja FIT',
  fit_timer_windows_unavailable: 'nie można odtworzyć aktywnego czasu z FIT',
  no_fit_samples: 'brak próbek tętna w FIT',
  fit_sample_gaps: 'przerwy w próbkach FIT',
  fit_coverage_unavailable: 'brak danych o pokryciu próbkami',
  zone_boundaries_not_proven: 'granice stref nieudowodnione',
  single_zone_observation: 'konfiguracja zaobserwowana tylko w jednej synchronizacji',
}
const ZONE_FLAG_LABEL: Record<string, string> = {
  zone_sum_exceeds_active_time: 'suma czasów stref przekracza czas aktywny',
  possible_milliseconds: 'możliwe milisekundy zamiast sekund',
  negative_zone_time: 'ujemny czas w strefie',
  zone_time_not_numeric: 'czas strefy nie jest liczbą',
  floor_out_of_range: 'granica strefy poza zakresem 0–300 bpm',
  floors_not_increasing: 'granice stref nie rosną',
}
const ZONE_SECONDS: [string, string][] = [['z1_s', 'Strefa 1'], ['z2_s', 'Strefa 2'], ['z3_s', 'Strefa 3'], ['z4_s', 'Strefa 4'], ['z5_s', 'Strefa 5']]
const zoneReasonText = (reason: string | null | undefined) => reason ? (ZONE_REASON_LABEL[reason] ?? reason) : ''
const zoneReasonsText = (reasons: string[]) => reasons.map((reason) => ZONE_REASON_LABEL[reason] ?? reason).join(' · ')
const signedSeconds = (value: number) => `${value > 0 ? '+' : ''}${number.format(value)} s`
const signedPoints = (value: number) => `${value > 0 ? '+' : ''}${number.format(value)} p.p.`
const snapshotFloors = (snapshot: ZoneSnapshot) => [snapshot.z1_floor, snapshot.z2_floor, snapshot.z3_floor, snapshot.z4_floor, snapshot.z5_floor]

// Zone ranges on one bpm axis: one bar per zone in its colour, range written on the right.
// Only the configuration in force is available from the API.
function ZoneConfigChart({ profile }: { profile: ZoneSnapshot }) {
  const option = useMemo(() => {
    const floors = snapshotFloors(profile)
    const uppers: (number | null)[] = floors.map((_floor, index) => index < 4 ? floors[index + 1] - 1 : profile.max_hr)
    const axisMin = Math.max(0, floors[0] - 10)
    const axisMax = Math.max(profile.max_hr ?? 0, floors[4]) + 10
    const rangeText = (index: number) => uppers[index] == null ? `od ${number.format(floors[index])} bpm` : `${number.format(floors[index])}–${number.format(uppers[index] ?? 0)} bpm`
    return {
      animationDuration: 300,
      tooltip: { trigger: 'item', backgroundColor: color('text'), borderWidth: 0, textStyle: { color: color('surface') },
        formatter: (raw: unknown) => { const index = (raw as { dataIndex: number }).dataIndex; return `${ZONE_ROWS[index]} – ${ZONE_NAMES[index]}: ${rangeText(index)}` } },
      grid: { top: 8, left: 8, right: 96, bottom: 24, containLabel: true },
      xAxis: { type: 'value', min: axisMin, max: axisMax, name: 'bpm', nameTextStyle: { color: color('text-muted'), fontSize: 12 }, axisLabel: { color: color('text-muted'), fontSize: 12 }, splitLine: { lineStyle: { color: color('border-soft') } } },
      yAxis: { type: 'category', inverse: true, data: ZONE_ROWS.map((label, index) => `${label} – ${ZONE_NAMES[index]}`), axisLabel: { color: color('text'), fontSize: 12, fontWeight: 700 }, axisTick: { show: false }, axisLine: { show: false } },
      series: [
        { name: 'offset', type: 'bar', stack: 'obecne', silent: true, itemStyle: { color: 'transparent' }, data: floors },
        { name: 'Obecne', type: 'bar', stack: 'obecne', barMaxWidth: 16,
          label: { show: true, position: 'right', color: color('text'), fontSize: 12, formatter: (raw: unknown) => rangeText((raw as { dataIndex: number }).dataIndex) },
          data: floors.map((floor, index) => ({ value: (uppers[index] ?? axisMax) - floor + (uppers[index] == null ? 0 : 1), itemStyle: { color: color(ZONE_TOKENS[index]), borderRadius: 6 } })) },
      ],
    }
  }, [profile])
  return <ChartFrame option={option} height={210} />
}

function ZonesSection({ refreshToken }: { refreshToken: string | null }) {
  const [range] = useState(() => recentRange(30))
  const { data, error, loading, retry } = useReport(async () => {
    const [profiles, history, quality] = await Promise.all([api.zoneProfiles(), api.zoneHistory(20), api.zoneQuality(range[0], range[1])])
    return { profiles: profiles.items, history: history.items, quality }
  }, `${range.join('|')}|${refreshToken ?? ''}`, 'Błąd odczytu stref tętna')
  const history = data?.history ?? []
  const quality = data?.quality
  const compared = history.filter((item) => item.rest_vs_fit.status === 'compared')
  return <section className="zones-section" aria-labelledby="zones-title">
    <div className="panel-heading"><div><p className="eyebrow">STREFY</p><h2 id="zones-title">Strefy tętna i jakość danych</h2></div><span className="muted small">jakość: {formatDate(range[0])} – {formatDate(range[1])}</span></div>
    {error && <ErrorState error={error} retry={retry} />}
    <div className="zones-grid">
      <Card className="zones-card">
        <p className="eyebrow">KONFIGURACJA</p><h2>Konfiguracja stref</h2>
        {data?.profiles.length ? data.profiles.map((profile) => <div className="zone-block" key={profile.sport}>
          <div className="zone-block-head"><strong>{ZONE_SPORT_LABEL[profile.sport] ?? profile.sport}</strong><span className="muted small">pobrano {formatDate(profile.captured_utc)} · obserwacje: {profile.observations}</span></div>
          <ZoneConfigChart profile={profile} />
          <p className="zone-reason">{profile.boundary_basis === 'observed_between_syncs' ? 'Zaobserwowano w kilku synchronizacjach; okres obowiązywania nadal nieudowodniony.' : 'Zaobserwowano w jednej synchronizacji.'}</p>
        </div>) : <EmptyState title={loading ? 'Wczytuję strefy…' : 'Brak konfiguracji stref'} text={loading ? ' ' : 'Uruchom synchronizację, aby pobrać granice stref z Garmin.'} />}
        <p className="zone-warning"><b>Granice historyczne nieudowodnione.</b> Garmin zwraca tylko bieżącą konfigurację. Data pobrania nie oznacza, od kiedy konfiguracja obowiązywała.</p>
      </Card>
      <Card className="zones-card">
        <p className="eyebrow">JAKOŚĆ</p><h2>Jakość danych</h2>
        {quality ? <>
          <div className="zone-values"><span><b>{number.format(quality.activities)}</b> aktywności w zakresie</span><span><b>{number.format(quality.activities_with_flags)}</b> z flagami</span><span><b>{number.format(quality.garmin_zone_values.garmin_zone_values_missing ?? 0)}</b> bez czasów stref</span></div>
          {Object.keys(quality.flags).length ? <ul className="zone-flags">{Object.entries(quality.flags).map(([code, count]) => <li key={code}>{ZONE_FLAG_LABEL[code] ?? code}: <b>{number.format(count)}</b></li>)}</ul> : <p className="muted small">Brak flag jakości w wybranym zakresie.</p>}
          {Object.keys(quality.profile_flags).length ? <ul className="zone-flags">{Object.entries(quality.profile_flags).map(([sport, codes]) => <li key={sport}>{ZONE_SPORT_LABEL[sport] ?? sport}: {codes.map((code) => ZONE_FLAG_LABEL[code] ?? code).join(', ')}</li>)}</ul> : null}
          <p className="data-note">Wartości z flagami nie są poprawiane. Jednostki czasu stref (sekundy) pozostają założeniem do porównania na żywych danych.</p>
        </> : <EmptyState title={loading ? 'Liczę jakość…' : 'Brak danych o jakości'} text={loading ? ' ' : 'Zsynchronizuj aktywności, aby zobaczyć raport.'} />}
      </Card>
      <Card className="zones-card zones-wide">
        <p className="eyebrow">HISTORIA</p><h2>Historia aktywności</h2>
        <ZoneBandsChart items={history} />
        {history.length ? <div className="table-scroll"><table><thead><tr><th>Data</th><th>Aktywność</th><th>Konfiguracja</th><th>Pokrycie FIT</th><th>Flagi jakości</th></tr></thead><tbody>
          {history.map((item) => <tr key={item.activity_id}>
            <td><Link className="zone-link" to={`/trening/aktywnosci/${encodeURIComponent(item.activity_id)}`}>{formatDate(item.local_date)}</Link></td>
            <td><Link className="zone-link" to={`/trening/aktywnosci/${encodeURIComponent(item.activity_id)}`}>{categoryName(item.category)}</Link><span className="muted small zone-reason"> sport strefowy: {ZONE_SPORT_LABEL[item.zone_sport] ?? item.zone_sport}</span></td>
            <td>{item.zone_reference.status === 'observed_snapshot' ? ZONE_REFERENCE_LABEL.observed_snapshot : 'brak obowiązującej konfiguracji'}<span className="muted small zone-reason">{zoneReasonText(item.zone_reference.reason)}</span></td>
            <td>{item.fit_estimate.coverage_pct == null ? '—' : `${number.format(item.fit_estimate.coverage_pct)} %`}<span className="muted small zone-reason">{item.fit_estimate.coverage_pct == null ? zoneReasonText(item.fit_estimate.reason) : ''}</span></td>
            <td>{item.quality_flags.length ? item.quality_flags.map((code) => ZONE_FLAG_LABEL[code] ?? code).join(', ') : 'brak'}</td>
          </tr>)}
        </tbody></table></div> : <EmptyState title={loading ? 'Wczytuję historię…' : 'Brak aktywności z czasami stref'} text={loading ? ' ' : 'Po synchronizacji pojawią się tutaj czasy Garmin.'} />}
      </Card>
      <Card className="zones-card zones-wide">
        <p className="eyebrow">PORÓWNANIE</p><h2>Porównanie REST vs FIT</h2>
        <p className="data-note">Różnica to czas z Garmin minus szacunek z próbek FIT, liczony tylko przy konfiguracji zaobserwowanej w czasie aktywności. Niepewność opisuje pokrycie próbkami i nieudowodnione granice.</p>
        {compared.length ? <div className="zone-compare-list">{compared.map((item) => {
          const diff = item.rest_vs_fit.difference_s ?? {}
          const points = item.rest_vs_fit.difference_pct_points ?? {}
          return <div className="zone-block" key={item.activity_id}>
            <div className="zone-block-head"><strong>{formatDate(item.local_date)} · {categoryName(item.category)}</strong><span className="muted small">pokrycie próbkami {item.fit_estimate.coverage_pct == null ? '—' : `${number.format(item.fit_estimate.coverage_pct)} %`}</span></div>
            <div className="zone-values">{ZONE_SECONDS.map(([key, label]) => { const seconds = diff[key]; const pp = points[key]; return <span key={key}><b>{label}</b> {seconds == null ? '—' : signedSeconds(seconds)} ({pp == null ? '—' : signedPoints(pp)})</span> })}</div>
            <p className="zone-reason">Niepewność ({item.rest_vs_fit.uncertainty.level === 'high' ? 'wysoka' : 'średnia'}): {zoneReasonsText(item.rest_vs_fit.uncertainty.reasons)}</p>
          </div>
        })}</div> : <EmptyState title={loading ? 'Liczę porównania…' : 'Brak porównań REST vs FIT'} text={loading ? ' ' : 'Potrzebne są próbki tętna FIT oraz czasy Garmin w konfiguracji zaobserwowanej w czasie aktywności.'} />}
        {history.length > compared.length && !loading ? <p className="muted small">Bez porównania: {number.format(history.length - compared.length)} z {number.format(history.length)} ostatnich aktywności.</p> : null}
      </Card>
    </div>
  </section>
}

const ZONE_ROWS = ['S1', 'S2', 'S3', 'S4', 'S5']
// Zone colours and names as in the reference design (S1 grey, S2 blue, S3 green, S4 orange, S5 red).
const ZONE_TOKENS = ['zone-1', 'zone-2', 'zone-3', 'zone-4', 'zone-5'] as const
const ZONE_NAMES = ['rozgrzewkowa', 'spokojna', 'aerobowa', 'progowa', 'maksymalna']

// Bpm range of zone `index` (0-based) from the configuration in force; null when no configuration applies.
function zoneBounds(snapshot: ZoneSnapshot | null, index: number): string | null {
  if (!snapshot) return null
  const floors = snapshotFloors(snapshot)
  if (index < 4) return `od ${number.format(floors[index])} do ${number.format(floors[index + 1] - 1)} bpm`
  return snapshot.max_hr != null ? `od ${number.format(floors[index])} do ${number.format(snapshot.max_hr)} bpm` : `od ${number.format(floors[index])} bpm`
}

// Row geometry shared by the HTML label column and the ECharts grid, so each link sits beside its bar.
const ZONE_ROW_PX = 34
const ZONE_GRID_TOP = 40
const ZONE_GRID_BOTTOM = 24

function ZoneBandsChart({ items }: { items: ZoneActivity[] }) {
  const navigate = useNavigate()
  const rows = useMemo(() => items.filter((item) => (item.garmin_reported.total_s ?? 0) > 0).slice().reverse(), [items])
  const option = useMemo(() => ({
    animationDuration: 300,
    tooltip: {
      trigger: 'item', backgroundColor: color('text'), borderWidth: 0, textStyle: { color: color('surface') },
      formatter: (raw: unknown) => {
        const point = raw as { seriesIndex: number; dataIndex: number; value: number }
        const bounds = zoneBounds(rows[point.dataIndex].zone_reference.snapshot, point.seriesIndex)
        return `${ZONE_SECONDS[point.seriesIndex][1]} – ${ZONE_NAMES[point.seriesIndex]}: ${bounds ?? 'granice nieznane'}<br/>${number.format(point.value)} min`
      },
    },
    legend: { top: 0, left: 0, itemGap: 14, itemWidth: 12, itemHeight: 12, icon: 'roundRect', textStyle: { color: color('text-muted'), fontSize: 12 }, data: ZONE_SECONDS.map(([, label], index) => `${label} – ${ZONE_NAMES[index]}`) },
    grid: { top: ZONE_GRID_TOP, left: 8, right: 16, bottom: ZONE_GRID_BOTTOM, containLabel: false },
    xAxis: { type: 'value', name: 'minuty w strefach', nameTextStyle: { color: color('text-muted'), fontSize: 12 }, axisLabel: { color: color('text-muted'), fontSize: 12 }, splitLine: { lineStyle: { color: color('border-soft') } } },
    yAxis: { type: 'category', data: rows.map((row) => row.activity_id), axisLabel: { show: false }, axisTick: { show: false }, axisLine: { show: false } },
    series: ZONE_SECONDS.map(([key, label], index) => ({
      name: `${label} – ${ZONE_NAMES[index]}`, type: 'bar', stack: 'zones', barMaxWidth: 18,
      itemStyle: { color: color(ZONE_TOKENS[index]), borderColor: color('surface'), borderWidth: 1 },
      data: rows.map((row) => {
        const seconds = row.garmin_reported.zones_s[key]
        return seconds == null ? 0 : Math.round(seconds / 6) / 10
      }),
    })),
  }), [rows])
  if (!rows.length) return <EmptyState title="Brak czasów stref do wykresu" text="Garmin nie zwrócił czasów stref dla wybranych aktywności." />
  const reference = rows.find((item) => item.zone_reference.snapshot)?.zone_reference.snapshot ?? null
  const height = rows.length * ZONE_ROW_PX + ZONE_GRID_TOP + ZONE_GRID_BOTTOM
  // ECharts draws the first category at the bottom, so labels are listed newest-first from the top in the same order.
  const labelled = [...rows].reverse()
  return <div className="zone-bands">
    <p className="data-note"><b>Granice stref</b> {reference ? ZONE_SECONDS.map(([, label], index) => `${label.replace('Strefa ', 'Z')} ${zoneBounds(reference, index)}`).join(' · ') : 'nieznane: brak konfiguracji w czasie aktywności'}</p>
    <div className="zone-time-chart" style={{ height }}>
      <div className="zone-time-labels" style={{ paddingTop: ZONE_GRID_TOP, paddingBottom: ZONE_GRID_BOTTOM }}>
        {labelled.map((item) => <Link key={item.activity_id} className="zone-link zone-time-label" style={{ height: ZONE_ROW_PX }} to={`/trening/aktywnosci/${encodeURIComponent(item.activity_id)}`}>{formatDate(item.local_date)} · {categoryName(item.category)}</Link>)}
      </div>
      <ChartFrame option={option} height={height} onEvents={{ click: (params: unknown) => navigate(`/trening/aktywnosci/${encodeURIComponent(rows[(params as { dataIndex: number }).dataIndex].activity_id)}`) }} />
    </div>
    <p className="muted small">Kliknij pozycję legendy, aby włączyć lub wyłączyć strefę. Kliknij datę, typ lub słupek, aby otworzyć aktywność.</p>
  </div>
}

function ActivitiesPage() {
  const [search, setSearch] = useState('')
  const [category, setCategory] = useState('')
  const [fit, setFit] = useState('any')
  const [sort, setSort] = useState('date_desc')
  const [startDate, setStartDate] = useState('')
  const [endDate, setEndDate] = useState('')
  const [page, setPage] = useState(1)
  const pageSize = 20
  const query = (() => {
    const params = new URLSearchParams({ page: String(page), page_size: String(pageSize), sort, fit })
    if (category) params.set('category', category)
    if (search.trim()) params.set('search', search.trim())
    if (startDate) params.set('start_date', startDate)
    if (endDate) params.set('end_date', endDate)
    return params.toString()
  })()
  const { data, error, loading, retry } = useReport(() => api.activities(new URLSearchParams(query)), query, 'Błąd odczytu aktywności')
  function update(setter: (value: string) => void, value: string) { setter(value); setPage(1) }
  return <>
    <PageHeader title="Aktywności" subtitle="Przeglądaj treningi, filtruj po kategorii i dostępności FIT." />
    <Card className="filter-card"><label className="search-field"><span>⌕</span><input aria-label="Szukaj aktywności" placeholder="Szukaj po nazwie…" value={search} onChange={(event) => update(setSearch, event.target.value)} /></label><label className="filter-select"><span>Kategoria</span><select value={category} onChange={(event) => update(setCategory, event.target.value)}><option value="">Wszystkie</option>{data?.categories.map((name) => <option key={name} value={name}>{categoryName(name)}</option>)}</select></label><label className="filter-select"><span>Dane FIT</span><select value={fit} onChange={(event) => update(setFit, event.target.value)}><option value="any">Wszystkie</option><option value="available">Dostępne</option><option value="missing">Brak</option></select></label><label className="filter-select"><span>Sortowanie</span><select value={sort} onChange={(event) => update(setSort, event.target.value)}><option value="date_desc">Najnowsze</option><option value="date_asc">Najstarsze</option><option value="distance_desc">Dystans</option><option value="duration_desc">Czas</option><option value="name_asc">Nazwa</option></select></label><label className="filter-select"><span>Od</span><input type="date" value={startDate} max={endDate || undefined} onChange={(event) => { setStartDate(event.target.value); setPage(1) }} /></label><label className="filter-select"><span>Do</span><input type="date" value={endDate} min={startDate || undefined} onChange={(event) => { setEndDate(event.target.value); setPage(1) }} /></label></Card>
    {error && <ErrorState error={error} retry={retry} />}
    <Card className="activity-table-card"><div className="table-heading"><div><strong>{data ? number.format(data.total) : '—'}</strong> aktywności</div><span className="muted small">strona {page} · {pageSize} na stronę</span></div>{data?.items.length ? <div className="activity-table">{data.items.map((item) => <ActivityLink item={item} key={item.activity_id} />)}</div> : <EmptyState title={loading ? 'Wczytuję aktywności…' : 'Brak pasujących aktywności'} text={loading ? ' ' : 'Zmień filtry albo uruchom ręczną synchronizację.'} />}<div className="pagination"><Button variant="outline" disabled={page <= 1 || loading} onClick={() => setPage((value) => Math.max(1, value - 1))}>← Poprzednia</Button><span>{data ? `${Math.min((page - 1) * pageSize + 1, data.total)}–${Math.min(page * pageSize, data.total)} z ${data.total}` : ' '}</span><Button variant="outline" disabled={!data || page * pageSize >= data.total || loading} onClick={() => setPage((value) => value + 1)}>Następna →</Button></div></Card>
  </>
}

type SessionTab = 'all' | number
type FeedbackDraft = { rpe: string; mood: string; fatigue: string; pain: string; notes: string }
const EMPTY_FEEDBACK: FeedbackDraft = { rpe: '', mood: '', fatigue: '', pain: '', notes: '' }
const MOOD_LABEL: Record<string, string> = { great: 'Bardzo dobre', good: 'Dobre', neutral: 'Neutralne', tired: 'Zmęczony', poor: 'Słabe' }

// FIT times are ISO strings from the backend; a value that cannot be read is NaN.
function timeMs(value: string | null | undefined) { return value ? Date.parse(value) : NaN }
function inWindow(value: string | null, session: FitSession) {
  const t = timeMs(value)
  const start = timeMs(session.start_utc)
  const end = timeMs(session.end_utc)
  return !Number.isNaN(t) && !Number.isNaN(start) && !Number.isNaN(end) && t >= start && t <= end
}
// Points on one time axis. A sample without a timestamp follows the previous one by 1 ms. A gap from the
// decoder becomes a null point just before its sample, so the line breaks there instead of bridging it.
function timePoints(records: FitRecord[], value: (item: FitRecord) => number | null) {
  const points: Array<[number, number | null]> = []
  let last = NaN
  for (const item of records) {
    const parsed = timeMs(item.timestamp_utc)
    const t = Number.isNaN(parsed) ? (Number.isNaN(last) ? 0 : last + 1) : parsed
    if (item.gap_before) points.push([t - 1, null])
    points.push([t, value(item)])
    last = t
  }
  return points
}
function gapAreas(gaps: ActivityDetail['fit']['gaps']) {
  return gaps
    .map((gap) => [timeMs(gap.from_utc), timeMs(gap.to_utc)] as const)
    .filter(([from, to]) => !Number.isNaN(from) && !Number.isNaN(to))
    .map(([from, to]) => [{ xAxis: from }, { xAxis: to }])
}
// One time-axis line chart. All three detail charts use this builder, so their axes line up when grouped.
function detailChart({ seriesName, yName, data, tone, gaps, valueFormatter }: {
  seriesName: string; yName: string; data: Array<[number, number | null]>; tone: ColorToken
  gaps: ReturnType<typeof gapAreas>; valueFormatter: (value: number | null) => string
}) {
  return {
    tooltip: { trigger: 'axis', valueFormatter },
    grid: plainGrid,
    xAxis: { type: 'time', axisLine: axisLine(), splitLine: { show: false }, axisLabel: tickLabel({ hideOverlap: true, formatter: (value: number) => new Date(value).toLocaleTimeString('pl-PL', { hour: '2-digit', minute: '2-digit', second: '2-digit' }) }) },
    yAxis: valueAxis(yName),
    series: [{
      type: 'line', name: seriesName, data, showSymbol: false, connectNulls: false,
      lineStyle: { width: 2, color: color(tone) }, itemStyle: { color: color(tone) },
      markArea: { silent: true, itemStyle: { color: color('surface-hover') }, data: gaps },
    }],
  }
}
const paceLabel = (value: number | null) => {
  if (value == null) return 'brak'
  const minutes = Math.floor(value)
  return `${minutes}:${String(Math.round((value - minutes) * 60)).padStart(2, '0')} /km`
}

function ActivityDetailPage() {
  const { activityId = '' } = useParams()
  // Keyed by id so the selected FIT session does not carry over to another activity.
  return <ActivityDetailView key={activityId} activityId={activityId} />
}

function ActivityDetailView({ activityId }: { activityId: string }) {
  const { data, error, loading, retry } = useReport(() => api.activity(activityId), activityId, 'Błąd odczytu treningu')
  const [tab, setTab] = useState<SessionTab>('all')
  if (loading) return <><PageHeader title="Szczegóły aktywności" subtitle="Wczytuję dane FIT…" /><Card><EmptyState title="Wczytuję trening…" text=" " /></Card></>
  if (error || !data) return <><Breadcrumb name="Nie znaleziono aktywności" /><PageHeader title="Nie znaleziono aktywności" subtitle="Nie udało się wczytać szczegółów lokalnego treningu." /><ErrorState error={error ?? 'Brak danych'} retry={retry} /><Link className="back-link" to="/trening/aktywnosci">← Wróć do aktywności</Link></>

  const { activity, fit } = data
  const decoded = fit.status === 'decoded'
  const sessions = fit.sessions
  const sessionView = tab === 'all' ? null : sessions[tab] ?? null
  // The charts and the lap table follow the selected session; the "all" view keeps every sample.
  const records = sessionView ? fit.records.filter((item) => inWindow(item.timestamp_utc, sessionView)) : fit.records
  const laps = sessionView ? fit.laps.filter((item) => inWindow(item.start_utc, sessionView)) : fit.laps
  const metricSession = sessionView ?? (sessions.length === 1 ? sessions[0] : null)
  const pickNote = sessions.length > 1 && !sessionView ? 'wybierz sesję powyżej' : 'brak sesji FIT'
  const gaps = gapAreas(fit.gaps)
  const hrData = timePoints(records, (item) => item.hr_bpm ?? null)
  const paceData = timePoints(records, (item) => item.speed_mps != null && item.speed_mps > 0 ? 1000 / item.speed_mps / 60 : null)
  const cadenceData = timePoints(records, (item) => item.cadence_rpm ?? null)
  const hrOption = detailChart({ seriesName: 'Tętno', yName: 'bpm', data: hrData, tone: 'chart-rose', gaps, valueFormatter: (value) => value == null ? 'brak' : `${number.format(value)} bpm` })
  const paceOption = detailChart({ seriesName: 'Tempo', yName: 'min/km', data: paceData, tone: 'info', gaps, valueFormatter: paceLabel })
  const cadenceOption = detailChart({ seriesName: 'Kadencja', yName: 'rpm', data: cadenceData, tone: 'chart-violet', gaps, valueFormatter: (value) => value == null ? 'brak' : `${number.format(value)} rpm` })
  const fitLabel = FIT_STATUS_LABEL[fit.status] ?? fit.status
  const solo = !decoded

  return <>
    <Breadcrumb name={activity.activity_name || categoryName(activity.category)} />
    <PageHeader title={activity.activity_name || categoryName(activity.category)} subtitle={`${formatDate(activity.local_date)} · ${categoryName(activity.category)} · Garmin: ${activity.garmin_type || 'brak typu'}`} action={<Badge tone={fit.status === 'decoded' ? 'green' : fit.status === 'error' ? 'amber' : 'neutral'}>Dane FIT: {fitLabel}</Badge>} />
    {decoded && sessions.length > 1 && <div className="segmented detail-sessions" role="group" aria-label="Sesja FIT">
      <button type="button" aria-pressed={tab === 'all'} onClick={() => setTab('all')}>Wszystkie</button>
      {sessions.map((item, index) => <button type="button" key={item.seq} aria-pressed={tab === index} onClick={() => setTab(index)}>Sesja {index + 1}{item.sport ? ` · ${SPORT_LABEL[item.sport] ?? item.sport}` : ''}</button>)}
    </div>}
    <div className="metric-grid detail-metrics"><MetricCard label="Dystans" value={metricSession ? preciseDistance(metricSession.distance_m) : '—'} note={metricSession ? 'z sesji FIT' : pickNote} icon="↗" /><MetricCard label="Czas aktywny" value={metricSession ? preciseDuration(metricSession.timer_s) : '—'} note={metricSession ? 'czas timera FIT' : pickNote} icon="◷" /><MetricCard label="Średnie tętno" value={metricSession?.average_hr_bpm == null ? '—' : `${number.format(metricSession.average_hr_bpm)} bpm`} note={metricSession?.average_cadence_rpm == null ? (metricSession?.max_hr_bpm == null ? 'brak maksimum' : `maks. ${number.format(metricSession.max_hr_bpm)} bpm`) : `kadencja ${number.format(metricSession.average_cadence_rpm)} rpm`} icon="♡" /><MetricCard label="Obciążenie Garmin" value={activity.training_load == null ? '—' : number.format(activity.training_load)} note="wartość z Garmin Connect" icon="⌁" /></div>
    {!decoded && <Card className="fit-notice"><strong>Nie ma zdekodowanych danych FIT</strong><p>Status: {fitLabel}{fit.reason ? ` · ${fit.reason}` : ''}. Po synchronizacji lub imporcie FIT widok pokaże sesje, okrążenia i próbki.</p></Card>}
    {decoded && <nav className="detail-jump" aria-label="Sekcje treningu"><a href="#detail-charts">Wykresy</a><a href="#detail-laps">Okrążenia</a><a href="#detail-feedback">Feedback</a><a href="#detail-quality">Jakość danych</a></nav>}
    <div className={`detail-layout ${solo ? 'is-solo' : ''}`}>
      <FeedbackPanel activityId={activity.activity_id} />
      {decoded && <div className="detail-charts" id="detail-charts">
        <ChartCard eyebrow="PLIK FIT" title="Tętno w czasie" note={<Badge>{(sessionView ? records.length : fit.record_count).toLocaleString('pl-PL')} próbek</Badge>}>{records.some((item) => item.hr_bpm != null) ? <ChartFrame option={hrOption} group="activity-detail" /> : <EmptyState title="Brak próbek tętna" text="Aktywność nie zawiera wartości HR w rekordach FIT." />}</ChartCard>
        <ChartCard eyebrow="PRĘDKOŚĆ" title="Tempo z FIT">{records.some((item) => item.speed_mps != null) ? <ChartFrame option={paceOption} group="activity-detail" /> : <EmptyState title="Brak próbek prędkości" text="Ten typ aktywności może nie zawierać prędkości." />}</ChartCard>
        <ChartCard eyebrow="KADENCJA" title="Rytm biegu">{records.some((item) => item.cadence_rpm != null) ? <ChartFrame option={cadenceOption} group="activity-detail" /> : <EmptyState title="Brak próbek kadencji" text="Ten plik FIT nie zawiera danych kadencji." />}</ChartCard>
      </div>}
      {decoded && <Card className="laps-card" id="detail-laps"><div className="panel-heading"><div><p className="eyebrow">OKRĄŻENIA</p><h2>Podział sesji FIT</h2></div><span className="muted small">{sessions.length} sesje · {fit.laps.length} okrążenia</span></div>{sessions.length > 1 && <div className="table-scroll"><table><thead><tr><th>Sesja</th><th>Sport</th><th>Czas</th><th>Dystans</th><th>Śr. HR</th></tr></thead><tbody>{sessions.map((item) => <tr key={item.seq}><td>{item.seq}</td><td>{item.sport || '—'}</td><td>{preciseDuration(item.timer_s)}</td><td>{preciseDistance(item.distance_m)}</td><td>{item.average_hr_bpm == null ? '—' : number.format(item.average_hr_bpm)}</td></tr>)}</tbody></table></div>}{laps.length ? <div className="table-scroll"><table><thead><tr><th>Okrążenie</th><th>Czas</th><th>Dystans</th><th>Śr. HR</th><th>Maks. HR</th></tr></thead><tbody>{laps.map((lap) => <tr key={lap.seq}><td>{lap.seq}</td><td>{preciseDuration(lap.timer_s)}</td><td>{preciseDistance(lap.distance_m)}</td><td>{lap.average_hr_bpm == null ? '—' : number.format(lap.average_hr_bpm)}</td><td>{lap.max_hr_bpm == null ? '—' : number.format(lap.max_hr_bpm)}</td></tr>)}</tbody></table></div> : <EmptyState title="Brak okrążeń FIT" text={sessionView ? 'Ta sesja nie ma okrążeń w pliku FIT.' : 'Plik może zawierać tylko podsumowanie sesji.'} />}</Card>}
      {decoded && <Card className="fit-source-card" id="detail-quality"><div className="panel-heading"><div><p className="eyebrow">JAKOŚĆ DANYCH</p><h2>Źródła i luki</h2></div></div><p className="data-note">Odczyt FIT: {fit.sampled ? `wyświetlono próbkę co ${fit.sample_stride} rekordów` : 'wszystkie rekordy'}.</p>{fit.gaps_count ? <p className="data-note">Wykryto {fit.gaps_count} przerw dłuższych niż 10 s. Wykresy nie łączą tych fragmentów.</p> : <p className="data-note">Nie wykryto przerw dłuższych niż 10 s.</p>}{fit.garmin_reported_zones && <div className="zone-tags">{Object.entries(fit.garmin_reported_zones).map(([key, value]) => <span key={key}>{key.replace('_s', '').toUpperCase()} <b>{value == null ? '—' : preciseDuration(value)}</b></span>)}</div>}</Card>}
    </div>
  </>
}

function Breadcrumb({ name }: { name: string }) {
  return <nav className="breadcrumb" aria-label="Ścieżka"><Link to="/trening">Trening</Link><span aria-hidden="true">/</span><Link to="/trening/aktywnosci">Aktywności</Link><span aria-hidden="true">/</span><span className="breadcrumb-current" aria-current="page">{name}</span></nav>
}

function FeedbackPanel({ activityId }: { activityId: string }) {
  const [draft, setDraft] = useState<FeedbackDraft>(EMPTY_FEEDBACK)
  // `saved` is what the server holds; `draft` is what the form shows. They differ only while editing.
  const [saved, setSaved] = useState<FeedbackDraft | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  useEffect(() => {
    let active = true
    void api.feedback(activityId).then(({ feedback }) => {
      if (!active || !feedback) return
      const loaded = { rpe: feedback.rpe == null ? '' : String(feedback.rpe), mood: feedback.mood ?? '',
        fatigue: feedback.fatigue == null ? '' : String(feedback.fatigue), pain: feedback.pain == null ? '' : String(feedback.pain), notes: feedback.notes }
      setDraft(loaded)
      setSaved(loaded)
    }).catch((reason: unknown) => { if (active) setError(reason instanceof Error ? reason.message : 'Błąd odczytu feedbacku') })
    return () => { active = false }
  }, [activityId])
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setSaving(true); setError(null)
    try {
      await api.saveFeedback(activityId, { rpe: draft.rpe ? Number(draft.rpe) : null,
        mood: draft.mood || null, fatigue: draft.fatigue ? Number(draft.fatigue) : null,
        pain: draft.pain ? Number(draft.pain) : null, notes: draft.notes })
      setSaved(draft)
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Nie udało się zapisać feedbacku') }
    finally { setSaving(false) }
  }
  async function clear() {
    setSaving(true); setError(null)
    try { await api.deleteFeedback(activityId); setDraft(EMPTY_FEEDBACK); setSaved(null) }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Nie udało się usunąć feedbacku') }
    finally { setSaving(false) }
  }
  return <Card className="feedback-card detail-feedback" id="detail-feedback">
    <details open>
      <summary><div className="panel-heading"><div><p className="eyebrow">FEEDBACK</p><h2>Jak odczuwasz ten trening?</h2></div><Badge tone={saved ? 'green' : 'neutral'}>{saved ? 'zapisano' : 'opcjonalnie'}</Badge></div></summary>
      {saved && <p className="feedback-saved">Zapisano: RPE {saved.rpe || '—'} · {MOOD_LABEL[saved.mood] ?? 'bez oceny'} · zmęczenie {saved.fatigue || '—'} · ból {saved.pain || '—'}</p>}
      <form className="feedback-form" onSubmit={(event) => void save(event)}>
        <label>RPE (1–10)<input type="number" min="1" max="10" value={draft.rpe} onChange={(event) => setDraft({ ...draft, rpe: event.target.value })} /></label>
        <label>Samopoczucie<select value={draft.mood} onChange={(event) => setDraft({ ...draft, mood: event.target.value })}><option value="">Brak oceny</option>{Object.entries(MOOD_LABEL).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
        <label>Zmęczenie (0–10)<input type="number" min="0" max="10" value={draft.fatigue} onChange={(event) => setDraft({ ...draft, fatigue: event.target.value })} /></label>
        <label>Ból (0–10)<input type="number" min="0" max="10" value={draft.pain} onChange={(event) => setDraft({ ...draft, pain: event.target.value })} /></label>
        <label className="feedback-notes">Notatki<textarea rows={2} maxLength={2000} value={draft.notes} onChange={(event) => setDraft({ ...draft, notes: event.target.value })} /></label>
        <div className="planning-actions"><Button type="submit" disabled={saving}>{saving ? 'Zapisuję…' : saved ? 'Zapisz zmiany' : 'Zapisz feedback'}</Button>{saved && <Button type="button" variant="outline" disabled={saving} onClick={() => void clear()}>Usuń feedback</Button>}</div>
      </form>{error && <p className="inline-error">{error}</p>}
    </details>
  </Card>
}

function SettingsPage() {
  const [settings, setSettings] = useState<Settings | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => { api.settings().then(setSettings).catch((reason: unknown) => setError(reason instanceof Error ? reason.message : 'Błąd API')) }, [])
  return <><PageHeader title="Ustawienia" subtitle="Lokalny stan aplikacji i połączenia z Garmin Connect." />{error && <ErrorState error={error} />}{settings && <div className="settings-grid"><Card className="settings-card"><p className="eyebrow">POŁĄCZENIE</p><h2>Garmin Connect</h2><SettingRow label="Klucz API skonfigurowany" value={settings.garmin_key_configured ? 'Tak' : 'Nie'} good={settings.garmin_key_configured} /><SettingRow label="Ostatnia synchronizacja" value={settings.database.last_sync_status ?? 'brak danych'} good={settings.database.last_sync_status === 'complete'} /><p className="data-note">Klucza nie można odczytać ani zmienić w panelu. Skonfiguruj go poleceniem <code>./garmin-hub configure</code>.</p></Card><Card className="settings-card"><p className="eyebrow">LOKALNA APLIKACJA</p><h2>Stan środowiska</h2><SettingRow label="Tryb pracy" value="Tylko lokalnie" good /><SettingRow label="Baza SQLite" value={settings.database_ready ? `Gotowa · schemat ${settings.database.schema_version}` : 'Niedostępna'} good={settings.database_ready} /><SettingRow label="Panel React" value={settings.frontend_available ? 'Zbudowany' : 'Nie zbudowano'} good={settings.frontend_available} />{settings.api_docs_path && <a className="text-link settings-docs" href={settings.api_docs_path} target="_blank" rel="noreferrer">Dokumentacja API →</a>}</Card></div>}</>
}
function SettingRow({ label, value, good }: { label: string; value: string; good?: boolean }) { return <div className="setting-row"><span>{label}</span><span className="setting-value"><i className={good ? 'setting-dot good' : 'setting-dot'} />{value}</span></div> }

const TRAINING_TABS: [string, string][] = [['/trening/aktywnosci', 'Aktywności'], ['/trening/plan', 'Plan']]
const ANALYSIS_TABS: [string, string][] = [['/analiza/obciazenie', 'Obciążenie'], ['/analiza/efektywnosc', 'Efektywność'], ['/analiza/dekuplaz', 'Dekuplaż']]

function SectionTabs({ tabs }: { tabs: [string, string][] }) {
  return <>
    <nav className="section-tabs" aria-label="Podsekcje">
      {tabs.map(([to, label]) => <NavLink key={to} to={to} className={({ isActive }) => isActive ? 'active' : ''}>{label}</NavLink>)}
    </nav>
    <Outlet />
  </>
}

function RedirectTo({ to }: { to: string }) {
  const { search, hash } = useLocation()
  return <Navigate to={`${to}${search}${hash}`} replace />
}

function ActivityRedirect() {
  const { activityId = '' } = useParams()
  return <RedirectTo to={`/trening/aktywnosci/${encodeURIComponent(activityId)}`} />
}

function MobileNav() {
  return <nav className="mobile-nav" aria-label="Główna nawigacja">
    <NavLink to="/" end className={({ isActive }) => isActive ? 'active' : ''}><span>▦</span>Dziś</NavLink>
    <NavLink to="/trening" className={({ isActive }) => isActive ? 'active' : ''}><span>▤</span>Trening</NavLink>
    <NavLink to="/zdrowie" className={({ isActive }) => isActive ? 'active' : ''}><span>♥</span>Zdrowie</NavLink>
    <NavLink to="/analiza" className={({ isActive }) => isActive ? 'active' : ''}><span>⌁</span>Analiza</NavLink>
    <NavLink to="/settings" className={({ isActive }) => isActive ? 'active' : ''}><span>⚙</span>Ustawienia</NavLink>
  </nav>
}

function AppLayout() {
  return <div className="app-layout"><aside className="sidebar"><Link to="/" className="brand"><span className="brand-mark">G</span><span>Garmin <b>Hub</b></span></Link><p className="nav-caption">TRENING</p><nav className="main-nav"><NavLink to="/" end className={({ isActive }) => isActive ? 'active' : ''}><span>▦</span>Dziś</NavLink><NavLink to="/trening" className={({ isActive }) => isActive ? 'active' : ''}><span>▤</span>Trening</NavLink><NavLink to="/zdrowie" className={({ isActive }) => isActive ? 'active' : ''}><span>♥</span>Zdrowie</NavLink><NavLink to="/analiza" className={({ isActive }) => isActive ? 'active' : ''}><span>⌁</span>Analiza</NavLink></nav><div className="sidebar-bottom"><div className="privacy-tag"><span className="status-pulse" /><span><b>Dane lokalne</b><small>nic nie opuszcza komputera</small></span></div><NavLink to="/settings" className={({ isActive }) => `settings-link ${isActive ? 'active' : ''}`}><span>⚙</span>Ustawienia</NavLink></div></aside><main className="main-content"><div className="mobile-brand"><Link to="/" className="brand"><span className="brand-mark">G</span><span>Garmin <b>Hub</b></span></Link></div><Routes><Route path="/" element={<TodayPage />} />
<Route path="/trening" element={<SectionTabs tabs={TRAINING_TABS} />}><Route index element={<Navigate to="/trening/aktywnosci" replace />} /><Route path="aktywnosci" element={<ActivitiesPage />} /><Route path="aktywnosci/:activityId" element={<ActivityDetailPage />} /><Route path="plan" element={<Suspense fallback={<PageHeader title="Plan treningowy" subtitle="Wczytuję kalendarz i ustawienia…" />}><TrainingPage /></Suspense>} /></Route>
<Route path="/zdrowie" element={<RecoveryPage />} />
<Route path="/analiza" element={<SectionTabs tabs={ANALYSIS_TABS} />}><Route index element={<Navigate to="/analiza/obciazenie" replace />} /><Route path="obciazenie" element={<LoadPage />} /><Route path="efektywnosc" element={<EfficiencyPage />} /><Route path="dekuplaz" element={<DecouplingPage />} /></Route>
<Route path="/settings" element={<SettingsPage />} />
<Route path="/activities" element={<RedirectTo to="/trening/aktywnosci" />} /><Route path="/activities/:activityId" element={<ActivityRedirect />} /><Route path="/plan" element={<RedirectTo to="/trening/plan" />} /><Route path="/load" element={<RedirectTo to="/analiza/obciazenie" />} /><Route path="/efficiency" element={<RedirectTo to="/analiza/efektywnosc" />} /><Route path="/decoupling" element={<RedirectTo to="/analiza/dekuplaz" />} /><Route path="/recovery" element={<RedirectTo to="/zdrowie" />} />
<Route path="*" element={<><PageHeader title="Nie znaleziono strony" subtitle="Ten widok nie istnieje." /><Link className="text-link" to="/">Wróć do Dziś →</Link></>} /></Routes><footer className="footer"><span>Garmin Training Data Hub</span><span>Dane zostają na tym komputerze</span></footer></main><MobileNav /></div>
}

function App() { return <BrowserRouter><AppLayout /></BrowserRouter> }
export default App
