export type Metric = { known_sum: number | null; known_activities: number; missing_activities: number }
export type Activity = {
  activity_id: string
  local_date: string | null
  start_utc: string | null
  activity_name: string | null
  garmin_type: string | null
  category: string
  classification_source: string
  detail_status: string
  fit_status: string
  fit_count: number
  training_load: number | null
  fit_sessions: number
  single_fit_session: boolean
  timer_s: number | null
  distance_m: number | null
  average_hr_bpm: number | null
  max_hr_bpm: number | null
  average_speed_mps: number | null
  average_cadence_rpm: number | null
}
export type Dashboard = {
  range: { start_date: string; end_date: string }
  summary: { activities: number; with_fit: number; distance_m: Metric; timer_s: Metric; training_load: Metric }
  categories: Array<{ category: string; activities: number }>
  history: Array<{ date: string; activities: number; distance_m: Metric; timer_s: Metric; training_load: Metric }>
  freshness: Record<string, string | null>
  recent: Activity[]
  goal: { status: string; goal: TrainingGoal | null }
}
export type TrainingGoal = { goal_type: string; event_name: string; event_date: string; target_time_s: number; updated_utc: string }
export type ActivityPage = { items: Activity[]; total: number; page: number; page_size: number; categories: string[] }
export type FitRecord = {
  seq: number; timestamp_utc: string | null; distance_m: number | null; speed_mps: number | null
  hr_bpm: number | null; cadence_rpm: number | null; power_w: number | null; gap_before: boolean
}
export type FitSession = {
  seq: number; start_utc: string | null; end_utc: string | null; sport: string | null; sub_sport: string | null
  timer_s: number | null; elapsed_s: number | null; distance_m: number | null
  average_hr_bpm: number | null; max_hr_bpm: number | null; average_speed_mps: number | null
  max_speed_mps: number | null; average_cadence_rpm: number | null; average_power_w: number | null
}
export type ActivityDetail = {
  activity: Activity
  fit: {
    status: string; reason: string | null; decoder_version: string | null; sessions: FitSession[]
    laps: FitSession[]; records: FitRecord[]; record_count: number; sampled: boolean
    sample_stride?: number; gaps: Array<{ from_utc: string; to_utc: string; duration_s: number }>
    gaps_count: number
    garmin_reported_zones: Record<string, number | null> | null
  }
}
export type SyncStatus = {
  status: string; job_id: string | null; stage: string | null
  progress: { current: number; total: number | null } | null
  started_utc: string | null; finished_utc: string | null; days: number | null
  stages: Record<string, { status: string; result: Record<string, unknown> | null; error: string | null }>
  error: string | null
}
export type Settings = {
  mode: string; garmin_key_configured: boolean; database_ready: boolean; frontend_available: boolean
  api_docs_path: string; database: { schema_version: number | null; last_sync_status: string | null }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { ...init, headers: { Accept: 'application/json', ...init?.headers } })
  const payload = await response.json().catch(() => ({})) as { detail?: string }
  if (!response.ok) throw new Error(payload.detail ?? `API zwróciło HTTP ${response.status}`)
  return payload as T
}

export const api = {
  dashboard: (start: string, end: string) => request<Dashboard>(`/api/v1/dashboard?start_date=${start}&end_date=${end}`),
  activities: (params: URLSearchParams) => request<ActivityPage>(`/api/v1/activities?${params}`),
  activity: (id: string) => request<ActivityDetail>(`/api/v1/activities/${encodeURIComponent(id)}`),
  syncStatus: () => request<SyncStatus>('/api/v1/sync'),
  startSync: (days: number, includeExport: boolean) => request<SyncStatus>('/api/v1/sync', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ days, include_export: includeExport }),
  }),
  settings: () => request<Settings>('/api/v1/settings'),
  saveGoal: (goal: Omit<TrainingGoal, 'updated_utc'>) => request<{ status: string; goal: TrainingGoal }>('/api/v1/goal', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(goal),
  }),
  clearGoal: () => request<{ status: string; goal: null }>('/api/v1/goal', { method: 'DELETE' }),
}

export function formatDate(value: string | null | undefined) {
  if (!value) return '—'
  const [year, month, day] = value.slice(0, 10).split('-')
  return `${day}.${month}.${year}`
}
export const number = new Intl.NumberFormat('pl-PL', { maximumFractionDigits: 1 })
export const duration = (seconds: number | null | undefined) => {
  if (seconds == null) return '—'
  const total = Math.round(seconds)
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  return hours ? `${hours} h ${String(minutes).padStart(2, '0')} min` : `${minutes} min`
}
export const distance = (metres: number | null | undefined) => metres == null ? '—' : `${number.format(metres / 1000)} km`
export const preciseDuration = (seconds: number | null | undefined) => {
  if (seconds == null) return '—'
  const total = Math.round(seconds * 100) / 100
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const remaining = total % 60
  const secondsLabel = new Intl.NumberFormat('pl-PL', {
    minimumIntegerDigits: 2,
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(remaining)
  return hours
    ? `${hours}:${String(minutes).padStart(2, '0')}:${secondsLabel}`
    : `${minutes}:${secondsLabel}`
}
export const preciseDistance = (metres: number | null | undefined) => metres == null
  ? '—'
  : `${new Intl.NumberFormat('pl-PL', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(metres / 1000)} km`
export const categoryName = (value: string) => value.replaceAll('_', ' ')
