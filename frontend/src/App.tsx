import { lazy, Suspense, useCallback, useEffect, useMemo, useState } from 'react'
import type { FormEvent } from 'react'
import type { ReactNode } from 'react'
import * as echarts from 'echarts/core'
import { BarChart, LineChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import EChartsReactCore from 'echarts-for-react/lib/core'
import { BrowserRouter, Link, NavLink, Route, Routes, useLocation, useNavigate, useParams } from 'react-router-dom'
import { api, categoryName, distance, duration, formatDate, number, preciseDistance, preciseDuration } from './api'
import type { Activity, ActivityDetail, ActivityPage, Dashboard, DecouplingReport, EfficiencyReport, EfficiencyScope, RecoveryDashboard, RecoveryMetric, LoadReport, Settings, SyncStatus, TrainingGoal, ZoneActivity, ZoneQuality, ZoneSnapshot } from './api'
import { Badge, Button, Card } from './components/ui'
import './App.css'

echarts.use([LineChart, BarChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer])
const PAGE_OPENED_AT = new Date()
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
function ErrorState({ error, retry }: { error: string; retry?: () => void }) {
  return <Card className="error-state"><span className="error-mark">!</span><div><strong>Nie udało się wczytać danych</strong><p>{error}</p>{retry && <Button variant="outline" onClick={retry}>Spróbuj ponownie</Button>}</div></Card>
}
function EmptyState({ title, text }: { title: string; text: string }) {
  return <div className="empty-state"><span className="empty-mark">◌</span><strong>{title}</strong><p>{text}</p></div>
}
function ActivityLink({ item, compact = false }: { item: Activity; compact?: boolean }) {
  return <Link className={`activity-link ${compact ? 'compact' : ''}`} to={`/activities/${encodeURIComponent(item.activity_id)}`}>
    <span className="activity-type-icon">{item.category.startsWith('running') ? '↗' : item.category === 'crossfit' ? '✳' : '◷'}</span>
    <span className="activity-link-main"><strong>{item.activity_name || categoryName(item.category)}</strong><small>{formatDate(item.local_date)} <span>·</span> {categoryName(item.category)}</small></span>
    <span className="activity-link-stat">{distance(item.distance_m)}<small>{duration(item.timer_s)}</small></span>
    <span className="row-arrow">›</span>
  </Link>
}
function Header({ title, subtitle, action }: { title: string; subtitle: string; action?: ReactNode }) {
  return <div className="page-heading"><div><p className="eyebrow">GARMIN TRAINING DATA HUB</p><h1>{title}</h1><p className="lede">{subtitle}</p></div>{action}</div>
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

function DashboardPage() {
  const initial = recentRange(30)
  const [range, setRange] = useState(initial)
  const [dashboard, setDashboard] = useState<Dashboard | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const load = useCallback(async () => {
    setLoading(true); setError(null)
    try { setDashboard(await api.dashboard(range[0], range[1])) }
    catch (reason) { setDashboard(null); setError(reason instanceof Error ? reason.message : 'Błąd odczytu lokalnej bazy') }
    finally { setLoading(false) }
  }, [range])
  useEffect(() => {
    const timer = window.setTimeout(() => { void load() }, 0)
    return () => window.clearTimeout(timer)
  }, [load])
  const chart = useMemo(() => ({
    animationDuration: 350,
    tooltip: { trigger: 'axis', backgroundColor: '#182b21', borderWidth: 0, textStyle: { color: '#fff' } },
    legend: { top: 0, right: 4, itemWidth: 9, itemHeight: 9, textStyle: { color: '#68756d', fontSize: 11 } },
    grid: { top: 38, left: 47, right: 45, bottom: 28 },
    xAxis: { type: 'category', boundaryGap: false, data: dashboard?.history.map((item) => item.date) ?? [], axisLine: { lineStyle: { color: '#e5eae5' } }, axisLabel: { color: '#89958c', fontSize: 10, formatter: (value: string) => value.slice(5) } },
    yAxis: [{ type: 'value', name: 'km', axisLabel: { color: '#89958c', fontSize: 10 }, splitLine: { lineStyle: { color: '#f0f3f0' } } }, { type: 'value', name: 'load', axisLabel: { color: '#89958c', fontSize: 10 }, splitLine: { show: false } }],
    series: [
      { name: 'Dystans', type: 'line', smooth: false, connectNulls: false, yAxisIndex: 0, symbolSize: 5, lineStyle: { width: 2, color: '#547e59' }, itemStyle: { color: '#547e59' }, data: dashboard?.history.map((item) => item.distance_m.known_sum == null ? null : Math.round(item.distance_m.known_sum / 100) / 10) ?? [] },
      { name: 'Obciążenie', type: 'line', smooth: false, connectNulls: false, yAxisIndex: 1, symbolSize: 5, lineStyle: { width: 2, color: '#d3a764' }, itemStyle: { color: '#d3a764' }, data: dashboard?.history.map((item) => item.training_load.known_sum) ?? [] },
    ],
  }), [dashboard])
  const refreshFinished = useCallback(() => { void load() }, [load])
  const freshness = dashboard?.freshness
  return <>
    <Header title="Przegląd treningów" subtitle="Historia, obciążenie i stan lokalnej synchronizacji." action={<div className="date-range"><label>Od<input type="date" value={range[0]} max={range[1]} onChange={(event) => setRange([event.target.value, range[1]])} /></label><label>Do<input type="date" value={range[1]} min={range[0]} onChange={(event) => setRange([range[0], event.target.value])} /></label></div>} />
    {error && <ErrorState error={error} retry={() => void load()} />}
    <div className="metric-grid">
      <MetricCard label="Aktywności" value={dashboard ? number.format(dashboard.summary.activities) : loading ? '…' : '—'} note="w wybranym zakresie" icon="◷" tone="dark" />
      <MetricCard label="Dystans z FIT" value={dashboard ? distance(dashboard.summary.distance_m.known_sum) : loading ? '…' : '—'} note={`${dashboard?.summary.distance_m.known_activities ?? 0} aktywności z danymi`} icon="↗" />
      <MetricCard label="Czas treningu" value={dashboard ? duration(dashboard.summary.timer_s.known_sum) : loading ? '…' : '—'} note="pojedyncze sesje FIT" icon="◷" />
      <MetricCard label="Obciążenie Garmin" value={dashboard?.summary.training_load.known_sum == null ? (loading ? '…' : '—') : number.format(dashboard.summary.training_load.known_sum)} note={`${dashboard?.summary.training_load.known_activities ?? 0} aktywności`} icon="⌁" />
    </div>
    <div className="dashboard-grid">
      <Card className="chart-card"><div className="panel-heading"><div><p className="eyebrow">TREND</p><h2>Dystans i obciążenie</h2></div><span className="muted small">{formatDate(range[0])} – {formatDate(range[1])}</span></div>{dashboard?.history.length ? <EChartsReactCore echarts={echarts} option={chart} style={{ height: 260, width: '100%' }} notMerge /> : <EmptyState title={loading ? 'Wczytuję dane…' : error ? 'Nie udało się wczytać wykresu' : 'Brak treningów w tym zakresie'} text={loading ? 'Za chwilę pokażę podsumowanie.' : error ? 'Spróbuj ponownie, gdy połączenie z lokalnym serwisem będzie działać.' : 'Zmień daty albo uruchom synchronizację Garmin.'} />}</Card>
      <SyncPanel onFinished={refreshFinished} />
      <Card className="recent-card"><div className="panel-heading"><div><p className="eyebrow">OSTATNIE AKTYWNOŚCI</p><h2>Ostatnie treningi</h2></div><Link className="text-link" to="/activities">Wszystkie →</Link></div>{dashboard?.recent.length ? <div className="recent-list">{dashboard.recent.map((item) => <ActivityLink item={item} key={item.activity_id} compact />)}</div> : <EmptyState title={loading ? 'Wczytuję aktywności…' : error ? 'Nie udało się wczytać aktywności' : 'Nie ma jeszcze aktywności'} text={loading ? ' ' : error ? 'Spróbuj ponownie później.' : 'Po synchronizacji pojawią się tutaj treningi.'} />}</Card>
      <Card className="category-card"><div className="panel-heading"><div><p className="eyebrow">RODZAJE</p><h2>Podział aktywności</h2></div></div>{dashboard?.categories.length ? <div className="category-list">{dashboard.categories.map((item, index) => <div className="category-row" key={item.category}><span className={`category-dot category-dot-${index % 4}`} /><span className="category-name">{categoryName(item.category)}</span><div className="category-bar"><i style={{ width: `${dashboard.summary.activities ? item.activities / dashboard.summary.activities * 100 : 0}%` }} /></div><strong>{item.activities}</strong></div>)}</div> : <EmptyState title={loading ? 'Wczytuję podział…' : 'Brak kategorii'} text="" />}</Card>
      <GoalPanel key={dashboard?.goal.goal?.updated_utc ?? dashboard?.goal.status ?? 'goal-loading'} goal={dashboard?.goal.goal ?? null} onSaved={refreshFinished} />
    </div>
    <ZonesSection refreshToken={freshness?.last_import_utc ?? null} />
    <div className="freshness-line"><span className="status-pulse" />Źródło: lokalna baza SQLite <span>·</span> ostatni import {freshness?.last_import_utc ? new Date(freshness.last_import_utc).toLocaleString('pl-PL') : 'brak danych'} <span>·</span> sync: {freshness?.last_sync_status ?? 'brak danych'}</div>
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
  const [report, setReport] = useState<LoadReport | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let active = true
    const timer = window.setTimeout(() => {
      setLoading(true); setError(null)
      api.load(weeks)
        .then((result) => { if (active) setReport(result) })
        .catch((reason: unknown) => { if (active) { setReport(null); setError(reason instanceof Error ? reason.message : 'Błąd odczytu obciążenia') } })
        .finally(() => { if (active) setLoading(false) })
    }, 0)
    return () => { active = false; window.clearTimeout(timer) }
  }, [weeks, attempt])
  const retry = useCallback(() => setAttempt((value) => value + 1), [])
  const weeklyChart = useMemo(() => {
    const weeklyRows = report?.weekly ?? []
    return {
      animationDuration: 300,
      tooltip: { trigger: 'axis', backgroundColor: '#182b21', borderWidth: 0, textStyle: { color: '#fff' } },
      grid: { top: 18, left: 48, right: 16, bottom: 30 },
      xAxis: { type: 'category', data: weeklyRows.map((row) => row.week_start), axisLabel: { color: '#89958c', fontSize: 10, hideOverlap: true } },
      yAxis: { type: 'value', name: 'load', axisLabel: { color: '#89958c', fontSize: 10 }, splitLine: { lineStyle: { color: '#f0f3f0' } } },
      series: [{
        name: 'Obciążenie (znane wartości)', type: 'bar',
        data: weeklyRows.map((row) => ({
          value: row.groups.all.training_load.known_sum,
          itemStyle: { color: row.window_complete ? '#547e59' : '#c9d0ca' },
        })),
      }],
    }
  }, [report])
  const ratioChart = useMemo(() => {
    const days = report?.daily_rolling ?? []
    return {
      animationDuration: 300,
      tooltip: { trigger: 'axis', backgroundColor: '#182b21', borderWidth: 0, textStyle: { color: '#fff' } },
      grid: { top: 18, left: 48, right: 16, bottom: 30 },
      xAxis: { type: 'category', data: days.map((day) => day.date), axisLabel: { color: '#89958c', fontSize: 10, hideOverlap: true } },
      yAxis: { type: 'value', name: 'iloraz', axisLabel: { color: '#89958c', fontSize: 10 }, splitLine: { lineStyle: { color: '#f0f3f0' } } },
      series: [{
        name: 'Iloraz 7:28 (wszystkie)', type: 'line', connectNulls: false, showSymbol: false,
        lineStyle: { width: 2, color: '#d3a764' }, itemStyle: { color: '#d3a764' },
        data: days.map((day) => day.groups.all.ratio),
      }],
    }
  }, [report])
  return <>
    <Header title="Obciążenie treningowe" subtitle="Okna 7 i 28 dni, tygodnie i iloraz 7:28. To opis danych, nie ocena ani zalecenie." action={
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
            icon="⌁" tone={key === 'all' ? 'dark' : undefined} />
        })}
      </div>
      <div className="detail-grid">
        <Card className="detail-chart-card">
          <div className="panel-heading"><div><p className="eyebrow">TYGODNIE</p><h2>Obciążenie Garmin</h2></div><span className="muted small">szare = okno niekompletne</span></div>
          {report.weekly.some((row) => row.groups.all.training_load.known_sum != null)
            ? <EChartsReactCore echarts={echarts} option={weeklyChart} style={{ height: 250 }} notMerge />
            : <EmptyState title="Brak obciążenia" text="W wybranym zakresie nie ma aktywności z wartością obciążenia." />}
        </Card>
        <Card className="detail-chart-card">
          <div className="panel-heading"><div><p className="eyebrow">ILORAZ</p><h2>Iloraz 7:28 w czasie</h2></div><span className="muted small">puste = brak wyniku</span></div>
          {report.daily_rolling.some((day) => day.groups.all.ratio != null)
            ? <EChartsReactCore echarts={echarts} option={ratioChart} style={{ height: 250 }} notMerge />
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
  const [report, setReport] = useState<EfficiencyReport | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let active = true
    const timer = window.setTimeout(() => {
      setLoading(true); setError(null)
      api.efficiency(weeks)
        .then((result) => { if (active) setReport(result) })
        .catch((reason: unknown) => { if (active) { setReport(null); setError(reason instanceof Error ? reason.message : 'Błąd odczytu efektywności') } })
        .finally(() => { if (active) setLoading(false) })
    }, 0)
    return () => { active = false; window.clearTimeout(timer) }
  }, [weeks, attempt])
  const retry = useCallback(() => setAttempt((value) => value + 1), [])
  const changeUnit = (value: 'kmh' | 'pace') => {
    setUnit(value)
    try { window.localStorage.setItem('efficiencySpeedUnit', value) } catch { /* storage unavailable: keep in memory */ }
  }
  const group = report?.groups[scope]
  const efficiencyChart = useMemo(() => {
    const rows = group?.weekly ?? []
    return {
      animationDuration: 300,
      tooltip: { trigger: 'axis', backgroundColor: '#182b21', borderWidth: 0, textStyle: { color: '#fff' } },
      grid: { top: 18, left: 48, right: 16, bottom: 30 },
      xAxis: { type: 'category', data: rows.map((row) => row.week_start), axisLabel: { color: '#89958c', fontSize: 10, hideOverlap: true } },
      yAxis: { type: 'value', name: 'm/min na 1 bpm', scale: true, axisLabel: { color: '#89958c', fontSize: 10 }, splitLine: { lineStyle: { color: '#f0f3f0' } } },
      series: [{
        name: 'Mediana wskaźnika efektywności', type: 'line', connectNulls: false,
        lineStyle: { width: 2, color: '#547e59' }, itemStyle: { color: '#547e59' },
        data: rows.map((row) => ({
          value: row.median_efficiency,
          itemStyle: { color: row.window_complete ? '#547e59' : '#c9d0ca' },
        })),
      }],
    }
  }, [group])
  const speedChart = useMemo(() => {
    const rows = group?.weekly ?? []
    const values = rows.map((row) => unit === 'kmh' ? row.median_speed_kmh : row.median_pace_s_per_km)
    return {
      animationDuration: 300,
      tooltip: { trigger: 'axis', backgroundColor: '#182b21', borderWidth: 0, textStyle: { color: '#fff' } },
      grid: { top: 18, left: 48, right: 16, bottom: 30 },
      xAxis: { type: 'category', data: rows.map((row) => row.week_start), axisLabel: { color: '#89958c', fontSize: 10, hideOverlap: true } },
      yAxis: { type: 'value', scale: true, inverse: unit === 'pace', name: unit === 'kmh' ? 'km/h' : 'min/km',
        axisLabel: { color: '#89958c', fontSize: 10, formatter: (value: number) => unit === 'kmh' ? String(value) : paceText(value) },
        splitLine: { lineStyle: { color: '#f0f3f0' } } },
      series: [{
        name: unit === 'kmh' ? 'Mediana prędkości [km/h]' : 'Mediana tempa [min/km]', type: 'line', connectNulls: false,
        lineStyle: { width: 2, color: '#d3a764' }, itemStyle: { color: '#d3a764' }, data: values,
      }],
    }
  }, [group, unit])
  const sessions = (report?.sessions ?? []).filter((item) => EFFICIENCY_SCOPE_OF_SESSION[scope].includes(item.scope)).slice().reverse()
  return <>
    <Header title="Efektywność biegu" subtitle="Prędkość przy danym tętnie w porównywalnych sesjach. To opis danych, nie ocena formy." action={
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
          note={`mediana z ${group.summary.sessions} sesji w ${report.weeks} tyg.`} icon="⌁" tone="dark" />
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
            ? <EChartsReactCore echarts={echarts} option={efficiencyChart} style={{ height: 250 }} notMerge />
            : <EmptyState title="Brak porównywalnych sesji" text="W wybranym zakresie nie ma sesji spełniających kryteria." />}
        </Card>
        <Card className="detail-chart-card">
          <div className="panel-heading"><div><p className="eyebrow">TYGODNIE</p><h2>{unit === 'kmh' ? 'Prędkość [km/h]' : 'Tempo [min/km]'}</h2></div></div>
          {group.weekly.some((row) => row.median_speed_kmh != null)
            ? <EChartsReactCore echarts={echarts} option={speedChart} style={{ height: 250 }} notMerge />
            : <EmptyState title="Brak prędkości" text="W wybranym zakresie nie ma sesji spełniających kryteria." />}
        </Card>
        <Card className="activity-table-card">
          <div className="panel-heading"><div><p className="eyebrow">SESJE</p><h2>{group.label}</h2></div><span className="muted small">{sessions.length} sesji w zakresie</span></div>
          {sessions.length
            ? <div className="table-scroll"><table><thead><tr><th>Data</th><th>Typ</th><th>Dystans [km]</th><th>Czas ruchu</th><th>{unit === 'kmh' ? 'Prędkość [km/h]' : 'Tempo [min/km]'}</th><th>Średnie tętno [bpm]</th><th>Wskaźnik efektywności</th><th>Uwzględniona w wyniku</th><th>Powód wykluczenia</th></tr></thead>
              <tbody>{sessions.map((item) => <tr key={item.activity_id}>
                <td><Link to={`/activities/${item.activity_id}`}>{formatDate(item.local_date)}</Link></td>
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
  const [report, setReport] = useState<DecouplingReport | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let active = true
    const timer = window.setTimeout(() => {
      setLoading(true); setError(null)
      api.decoupling(weeks)
        .then((result) => { if (active) setReport(result) })
        .catch((reason: unknown) => { if (active) { setReport(null); setError(reason instanceof Error ? reason.message : 'Błąd odczytu dekuplażu') } })
        .finally(() => { if (active) setLoading(false) })
    }, 0)
    return () => { active = false; window.clearTimeout(timer) }
  }, [weeks, attempt])
  const retry = useCallback(() => setAttempt((value) => value + 1), [])
  const group = report?.groups[scope]
  const weeklyChart = useMemo(() => {
    const rows = group?.weekly ?? []
    return {
      animationDuration: 300,
      tooltip: { trigger: 'axis', backgroundColor: '#182b21', borderWidth: 0, textStyle: { color: '#fff' } },
      grid: { top: 18, left: 48, right: 16, bottom: 30 },
      xAxis: { type: 'category', data: rows.map((row) => row.week_start), axisLabel: { color: '#89958c', fontSize: 10, hideOverlap: true } },
      yAxis: { type: 'value', name: '%', axisLabel: { color: '#89958c', fontSize: 10 }, splitLine: { lineStyle: { color: '#f0f3f0' } } },
      series: [{
        name: 'Mediana dekuplażu [%]', type: 'line', connectNulls: false,
        lineStyle: { width: 2, color: '#547e59' }, itemStyle: { color: '#547e59' },
        data: rows.map((row) => ({
          value: row.median_decoupling_pct,
          itemStyle: { color: row.window_complete ? '#547e59' : '#c9d0ca' },
        })),
      }],
    }
  }, [group])
  const sessions = (report?.sessions ?? []).filter((item) => EFFICIENCY_SCOPE_OF_SESSION[scope].includes(item.scope)).slice().reverse()
  const included = sessions.filter((item) => item.included).length
  return <>
    <Header title="Dekuplaż tlenowy" subtitle="Czy tempo przy tym samym tętnie spada w drugiej połowie sesji. To opis danych, nie ocena formy." action={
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
          note={`z ${group.summary.sessions} uwzględnionych sesji w ${report.weeks} tyg.`} icon="◐" tone="dark" />
        <MetricCard label="Sesje uwzględnione" value={`${included} z ${sessions.length}`}
          note={`minimum ${Math.round(report.criteria.min_moving_s / 60)} min czasu ruchu`} icon="▤" />
        <MetricCard label="Tygodnie z wynikiem" value={`${group.weekly.filter((row) => row.median_decoupling_pct != null).length} z ${group.weekly.length}`}
          note={`minimum ${report.criteria.min_week_samples} sesje w tygodniu`} icon="▦" />
      </div>
      <div className="detail-grid">
        <Card className="detail-chart-card">
          <div className="panel-heading"><div><p className="eyebrow">TYGODNIE</p><h2>Mediana dekuplażu</h2></div><span className="muted small">szare = okno niekompletne · dodatnia = spadek w 2. połowie</span></div>
          {group.weekly.some((row) => row.median_decoupling_pct != null)
            ? <EChartsReactCore echarts={echarts} option={weeklyChart} style={{ height: 250 }} notMerge />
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
                <td><Link to={`/activities/${item.activity_id}`}>{formatDate(item.local_date)}</Link></td>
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
const recoveryChartBase = {
  animationDuration: 300,
  tooltip: { trigger: 'axis', backgroundColor: '#182b21', borderWidth: 0, textStyle: { color: '#fff' } },
  grid: { top: 44, left: 8, right: 16, bottom: 12, containLabel: true },
  legend: { type: 'scroll' as const, top: 0, left: 0, right: 0, textStyle: { color: '#89958c', fontSize: 10 } },
}

function RecoveryPage() {
  const [days, setDays] = useState(7)
  const [report, setReport] = useState<RecoveryDashboard | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let active = true
    const timer = window.setTimeout(() => {
      setLoading(true); setError(null)
      api.recoveryDashboard(days)
        .then((result) => { if (active) setReport(result) })
        .catch((reason: unknown) => { if (active) { setReport(null); setError(reason instanceof Error ? reason.message : 'Błąd odczytu regeneracji') } })
        .finally(() => { if (active) setLoading(false) })
    }, 0)
    return () => { active = false; window.clearTimeout(timer) }
  }, [days, attempt])
  const retry = useCallback(() => setAttempt((value) => value + 1), [])
  const dates = useMemo(() => (report?.daily ?? []).map((row) => row.date), [report])
  const series = (key: string, scale = 1) => (report?.daily ?? []).map((row) => row.values[key] == null ? null : Number(row.values[key]) / scale)
  const chart = (name: string, lines: { label: string; data: (number | null)[]; color: string; dashed?: boolean }[], unit: string) => ({
    ...recoveryChartBase,
    xAxis: { type: 'category', data: dates, axisLabel: { color: '#89958c', fontSize: 10, hideOverlap: true } },
    yAxis: { type: 'value', name: unit, scale: true, axisLabel: { color: '#89958c', fontSize: 10 }, splitLine: { lineStyle: { color: '#f0f3f0' } } },
    series: lines.map((line) => ({ name: line.label, type: 'line', connectNulls: false, showSymbol: true, symbolSize: 5,
      lineStyle: { width: 2, color: line.color, type: line.dashed ? 'dashed' : 'solid' }, itemStyle: { color: line.color }, data: line.data })),
    title: { text: name, show: false },
  })
  const hrvOption = chart('HRV', [
    { label: 'HRV nocne [ms]', data: series('hrv_night_ms'), color: '#547e59' },
    { label: 'HRV tygodniowe [ms]', data: series('hrv_weekly_ms'), color: '#8fb996' },
    { label: 'Baseline dolna', data: series('hrv_baseline_low_ms'), color: '#c9d0ca', dashed: true },
    { label: 'Baseline górna', data: series('hrv_baseline_upper_ms'), color: '#c9d0ca', dashed: true },
  ], 'ms')
  const sleepOption = chart('Sen', [
    { label: 'Czas snu [h]', data: series('sleep_s', 3600), color: '#3f6f8f' },
  ], 'h')
  const batteryOption = chart('Body Battery', [
    { label: 'Naładowanie', data: series('body_battery_charged'), color: '#547e59' },
    { label: 'Rozładowanie', data: series('body_battery_drained'), color: '#d3a764' },
  ], 'pkt')
  const stressOption = chart('Stres', [
    { label: 'Średni stres', data: series('stress_avg'), color: '#b8736a' },
  ], 'pkt')
  const metricByKey = (key: string) => report?.metrics.find((m) => m.key === key)
  const card = (key: string, label: string, value: (m: RecoveryMetric) => string) => {
    const m = metricByKey(key)
    return <MetricCard key={key} label={label} value={m ? value(m) : '—'}
      note={m ? `${m.known_days} z ${m.window_days} dni · ${RECOVERY_SOURCE[m.source] ?? m.source}` : 'brak danych'} icon="♥" />
  }
  const hasAny = report?.metrics.some((m) => m.known_days > 0)
  return <>
    <Header title="Regeneracja" subtitle="Wartości Garmin z lokalnej bazy, z pokryciem dni. Brak pomiaru to brak, nie zero. To opis, nie ocena gotowości." action={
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
          <EChartsReactCore echarts={echarts} option={hrvOption} style={{ height: 250 }} notMerge />
        </Card>
        <Card className="detail-chart-card">
          <div className="panel-heading"><div><p className="eyebrow">SEN</p><h2>Czas snu</h2></div></div>
          <EChartsReactCore echarts={echarts} option={sleepOption} style={{ height: 250 }} notMerge />
        </Card>
        <Card className="detail-chart-card">
          <div className="panel-heading"><div><p className="eyebrow">BODY BATTERY</p><h2>Naładowanie i rozładowanie</h2></div></div>
          <EChartsReactCore echarts={echarts} option={batteryOption} style={{ height: 250 }} notMerge />
        </Card>
        <Card className="detail-chart-card">
          <div className="panel-heading"><div><p className="eyebrow">STRES</p><h2>Średni poziom stresu</h2></div></div>
          <EChartsReactCore echarts={echarts} option={stressOption} style={{ height: 250 }} notMerge />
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
      tooltip: { trigger: 'item', backgroundColor: '#182b21', borderWidth: 0, textStyle: { color: '#fff' },
        formatter: (raw: unknown) => { const index = (raw as { dataIndex: number }).dataIndex; return `${ZONE_ROWS[index]} – ${ZONE_NAMES[index]}: ${rangeText(index)}` } },
      grid: { top: 8, left: 8, right: 96, bottom: 24, containLabel: true },
      xAxis: { type: 'value', min: axisMin, max: axisMax, name: 'bpm', nameTextStyle: { color: '#89958c', fontSize: 10 }, axisLabel: { color: '#89958c', fontSize: 10 }, splitLine: { lineStyle: { color: '#f0f3f0' } } },
      yAxis: { type: 'category', inverse: true, data: ZONE_ROWS.map((label, index) => `${label} – ${ZONE_NAMES[index]}`), axisLabel: { color: '#405347', fontSize: 11, fontWeight: 700 }, axisTick: { show: false }, axisLine: { show: false } },
      series: [
        { name: 'offset', type: 'bar', stack: 'obecne', silent: true, itemStyle: { color: 'transparent' }, data: floors },
        { name: 'Obecne', type: 'bar', stack: 'obecne', barMaxWidth: 16,
          label: { show: true, position: 'right', color: '#405347', fontSize: 11, formatter: (raw: unknown) => rangeText((raw as { dataIndex: number }).dataIndex) },
          data: floors.map((floor, index) => ({ value: (uppers[index] ?? axisMax) - floor + (uppers[index] == null ? 0 : 1), itemStyle: { color: ZONE_COLORS[index], borderRadius: 6 } })) },
      ],
    }
  }, [profile])
  return <EChartsReactCore echarts={echarts} option={option} style={{ height: 210 }} notMerge />
}

function ZonesSection({ refreshToken }: { refreshToken: string | null }) {
  const [range] = useState(() => recentRange(30))
  const [data, setData] = useState<{ profiles: ZoneSnapshot[]; history: ZoneActivity[]; quality: ZoneQuality } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const load = useCallback(async () => {
    setLoading(true); setError(null)
    try {
      const [profiles, history, quality] = await Promise.all([api.zoneProfiles(), api.zoneHistory(20), api.zoneQuality(range[0], range[1])])
      setData({ profiles: profiles.items, history: history.items, quality })
    } catch (reason) { setData(null); setError(reason instanceof Error ? reason.message : 'Błąd odczytu stref tętna') }
    finally { setLoading(false) }
  }, [range])
  useEffect(() => {
    const timer = window.setTimeout(() => { void load() }, 0)
    return () => window.clearTimeout(timer)
  }, [load, refreshToken])
  const history = data?.history ?? []
  const quality = data?.quality
  const compared = history.filter((item) => item.rest_vs_fit.status === 'compared')
  return <section className="zones-section" aria-labelledby="zones-title">
    <div className="panel-heading"><div><p className="eyebrow">STREFY</p><h2 id="zones-title">Strefy tętna i jakość danych</h2></div><span className="muted small">jakość: {formatDate(range[0])} – {formatDate(range[1])}</span></div>
    {error && <ErrorState error={error} retry={() => void load()} />}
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
            <td><Link className="zone-link" to={`/activities/${encodeURIComponent(item.activity_id)}`}>{formatDate(item.local_date)}</Link></td>
            <td><Link className="zone-link" to={`/activities/${encodeURIComponent(item.activity_id)}`}>{categoryName(item.category)}</Link><span className="muted small zone-reason"> sport strefowy: {ZONE_SPORT_LABEL[item.zone_sport] ?? item.zone_sport}</span></td>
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
            <div className="zone-values">{ZONE_SECONDS.map(([key, label]) => <span key={key}><b>{label}</b> {signedSeconds(diff[key] ?? 0)} ({signedPoints(points[key] ?? 0)})</span>)}</div>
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
const ZONE_COLORS = ['#94a3b8', '#3b82f6', '#22c55e', '#f97316', '#ef4444']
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
      trigger: 'item', backgroundColor: '#182b21', borderWidth: 0, textStyle: { color: '#fff' },
      formatter: (raw: unknown) => {
        const point = raw as { seriesIndex: number; dataIndex: number; value: number }
        const bounds = zoneBounds(rows[point.dataIndex].zone_reference.snapshot, point.seriesIndex)
        return `${ZONE_SECONDS[point.seriesIndex][1]} – ${ZONE_NAMES[point.seriesIndex]}: ${bounds ?? 'granice nieznane'}<br/>${number.format(point.value)} min`
      },
    },
    legend: { top: 0, left: 0, itemGap: 14, itemWidth: 12, itemHeight: 12, icon: 'roundRect', textStyle: { color: '#5b6a60', fontSize: 11 }, data: ZONE_SECONDS.map(([, label], index) => `${label} – ${ZONE_NAMES[index]}`) },
    grid: { top: ZONE_GRID_TOP, left: 8, right: 16, bottom: ZONE_GRID_BOTTOM, containLabel: false },
    xAxis: { type: 'value', name: 'minuty w strefach', nameTextStyle: { color: '#89958c', fontSize: 10 }, axisLabel: { color: '#89958c', fontSize: 10 }, splitLine: { lineStyle: { color: '#f0f3f0' } } },
    yAxis: { type: 'category', data: rows.map((row) => row.activity_id), axisLabel: { show: false }, axisTick: { show: false }, axisLine: { show: false } },
    series: ZONE_SECONDS.map(([key, label], index) => ({
      name: `${label} – ${ZONE_NAMES[index]}`, type: 'bar', stack: 'zones', barMaxWidth: 18,
      itemStyle: { color: ZONE_COLORS[index], borderColor: '#fff', borderWidth: 1 },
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
        {labelled.map((item) => <Link key={item.activity_id} className="zone-link zone-time-label" style={{ height: ZONE_ROW_PX }} to={`/activities/${encodeURIComponent(item.activity_id)}`}>{formatDate(item.local_date)} · {categoryName(item.category)}</Link>)}
      </div>
      <EChartsReactCore echarts={echarts} option={option} style={{ height }} notMerge
        onEvents={{ click: (params: unknown) => navigate(`/activities/${encodeURIComponent(rows[(params as { dataIndex: number }).dataIndex].activity_id)}`) }} />
    </div>
    <p className="muted small">Kliknij pozycję legendy, aby włączyć lub wyłączyć strefę. Kliknij datę, typ lub słupek, aby otworzyć aktywność.</p>
  </div>
}

function MetricCard({ label, value, note, icon, tone }: { label: string; value: string; note: string; icon: string; tone?: 'dark' }) {
  return <Card className={`metric-card ${tone === 'dark' ? 'metric-primary' : ''}`}><span className="metric-label">{label}</span><strong className="metric-value">{value}</strong><span className="metric-note">{note}</span><span className="metric-icon" aria-hidden="true">{icon}</span></Card>
}

function GoalPanel({ goal, onSaved }: { goal: TrainingGoal | null; onSaved: () => void }) {
  const [goalType, setGoalType] = useState(goal?.goal_type ?? 'half_marathon')
  const [eventName, setEventName] = useState(goal?.event_name ?? '')
  const [eventDate, setEventDate] = useState(goal?.event_date ?? '')
  const [targetMinutes, setTargetMinutes] = useState(goal?.target_time_s ? String(Math.round(goal.target_time_s / 60)) : '')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setSaving(true); setError(null); setSaved(false)
    try {
      await api.saveGoal({ goal_type: goalType, event_name: eventName.trim(), event_date: eventDate,
        target_time_s: Math.round(Number(targetMinutes) * 60) })
      setSaved(true); onSaved()
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Nie udało się zapisać celu') }
    finally { setSaving(false) }
  }
  async function clear() {
    setSaving(true); setError(null)
    try { await api.clearGoal(); setEventName(''); setEventDate(''); setTargetMinutes(''); setSaved(false); onSaved() }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Nie udało się usunąć celu') }
    finally { setSaving(false) }
  }
  const remaining = goal ? Math.ceil((new Date(`${goal.event_date}T12:00:00`).getTime() - PAGE_OPENED_AT.getTime()) / 86400000) : null
  return <Card className="goal-card"><div className="panel-heading"><div><p className="eyebrow">TWÓJ KIERUNEK</p><h2>Cel treningowy</h2></div><Badge tone={goal ? 'green' : 'neutral'}>{goal ? 'aktywny' : 'nieustawiony'}</Badge></div>
    {goal && <div className="goal-summary"><strong>{goal.event_name}</strong><span>{formatDate(goal.event_date)} · cel {duration(goal.target_time_s)}</span><b>{remaining == null ? '' : remaining >= 0 ? `${remaining} dni do startu` : `start ${Math.abs(remaining)} dni temu`}</b></div>}
    <form className="goal-form" onSubmit={(event) => void submit(event)}><label>Rodzaj celu<select value={goalType} onChange={(event) => setGoalType(event.target.value)}><option value="half_marathon">Półmaraton</option><option value="marathon">Maraton</option><option value="10k">10 km</option><option value="5k">5 km</option><option value="other">Inny</option></select></label><label>Nazwa wydarzenia<input required maxLength={80} placeholder="np. Półmaraton docelowy" value={eventName} onChange={(event) => setEventName(event.target.value)} /></label><div className="goal-form-row"><label>Data<input required type="date" value={eventDate} onChange={(event) => setEventDate(event.target.value)} /></label><label>Cel czasu (min)<input required type="number" min="1" max="2880" step="1" placeholder="115" value={targetMinutes} onChange={(event) => setTargetMinutes(event.target.value)} /></label></div><div className="goal-actions"><Button type="submit" disabled={saving}>{saving ? 'Zapisuję…' : goal ? 'Zapisz zmiany' : 'Ustaw cel'}</Button>{goal && <Button type="button" variant="outline" disabled={saving} onClick={() => void clear()}>Usuń</Button>}</div></form>
    {saved && <p className="goal-message">Cel zapisany lokalnie. Będzie dostępny do wykorzystania przy planowaniu treningów.</p>}{error && <p className="inline-error">{error}</p>}
  </Card>
}

function ActivitiesPage() {
  const [data, setData] = useState<ActivityPage | null>(null)
  const [search, setSearch] = useState('')
  const [category, setCategory] = useState('')
  const [fit, setFit] = useState('any')
  const [sort, setSort] = useState('date_desc')
  const [startDate, setStartDate] = useState('')
  const [endDate, setEndDate] = useState('')
  const [page, setPage] = useState(1)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const pageSize = 20
  const load = useCallback(async () => {
    setLoading(true); setError(null)
    const params = new URLSearchParams({ page: String(page), page_size: String(pageSize), sort, fit })
    if (category) params.set('category', category)
    if (search.trim()) params.set('search', search.trim())
    if (startDate) params.set('start_date', startDate)
    if (endDate) params.set('end_date', endDate)
    try { setData(await api.activities(params)) }
    catch (reason) { setData(null); setError(reason instanceof Error ? reason.message : 'Błąd odczytu aktywności') }
    finally { setLoading(false) }
  }, [page, sort, fit, category, search, startDate, endDate])
  useEffect(() => {
    const timer = window.setTimeout(() => { void load() }, 0)
    return () => window.clearTimeout(timer)
  }, [load])
  function update(setter: (value: string) => void, value: string) { setter(value); setPage(1) }
  return <>
    <Header title="Aktywności" subtitle="Przeglądaj treningi, filtruj po kategorii i dostępności FIT." />
    <Card className="filter-card"><label className="search-field"><span>⌕</span><input aria-label="Szukaj aktywności" placeholder="Szukaj po nazwie…" value={search} onChange={(event) => update(setSearch, event.target.value)} /></label><label className="filter-select"><span>Kategoria</span><select value={category} onChange={(event) => update(setCategory, event.target.value)}><option value="">Wszystkie</option>{data?.categories.map((name) => <option key={name} value={name}>{categoryName(name)}</option>)}</select></label><label className="filter-select"><span>Dane FIT</span><select value={fit} onChange={(event) => update(setFit, event.target.value)}><option value="any">Wszystkie</option><option value="available">Dostępne</option><option value="missing">Brak</option></select></label><label className="filter-select"><span>Sortowanie</span><select value={sort} onChange={(event) => update(setSort, event.target.value)}><option value="date_desc">Najnowsze</option><option value="date_asc">Najstarsze</option><option value="distance_desc">Dystans</option><option value="duration_desc">Czas</option><option value="name_asc">Nazwa</option></select></label><label className="filter-select"><span>Od</span><input type="date" value={startDate} max={endDate || undefined} onChange={(event) => { setStartDate(event.target.value); setPage(1) }} /></label><label className="filter-select"><span>Do</span><input type="date" value={endDate} min={startDate || undefined} onChange={(event) => { setEndDate(event.target.value); setPage(1) }} /></label></Card>
    {error && <ErrorState error={error} retry={() => void load()} />}
    <Card className="activity-table-card"><div className="table-heading"><div><strong>{data ? number.format(data.total) : '—'}</strong> aktywności</div><span className="muted small">strona {page} · {pageSize} na stronę</span></div>{data?.items.length ? <div className="activity-table">{data.items.map((item) => <ActivityLink item={item} key={item.activity_id} />)}</div> : <EmptyState title={loading ? 'Wczytuję aktywności…' : 'Brak pasujących aktywności'} text={loading ? ' ' : 'Zmień filtry albo uruchom ręczną synchronizację.'} />}<div className="pagination"><Button variant="outline" disabled={page <= 1 || loading} onClick={() => setPage((value) => Math.max(1, value - 1))}>← Poprzednia</Button><span>{data ? `${Math.min((page - 1) * pageSize + 1, data.total)}–${Math.min(page * pageSize, data.total)} z ${data.total}` : ' '}</span><Button variant="outline" disabled={!data || page * pageSize >= data.total || loading} onClick={() => setPage((value) => value + 1)}>Następna →</Button></div></Card>
  </>
}

function ActivityDetailPage() {
  const { activityId = '' } = useParams()
  const [data, setData] = useState<ActivityDetail | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const load = useCallback(async () => {
    setLoading(true); setError(null)
    try { setData(await api.activity(activityId)) }
    catch (reason) { setData(null); setError(reason instanceof Error ? reason.message : 'Błąd odczytu treningu') }
    finally { setLoading(false) }
  }, [activityId])
  useEffect(() => {
    const timer = window.setTimeout(() => { void load() }, 0)
    return () => window.clearTimeout(timer)
  }, [load])
  const records = data?.fit.records ?? []
  const labels = records.map((item) => item.timestamp_utc ? item.timestamp_utc.slice(11, 19) : String(item.seq))
  const withGaps = (key: 'hr_bpm' | 'speed_mps' | 'cadence_rpm') => records.flatMap((item) => [
    ...(item.gap_before ? [null] : []), item[key] ?? null,
  ])
  const expandedLabels = records.flatMap((item, index) => item.gap_before ? ['', labels[index]] : [labels[index]])
  const hrOption = { tooltip: { trigger: 'axis' }, grid: { top: 16, left: 42, right: 15, bottom: 28 }, xAxis: { type: 'category', data: expandedLabels, axisLabel: { color: '#87938a', fontSize: 9, hideOverlap: true } }, yAxis: { type: 'value', name: 'bpm', axisLabel: { color: '#87938a', fontSize: 10 }, splitLine: { lineStyle: { color: '#edf1ed' } } }, series: [{ type: 'line', name: 'Tętno', data: withGaps('hr_bpm'), showSymbol: false, connectNulls: false, lineStyle: { width: 2, color: '#cc6e68' }, itemStyle: { color: '#cc6e68' } }] }
  const speedOption = { tooltip: { trigger: 'axis', valueFormatter: (value: number | null) => { if (value == null) return 'brak'; const minutes = Math.floor(value); return `${minutes}:${String(Math.round((value - minutes) * 60)).padStart(2, '0')} /km` } }, grid: { top: 16, left: 42, right: 15, bottom: 28 }, xAxis: { type: 'category', data: expandedLabels, axisLabel: { color: '#87938a', fontSize: 9, hideOverlap: true } }, yAxis: { type: 'value', inverse: true, name: 'min/km', axisLabel: { color: '#87938a', fontSize: 10 }, splitLine: { lineStyle: { color: '#edf1ed' } } }, series: [{ type: 'line', name: 'Tempo', data: withGaps('speed_mps').map((value) => value == null || value <= 0 ? null : 1000 / value / 60), showSymbol: false, connectNulls: false, lineStyle: { width: 2, color: '#6486a1' }, itemStyle: { color: '#6486a1' } }] }
  const cadenceOption = { tooltip: { trigger: 'axis', valueFormatter: (value: number | null) => value == null ? 'brak' : `${number.format(value)} rpm` }, grid: { top: 16, left: 42, right: 15, bottom: 28 }, xAxis: { type: 'category', data: expandedLabels, axisLabel: { color: '#87938a', fontSize: 9, hideOverlap: true } }, yAxis: { type: 'value', name: 'rpm', axisLabel: { color: '#87938a', fontSize: 10 }, splitLine: { lineStyle: { color: '#edf1ed' } } }, series: [{ type: 'line', name: 'Kadencja', data: withGaps('cadence_rpm'), showSymbol: false, connectNulls: false, lineStyle: { width: 2, color: '#8a79a8' }, itemStyle: { color: '#8a79a8' } }] }
  if (loading) return <><Header title="Szczegóły aktywności" subtitle="Wczytuję dane FIT…" /><Card><EmptyState title="Wczytuję trening…" text=" " /></Card></>
  if (error || !data) return <><Header title="Nie znaleziono aktywności" subtitle="Nie udało się wczytać szczegółów lokalnego treningu." /><ErrorState error={error ?? 'Brak danych'} retry={() => void load()} /><Link className="back-link" to="/activities">← Wróć do aktywności</Link></>
  const activity = data.activity
  const fitData = data.fit
  const session = fitData.sessions.length === 1 ? fitData.sessions[0] : null
  return <>
    <Link className="back-link" to="/activities">← Wszystkie aktywności</Link>
    <Header title={activity.activity_name || categoryName(activity.category)} subtitle={`${formatDate(activity.local_date)} · ${categoryName(activity.category)} · Garmin: ${activity.garmin_type || 'brak typu'}`} action={<Badge tone={fitData.status === 'decoded' ? 'green' : fitData.status === 'error' ? 'amber' : 'neutral'}>FIT: {fitData.status}</Badge>} />
    <div className="metric-grid detail-metrics"><MetricCard label="Dystans" value={session ? preciseDistance(session.distance_m) : '—'} note={session ? 'pojedyncza sesja FIT' : 'brak pojedynczej sesji'} icon="↗" tone="dark" /><MetricCard label="Czas aktywny" value={session ? preciseDuration(session.timer_s) : '—'} note={session ? 'czas timera FIT' : '—'} icon="◷" /><MetricCard label="Średnie tętno" value={session?.average_hr_bpm == null ? '—' : `${number.format(session.average_hr_bpm)} bpm`} note={session?.average_cadence_rpm == null ? (session?.max_hr_bpm == null ? 'brak maksimum' : `maks. ${number.format(session.max_hr_bpm)} bpm`) : `kadencja ${number.format(session.average_cadence_rpm)} rpm`} icon="♡" /><MetricCard label="Obciążenie Garmin" value={activity.training_load == null ? '—' : number.format(activity.training_load)} note="wartość z Garmin Connect" icon="⌁" /></div>
    {fitData.status !== 'decoded' && <Card className="fit-notice"><strong>Nie ma zdekodowanych danych FIT</strong><p>Status: {fitData.status}{fitData.reason ? ` · ${fitData.reason}` : ''}. Po synchronizacji lub imporcie FIT widok pokaże sesje, okrążenia i próbki.</p></Card>}
    {fitData.status === 'decoded' && <div className="detail-grid"><Card className="detail-chart-card"><div className="panel-heading"><div><p className="eyebrow">PLIK FIT</p><h2>Tętno w czasie</h2></div><Badge>{fitData.record_count.toLocaleString('pl-PL')} próbek</Badge></div>{records.some((item) => item.hr_bpm != null) ? <EChartsReactCore echarts={echarts} option={hrOption} style={{ height: 250 }} notMerge /> : <EmptyState title="Brak próbek tętna" text="Aktywność nie zawiera wartości HR w rekordach FIT." />}</Card><Card className="detail-chart-card"><div className="panel-heading"><div><p className="eyebrow">PRĘDKOŚĆ</p><h2>Tempo z FIT</h2></div></div>{records.some((item) => item.speed_mps != null) ? <EChartsReactCore echarts={echarts} option={speedOption} style={{ height: 250 }} notMerge /> : <EmptyState title="Brak próbek prędkości" text="Ten typ aktywności może nie zawierać prędkości." />}</Card><Card className="detail-chart-card"><div className="panel-heading"><div><p className="eyebrow">KADENCJA</p><h2>Rytm biegu</h2></div></div>{records.some((item) => item.cadence_rpm != null) ? <EChartsReactCore echarts={echarts} option={cadenceOption} style={{ height: 250 }} notMerge /> : <EmptyState title="Brak próbek kadencji" text="Ten plik FIT nie zawiera danych kadencji." />}</Card><Card className="laps-card"><div className="panel-heading"><div><p className="eyebrow">OKRĄŻENIA</p><h2>Podział sesji FIT</h2></div><span className="muted small">{fitData.sessions.length} sesje · {fitData.laps.length} okrążenia</span></div>{fitData.sessions.length > 1 && <div className="table-scroll"><table><thead><tr><th>Sesja</th><th>Sport</th><th>Czas</th><th>Dystans</th><th>Śr. HR</th></tr></thead><tbody>{fitData.sessions.map((item) => <tr key={item.seq}><td>{item.seq}</td><td>{item.sport || '—'}</td><td>{preciseDuration(item.timer_s)}</td><td>{preciseDistance(item.distance_m)}</td><td>{item.average_hr_bpm == null ? '—' : number.format(item.average_hr_bpm)}</td></tr>)}</tbody></table></div>}{fitData.laps.length ? <div className="table-scroll"><table><thead><tr><th>Okrążenie</th><th>Czas</th><th>Dystans</th><th>Śr. HR</th><th>Maks. HR</th></tr></thead><tbody>{fitData.laps.map((lap) => <tr key={lap.seq}><td>{lap.seq}</td><td>{preciseDuration(lap.timer_s)}</td><td>{preciseDistance(lap.distance_m)}</td><td>{lap.average_hr_bpm == null ? '—' : number.format(lap.average_hr_bpm)}</td><td>{lap.max_hr_bpm == null ? '—' : number.format(lap.max_hr_bpm)}</td></tr>)}</tbody></table></div> : <EmptyState title="Brak okrążeń FIT" text="Plik może zawierać tylko podsumowanie sesji." />}</Card><Card className="fit-source-card"><div className="panel-heading"><div><p className="eyebrow">JAKOŚĆ DANYCH</p><h2>Źródła i luki</h2></div></div><p className="data-note">Odczyt FIT: {fitData.sampled ? `wyświetlono próbkę co ${fitData.sample_stride} rekordów` : 'wszystkie rekordy'}.</p>{fitData.gaps_count ? <p className="data-note">Wykryto {fitData.gaps_count} przerw dłuższych niż 10 s. Wykresy nie łączą tych fragmentów.</p> : <p className="data-note">Nie wykryto przerw dłuższych niż 10 s.</p>}{fitData.garmin_reported_zones && <div className="zone-tags">{Object.entries(fitData.garmin_reported_zones).map(([key, value]) => <span key={key}>{key.replace('_s', '').toUpperCase()} <b>{value == null ? '—' : preciseDuration(value)}</b></span>)}</div>}</Card></div>}
    <FeedbackPanel activityId={activity.activity_id} />
  </>
}

function FeedbackPanel({ activityId }: { activityId: string }) {
  const [draft, setDraft] = useState({ rpe: '', mood: '', fatigue: '', pain: '', notes: '' })
  const [hasSaved, setHasSaved] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  useEffect(() => {
    let active = true
    void api.feedback(activityId).then(({ feedback }) => {
      if (!active || !feedback) return
      setDraft({ rpe: feedback.rpe == null ? '' : String(feedback.rpe), mood: feedback.mood ?? '',
        fatigue: feedback.fatigue == null ? '' : String(feedback.fatigue), pain: feedback.pain == null ? '' : String(feedback.pain), notes: feedback.notes })
      setHasSaved(true)
    }).catch((reason: unknown) => { if (active) setError(reason instanceof Error ? reason.message : 'Błąd odczytu feedbacku') })
    return () => { active = false }
  }, [activityId])
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setSaving(true); setError(null)
    try {
      await api.saveFeedback(activityId, { rpe: draft.rpe ? Number(draft.rpe) : null,
        mood: draft.mood || null, fatigue: draft.fatigue ? Number(draft.fatigue) : null,
        pain: draft.pain ? Number(draft.pain) : null, notes: draft.notes })
      setHasSaved(true)
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Nie udało się zapisać feedbacku') }
    finally { setSaving(false) }
  }
  async function clear() {
    setSaving(true); setError(null)
    try { await api.deleteFeedback(activityId); setDraft({ rpe: '', mood: '', fatigue: '', pain: '', notes: '' }); setHasSaved(false) }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Nie udało się usunąć feedbacku') }
    finally { setSaving(false) }
  }
  return <Card className="feedback-card"><div className="panel-heading"><div><p className="eyebrow">FEEDBACK</p><h2>Jak odczuwasz ten trening?</h2></div><Badge tone={hasSaved ? 'green' : 'neutral'}>{hasSaved ? 'zapisano' : 'opcjonalnie'}</Badge></div>
    <form className="feedback-form" onSubmit={(event) => void save(event)}>
      <label>RPE (1–10)<input type="number" min="1" max="10" value={draft.rpe} onChange={(event) => setDraft({ ...draft, rpe: event.target.value })} /></label>
      <label>Samopoczucie<select value={draft.mood} onChange={(event) => setDraft({ ...draft, mood: event.target.value })}><option value="">Brak oceny</option><option value="great">Bardzo dobre</option><option value="good">Dobre</option><option value="neutral">Neutralne</option><option value="tired">Zmęczony</option><option value="poor">Słabe</option></select></label>
      <label>Zmęczenie (0–10)<input type="number" min="0" max="10" value={draft.fatigue} onChange={(event) => setDraft({ ...draft, fatigue: event.target.value })} /></label>
      <label>Ból (0–10)<input type="number" min="0" max="10" value={draft.pain} onChange={(event) => setDraft({ ...draft, pain: event.target.value })} /></label>
      <label className="feedback-notes">Notatki<textarea rows={2} maxLength={2000} value={draft.notes} onChange={(event) => setDraft({ ...draft, notes: event.target.value })} /></label>
      <div className="planning-actions"><Button type="submit" disabled={saving}>{saving ? 'Zapisuję…' : hasSaved ? 'Zapisz zmiany' : 'Zapisz feedback'}</Button>{hasSaved && <Button type="button" variant="outline" disabled={saving} onClick={() => void clear()}>Usuń feedback</Button>}</div>
    </form>{error && <p className="inline-error">{error}</p>}
  </Card>
}

function SettingsPage() {
  const [settings, setSettings] = useState<Settings | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => { api.settings().then(setSettings).catch((reason: unknown) => setError(reason instanceof Error ? reason.message : 'Błąd API')) }, [])
  return <><Header title="Ustawienia" subtitle="Lokalny stan aplikacji i połączenia z Garmin Connect." />{error && <ErrorState error={error} />}{settings && <div className="settings-grid"><Card className="settings-card"><p className="eyebrow">POŁĄCZENIE</p><h2>Garmin Connect</h2><SettingRow label="Klucz API skonfigurowany" value={settings.garmin_key_configured ? 'Tak' : 'Nie'} good={settings.garmin_key_configured} /><SettingRow label="Ostatnia synchronizacja" value={settings.database.last_sync_status ?? 'brak danych'} good={settings.database.last_sync_status === 'complete'} /><p className="data-note">Klucza nie można odczytać ani zmienić w panelu. Skonfiguruj go poleceniem <code>./garmin-hub configure</code>.</p></Card><Card className="settings-card"><p className="eyebrow">LOKALNA APLIKACJA</p><h2>Stan środowiska</h2><SettingRow label="Tryb pracy" value="Tylko lokalnie" good /><SettingRow label="Baza SQLite" value={settings.database_ready ? `Gotowa · schemat ${settings.database.schema_version}` : 'Niedostępna'} good={settings.database_ready} /><SettingRow label="Panel React" value={settings.frontend_available ? 'Zbudowany' : 'Nie zbudowano'} good={settings.frontend_available} />{settings.api_docs_path && <a className="text-link settings-docs" href={settings.api_docs_path} target="_blank" rel="noreferrer">Dokumentacja API →</a>}</Card></div>}</>
}
function SettingRow({ label, value, good }: { label: string; value: string; good?: boolean }) { return <div className="setting-row"><span>{label}</span><span className="setting-value"><i className={good ? 'setting-dot good' : 'setting-dot'} />{value}</span></div> }

const MOBILE_MORE_LINKS = [
  { to: '/load', label: 'Obciążenie', icon: '⌁' },
  { to: '/efficiency', label: 'Efektywność', icon: '⇢' },
  { to: '/decoupling', label: 'Dekuplaż', icon: '◐' },
  { to: '/recovery', label: 'Regeneracja', icon: '♥' },
]

function MobileNav() {
  const [moreOpen, setMoreOpen] = useState(false)
  const location = useLocation()
  const moreActive = MOBILE_MORE_LINKS.some(item => location.pathname.startsWith(item.to))
  return <>
    {moreOpen && <div className="mobile-more-sheet" role="dialog" aria-label="Więcej sekcji">
      <button type="button" className="mobile-more-backdrop" aria-label="Zamknij" onClick={() => setMoreOpen(false)} />
      <div className="mobile-more-panel">
        {MOBILE_MORE_LINKS.map(item => <NavLink key={item.to} to={item.to} onClick={() => setMoreOpen(false)} className={({ isActive }) => isActive ? 'active' : ''}><span>{item.icon}</span>{item.label}</NavLink>)}
      </div>
    </div>}
    <nav className="mobile-nav" aria-label="Główna nawigacja">
      <NavLink to="/" end className={({ isActive }) => isActive ? 'active' : ''} onClick={() => setMoreOpen(false)}><span>▦</span>Przegląd</NavLink>
      <NavLink to="/activities" className={({ isActive }) => isActive ? 'active' : ''} onClick={() => setMoreOpen(false)}><span>◷</span>Aktywności</NavLink>
      <NavLink to="/plan" className={({ isActive }) => isActive ? 'active' : ''} onClick={() => setMoreOpen(false)}><span>▤</span>Plan</NavLink>
      <button type="button" className={`mobile-more-button ${moreActive ? 'active' : ''}`} aria-expanded={moreOpen} onClick={() => setMoreOpen(open => !open)}><span>≡</span>Więcej</button>
      <NavLink to="/settings" className={({ isActive }) => isActive ? 'active' : ''} onClick={() => setMoreOpen(false)}><span>⚙</span>Ustawienia</NavLink>
    </nav>
  </>
}

function AppLayout() {
  return <div className="app-layout"><aside className="sidebar"><Link to="/" className="brand"><span className="brand-mark">G</span><span>Garmin <b>Hub</b></span></Link><p className="nav-caption">TRENING</p><nav className="main-nav"><NavLink to="/" end className={({ isActive }) => isActive ? 'active' : ''}><span>▦</span>Przegląd</NavLink><NavLink to="/activities" className={({ isActive }) => isActive ? 'active' : ''}><span>◷</span>Aktywności</NavLink><NavLink to="/plan" className={({ isActive }) => isActive ? 'active' : ''}><span>▤</span>Plan treningowy</NavLink><NavLink to="/load" className={({ isActive }) => isActive ? 'active' : ''}><span>⌁</span>Obciążenie</NavLink><NavLink to="/efficiency" className={({ isActive }) => isActive ? 'active' : ''}><span>⇢</span>Efektywność</NavLink><NavLink to="/decoupling" className={({ isActive }) => isActive ? 'active' : ''}><span>◐</span>Dekuplaż</NavLink><NavLink to="/recovery" className={({ isActive }) => isActive ? 'active' : ''}><span>♥</span>Regeneracja</NavLink></nav><div className="sidebar-bottom"><div className="privacy-tag"><span className="status-pulse" /><span><b>Dane lokalne</b><small>nic nie opuszcza komputera</small></span></div><NavLink to="/settings" className={({ isActive }) => `settings-link ${isActive ? 'active' : ''}`}><span>⚙</span>Ustawienia</NavLink></div></aside><main className="main-content"><div className="mobile-brand"><Link to="/" className="brand"><span className="brand-mark">G</span><span>Garmin <b>Hub</b></span></Link></div><Routes><Route path="/" element={<DashboardPage />} /><Route path="/activities" element={<ActivitiesPage />} /><Route path="/activities/:activityId" element={<ActivityDetailPage />} /><Route path="/load" element={<LoadPage />} /><Route path="/efficiency" element={<EfficiencyPage />} /><Route path="/decoupling" element={<DecouplingPage />} /><Route path="/recovery" element={<RecoveryPage />} /><Route path="/plan" element={<Suspense fallback={<Header title="Plan treningowy" subtitle="Wczytuję kalendarz i ustawienia…" />}><TrainingPage /></Suspense>} /><Route path="/settings" element={<SettingsPage />} /><Route path="*" element={<><Header title="Nie znaleziono strony" subtitle="Ten widok nie istnieje." /><Link className="text-link" to="/">Wróć do przeglądu →</Link></>} /></Routes><footer className="footer"><span>Garmin Training Data Hub</span><span>Dane zostają na tym komputerze</span></footer></main><MobileNav /></div>
}

function App() { return <BrowserRouter><AppLayout /></BrowserRouter> }
export default App
