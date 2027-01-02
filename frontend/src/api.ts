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
export type TrainingGoal = {
  goal_id?: string; goal_type: string; event_name: string; event_date: string
  distance_m?: number | null; target_time_s: number | null; priority?: number
  status?: 'active' | 'archived'; is_primary?: boolean; updated_utc: string
}
export type GoalInput = Omit<TrainingGoal, 'goal_id' | 'updated_utc'>
export type AthleteProfile = {
  available_days: string[]; sessions_per_week: number | null; preferred_times: string[]
  preferences: string[]; limitations: string[]; supplementary_sports: string[]
}
export type TrainingPlan = { plan_id: string; goal_id: string; title: string; status: 'draft' | 'active' | 'archived'; created_utc: string; updated_utc: string }
export type TrainingCycle = {
  cycle_id: string; plan_id: string; parent_id: string | null; cycle_type: 'macro' | 'phase' | 'meso' | 'micro'
  title: string; start_date: string; end_date: string; sort_order: number; created_utc: string; updated_utc: string
}
export type WorkoutStep = {
  type: 'warmup' | 'work' | 'recovery' | 'cooldown' | 'repeat'; name?: string
  duration_s?: number; distance_m?: number; repeat_count?: number; steps?: WorkoutStep[]
  target?: { type: 'hr' | 'pace' | 'power' | 'cadence'; unit: 'bpm' | 's_per_km' | 'w' | 'spm'; min: number; max: number | null }
}
export type PlannedWorkout = {
  workout_id: string; plan_id: string; cycle_id: string | null; local_date: string
  sport: 'running' | 'crossfit' | 'walking' | 'strength' | 'rest' | 'other'
  name: string; notes: string; steps: WorkoutStep[]; status: 'planned' | 'skipped'
  created_utc: string; updated_utc: string
}
export type CalendarEvent = {
  id: string; kind: 'planned' | 'actual'; workout_id?: string; activity_id?: string
  title: string; start: string; sport: string; status: string
}
export type TrainingMatch = {
  workout_id: string; status: 'matched_manual' | 'matched_auto' | 'ambiguous' | 'unknown' | 'not_applicable'
  activity: { activity_id: string; local_date: string; activity_name: string | null; category: string; fit_status: string } | null
  candidates: Array<{ activity_id: string; local_date: string; activity_name: string | null; category: string; fit_status: string }>
}
export type TrainingFeedback = {
  activity_id: string; local_date: string | null; rpe: number | null; mood: string | null
  fatigue: number | null; pain: number | null; notes: string; updated_utc: string
}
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
export type ZoneSnapshot = {
  sport: string; captured_utc: string; first_seen_utc: string; last_seen_utc: string; observations: number
  boundary_basis: 'unproven' | 'observed_between_syncs'; valid_from: null; valid_to: null
  historical_boundaries_known: false; method: string | null; max_hr: number | null; resting_hr: number | null
  threshold_hr: number | null; z1_floor: number; z2_floor: number; z3_floor: number; z4_floor: number; z5_floor: number
}
export type ZoneActivity = {
  activity_id: string; local_date: string | null; category: string; zone_sport: string
  reported_total_s: number | null; historical_boundaries_known: false
  garmin_reported: { source: string; zones_s: Record<string, number | null>; total_s: number | null; reason: string | null }
  zone_reference: { status: 'observed_snapshot' | 'none' | 'unknown'; reason: string | null; snapshot: ZoneSnapshot | null }
  fit_estimate: {
    source: string; status: 'available' | 'unavailable'; reason: string | null; active_s: number | null
    zones_s: Record<string, number> | null; coverage_pct: number | null
  }
  rest_vs_fit: {
    status: 'compared' | 'unavailable'; reason: string | null
    difference_s: Record<string, number> | null; difference_pct_points: Record<string, number> | null
    uncertainty: { level: 'medium' | 'high'; reasons: string[] }
  }
  quality_flags: string[]
}
export type ZoneQuality = {
  start_date: string; end_date: string; activities: number; activities_without_local_date: number
  activities_with_flags: number; flags: Record<string, number>; profile_flags: Record<string, string[]>
  garmin_zone_values: Record<string, number>; zone_reference: Record<string, number>
  zone_reference_reasons: Record<string, number>; fit_estimate: Record<string, number>
  historical_boundaries_known: false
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
  api_docs_path: string | null; database: { schema_version: number | null; last_sync_status: string | null }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { ...init, credentials: 'same-origin', headers: { Accept: 'application/json', ...init?.headers } })
  const payload = await response.json().catch(() => ({})) as { detail?: string }
  if (!response.ok) throw new Error(payload.detail ?? `API zwróciło HTTP ${response.status}`)
  return payload as T
}

export type LoadMetric = { known_sum: number | null; known_activities: number; missing_activities: number }
export type LoadWindow = {
  activities: number; activity_days: number
  training_load: LoadMetric; timer_s: LoadMetric; distance_m: LoadMetric
}
export type LoadRatioGroup = { acute_7d: LoadWindow; chronic_28d: LoadWindow; ratio: number | null; ratio_status: string }
export type LoadReport = {
  end_date: string; start_date: string; weeks: number; unknown_local_date_activities: number
  latest: { date: string; groups: Record<string, LoadRatioGroup & { ratio_reading: string }> }
  daily_rolling: { date: string; groups: Record<string, LoadRatioGroup> }[]
  weekly: { week_start: string; week_end: string; window_complete: boolean; groups: Record<string, LoadWindow> }[]
  definitions: Record<string, string>
}

export type EfficiencyStats = {
  sessions: number; median_efficiency: number | null; median_speed_kmh: number | null
  median_pace_s_per_km: number | null; median_avg_hr_bpm: number | null
}
export type EfficiencyScope = 'outdoor' | 'treadmill' | 'all'
export type EfficiencyReport = {
  end_date: string; start_date: string; weeks: number
  criteria: { min_moving_s: number; min_distance_m: number; min_trend_samples: number; trend_days: number }
  groups: Record<EfficiencyScope, {
    label: string; summary: EfficiencyStats
    trend: { recent_28d: EfficiencyStats; previous_28d: EfficiencyStats; change_pct: number | null; reason: string | null }
    weekly: ({ week_start: string; week_end: string; window_complete: boolean } & EfficiencyStats)[]
  }>
  sessions: {
    activity_id: string; local_date: string; category: string; scope: 'outdoor' | 'treadmill' | 'unspecified'
    included: boolean; exclusion_reason: string | null; distance_km: number | null; moving_s: number | null
    speed_kmh: number | null; pace_s_per_km: number | null; avg_hr_bpm: number | null; efficiency: number | null
  }[]
  exclusion_counts: Record<string, number>
  unknown_local_date_activities: number
  definitions: Record<string, string>
}

export type DecouplingStats = { sessions: number; median_decoupling_pct: number | null }
export type DecouplingReport = {
  end_date: string; start_date: string; weeks: number
  criteria: { min_moving_s: number; max_sample_gap_s: number; min_coverage: number; min_week_samples: number }
  groups: Record<EfficiencyScope, {
    label: string; summary: DecouplingStats
    weekly: ({ week_start: string; week_end: string; window_complete: boolean; reason: string | null } & DecouplingStats)[]
  }>
  sessions: {
    activity_id: string; local_date: string; category: string; scope: 'outdoor' | 'treadmill' | 'unspecified'
    moving_s: number | null; samples: number; first_half_efficiency: number | null; second_half_efficiency: number | null
    decoupling_pct: number | null; included: boolean; exclusion_reason: string | null
  }[]
  exclusion_counts: Record<string, number>
  unknown_local_date_activities: number
  definitions: Record<string, string>
}

export type RecoveryMetric = {
  key: string; label: string; source: string; field: string; unit: string; series: string
  window_days: number; known_days: number; missing_days: number
  mean: number | null; latest: number | null; latest_date: string | null
}
export type RecoveryDashboard = {
  start_date: string; end_date: string; days: number
  last_sync_utc: string | null
  last_sync_chunks: { source: string; status: string; chunks: number }[]
  metrics: RecoveryMetric[]
  daily: { date: string; values: Record<string, number | null> }[]
  vo2max_points: { date: string; series: string; value: number }[]
  definitions: Record<string, string>
}

export const api = {
  load: (weeks: number) => request<LoadReport>(`/api/v1/load?weeks=${weeks}`),
  efficiency: (weeks: number) => request<EfficiencyReport>(`/api/v1/running-efficiency?weeks=${weeks}`),
  decoupling: (weeks: number) => request<DecouplingReport>(`/api/v1/aerobic-decoupling?weeks=${weeks}`),
  recoveryDashboard: (days: number) => request<RecoveryDashboard>(`/api/v1/recovery/dashboard?days=${days}`),
  dashboard: (start: string, end: string) => request<Dashboard>(`/api/v1/dashboard?start_date=${start}&end_date=${end}`),
  activities: (params: URLSearchParams) => request<ActivityPage>(`/api/v1/activities?${params}`),
  activity: (id: string) => request<ActivityDetail>(`/api/v1/activities/${encodeURIComponent(id)}`),
  syncStatus: () => request<SyncStatus>('/api/v1/sync'),
  startSync: (days: number, includeExport: boolean) => request<SyncStatus>('/api/v1/sync', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ days, include_export: includeExport }),
  }),
  settings: () => request<Settings>('/api/v1/settings'),
  profile: () => request<{ configured: boolean; profile: AthleteProfile; updated_utc: string | null }>('/api/v1/profile'),
  saveProfile: (profile: AthleteProfile) => request<{ configured: boolean; profile: AthleteProfile; updated_utc: string }>('/api/v1/profile', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(profile),
  }),
  goals: (includeArchived = false) => request<{ items: TrainingGoal[]; include_archived: boolean }>(`/api/v1/goals?include_archived=${includeArchived}`),
  createGoal: (goal: GoalInput) => request<TrainingGoal>('/api/v1/goals', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(goal),
  }),
  updateGoal: (goalId: string, goal: GoalInput) => request<TrainingGoal>(`/api/v1/goals/${encodeURIComponent(goalId)}`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(goal),
  }),
  archiveGoal: (goalId: string) => request<TrainingGoal>(`/api/v1/goals/${encodeURIComponent(goalId)}`, { method: 'DELETE' }),
  setPrimaryGoal: (goalId: string) => request<TrainingGoal>(`/api/v1/goals/${encodeURIComponent(goalId)}/primary`, { method: 'POST' }),
  plans: (goalId?: string) => request<TrainingPlan[]>(`/api/v1/plans${goalId ? `?goal_id=${encodeURIComponent(goalId)}` : ''}`),
  createPlan: (payload: { goal_id: string; title: string; status: TrainingPlan['status'] }) => request<TrainingPlan>('/api/v1/plans', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
  }),
  cycles: (planId: string) => request<TrainingCycle[]>(`/api/v1/plans/${encodeURIComponent(planId)}/cycles`),
  createCycle: (planId: string, payload: Omit<TrainingCycle, 'cycle_id' | 'plan_id' | 'created_utc' | 'updated_utc'>) => request<TrainingCycle>(`/api/v1/plans/${encodeURIComponent(planId)}/cycles`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
  }),
  updateCycle: (cycleId: string, payload: Omit<TrainingCycle, 'cycle_id' | 'plan_id' | 'created_utc' | 'updated_utc'>) => request<TrainingCycle>(`/api/v1/cycles/${encodeURIComponent(cycleId)}`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
  }),
  workouts: (start: string, end: string, planId?: string) => request<PlannedWorkout[]>(`/api/v1/workouts?start_date=${start}&end_date=${end}${planId ? `&plan_id=${encodeURIComponent(planId)}` : ''}`),
  createWorkout: (payload: Omit<PlannedWorkout, 'workout_id' | 'created_utc' | 'updated_utc'>) => request<PlannedWorkout>('/api/v1/workouts', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
  }),
  updateWorkout: (workoutId: string, payload: Omit<PlannedWorkout, 'workout_id' | 'created_utc' | 'updated_utc'>) => request<PlannedWorkout>(`/api/v1/workouts/${encodeURIComponent(workoutId)}`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
  }),
  deleteWorkout: (workoutId: string) => request<void>(`/api/v1/workouts/${encodeURIComponent(workoutId)}`, { method: 'DELETE' }),
  calendar: (start: string, end: string) => request<{ events: CalendarEvent[]; matches: { items: TrainingMatch[]; summary: Record<string, number> } }>(`/api/v1/calendar?start_date=${start}&end_date=${end}`),
  matchWorkout: (workoutId: string, activityId: string) => request<{ status: string; workout_id: string; activity_id: string }>(`/api/v1/matches/${encodeURIComponent(workoutId)}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ activity_id: activityId }),
  }),
  clearWorkoutMatch: (workoutId: string) => request<void>(`/api/v1/matches/${encodeURIComponent(workoutId)}`, { method: 'DELETE' }),
  feedback: (activityId: string) => request<{ activity_id: string; feedback: TrainingFeedback | null }>(`/api/v1/activities/${encodeURIComponent(activityId)}/feedback`),
  saveFeedback: (activityId: string, payload: Omit<TrainingFeedback, 'activity_id' | 'local_date' | 'updated_utc'>) => request<TrainingFeedback>(`/api/v1/activities/${encodeURIComponent(activityId)}/feedback`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
  }),
  deleteFeedback: (activityId: string) => request<void>(`/api/v1/activities/${encodeURIComponent(activityId)}/feedback`, { method: 'DELETE' }),
  saveGoal: (goal: Omit<TrainingGoal, 'updated_utc'>) => request<{ status: string; goal: TrainingGoal }>('/api/v1/goal', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(goal),
  }),
  clearGoal: () => request<{ status: string; goal: null }>('/api/v1/goal', { method: 'DELETE' }),
  zoneProfiles: () => request<{ items: ZoneSnapshot[]; historical_boundaries_known: false; valid_period: string }>('/api/v1/zones/profiles'),
  zoneHistory: (limit: number) => request<{ items: ZoneActivity[]; limit: number; sport: string | null; historical_boundaries_known: false }>(`/api/v1/zones/history?limit=${limit}`),
  zoneQuality: (start: string, end: string) => request<ZoneQuality>(`/api/v1/zones/quality?start_date=${start}&end_date=${end}`),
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
