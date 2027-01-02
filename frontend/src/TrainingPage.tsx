import { useCallback, useEffect, useMemo, useState } from 'react'
import type { FormEvent } from 'react'
import FullCalendar from '@fullcalendar/react'
import dayGridPlugin from '@fullcalendar/daygrid'
import interactionPlugin from '@fullcalendar/interaction'
import plLocale from '@fullcalendar/core/locales/pl'
import { Link, useNavigate } from 'react-router-dom'
import { api, formatDate } from './api'
import type { AthleteProfile, CalendarEvent, GoalInput, PlannedWorkout, TrainingCycle, TrainingGoal, TrainingMatch, TrainingPlan } from './api'
import { Badge, Button, Card } from './components/ui'
import { color } from './theme'
import './App.css'

const DAY_OPTIONS = [
  ['mon', 'Pon'], ['tue', 'Wt'], ['wed', 'Śr'], ['thu', 'Czw'],
  ['fri', 'Pt'], ['sat', 'Sob'], ['sun', 'Nd'],
]
const GOAL_TYPES = [['half_marathon', 'Półmaraton'], ['marathon', 'Maraton'], ['10k', '10 km'], ['5k', '5 km'], ['other', 'Inny']]
const SPORTS = [['running', 'Bieganie'], ['crossfit', 'CrossFit'], ['walking', 'Marsz'], ['strength', 'Siła'], ['rest', 'Odpoczynek'], ['other', 'Inny']]
const CYCLE_TYPES = [['macro', 'Makrocykl'], ['phase', 'Faza'], ['meso', 'Mezocykl'], ['micro', 'Mikrocykl']]
const emptyProfile: AthleteProfile = {
  available_days: [], sessions_per_week: null, preferred_times: [], preferences: [], limitations: [], supplementary_sports: [],
}
const emptyGoal = (): GoalInput => ({ goal_type: 'half_marathon', event_name: '', event_date: '', distance_m: 21097.5,
  target_time_s: 6900, priority: 1, status: 'active', is_primary: false })
const dateOnly = (value: Date) => `${value.getFullYear()}-${String(value.getMonth() + 1).padStart(2, '0')}-${String(value.getDate()).padStart(2, '0')}`
const commaList = (value: string) => value.split(/[\n,;]/).map((part) => part.trim()).filter(Boolean)
const listText = (values: string[]) => values.join(', ')

function datesForMonth() {
  const now = new Date()
  return [dateOnly(new Date(now.getFullYear(), now.getMonth(), 1)), dateOnly(new Date(now.getFullYear(), now.getMonth() + 1, 0))]
}
function goalTypeName(value: string) { return GOAL_TYPES.find(([key]) => key === value)?.[1] ?? value }
function cycleTypeName(value: string) { return CYCLE_TYPES.find(([key]) => key === value)?.[1] ?? value }
function workoutStatusName(value: TrainingMatch['status'] | string) {
  return ({ matched_auto: 'dopasowano', matched_manual: 'ręcznie', ambiguous: 'wymaga decyzji', unknown: 'brak danych',
    not_applicable: 'odpoczynek', completed: 'wykonany', planned: 'plan' } as Record<string, string>)[value] ?? value
}

function TrainingPage() {
  const navigate = useNavigate()
  const [profile, setProfile] = useState<AthleteProfile>(emptyProfile)
  const [goals, setGoals] = useState<TrainingGoal[]>([])
  const [plans, setPlans] = useState<TrainingPlan[]>([])
  const [cycles, setCycles] = useState<TrainingCycle[]>([])
  const [events, setEvents] = useState<CalendarEvent[]>([])
  const [matches, setMatches] = useState<TrainingMatch[]>([])
  const [range, setRange] = useState<string[]>(datesForMonth)
  const [selectedGoalId, setSelectedGoalId] = useState('')
  const [selectedPlanId, setSelectedPlanId] = useState('')
  const [profileText, setProfileText] = useState({ preferred_times: '', preferences: '', limitations: '', supplementary_sports: '' })
  const [goal, setGoal] = useState<GoalInput>(emptyGoal())
  const [editingGoal, setEditingGoal] = useState<string | null>(null)
  const [planTitle, setPlanTitle] = useState('')
  const [cycle, setCycle] = useState<Partial<TrainingCycle> & { title: string; cycle_type: TrainingCycle['cycle_type']; start_date: string; end_date: string }>({
    title: '', cycle_type: 'macro', start_date: '', end_date: '', parent_id: null, sort_order: 0,
  })
  const [editingCycle, setEditingCycle] = useState<string | null>(null)
  const [workout, setWorkout] = useState<Partial<PlannedWorkout> & { name: string; local_date: string; sport: PlannedWorkout['sport']; stepsText: string }>({
    name: '', local_date: '', sport: 'running', notes: '', stepsText: '[\n  { "type": "work", "duration_s": 3600 }\n]', status: 'planned', cycle_id: null,
  })
  const [editingWorkout, setEditingWorkout] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)

  const refreshMeta = useCallback(async () => {
    const [profileResult, goalsResult] = await Promise.all([api.profile(), api.goals(true)])
    setProfile(profileResult.profile)
    setProfileText({
      preferred_times: listText(profileResult.profile.preferred_times), preferences: listText(profileResult.profile.preferences),
      limitations: listText(profileResult.profile.limitations), supplementary_sports: listText(profileResult.profile.supplementary_sports),
    })
    setGoals(goalsResult.items)
    if (!selectedGoalId || !goalsResult.items.some((item) => item.goal_id === selectedGoalId)) {
      setSelectedGoalId(goalsResult.items.find((item) => item.is_primary)?.goal_id ?? goalsResult.items.find((item) => item.status === 'active')?.goal_id ?? '')
    }
  }, [selectedGoalId])

  useEffect(() => {
    let active = true
    void refreshMeta().catch((reason: unknown) => {
      if (active) setError(reason instanceof Error ? reason.message : 'Nie udało się wczytać planowania')
    }).finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [refreshMeta])

  useEffect(() => {
    if (!selectedGoalId) { setPlans([]); setSelectedPlanId(''); return }
    let active = true
    void api.plans(selectedGoalId).then((items) => {
      if (!active) return
      setPlans(items)
      if (!items.some((item) => item.plan_id === selectedPlanId)) setSelectedPlanId(items.find((item) => item.status === 'active')?.plan_id ?? items[0]?.plan_id ?? '')
    }).catch((reason: unknown) => { if (active) setError(reason instanceof Error ? reason.message : 'Błąd odczytu planów') })
    return () => { active = false }
  }, [selectedGoalId, selectedPlanId])

  const refreshCalendar = useCallback(async () => {
    if (!range[0] || !range[1]) return
    const data = await api.calendar(range[0], range[1])
    setEvents(data.events)
    setMatches(data.matches.items)
  }, [range])
  useEffect(() => {
    let active = true
    void refreshCalendar().catch((reason: unknown) => { if (active) setError(reason instanceof Error ? reason.message : 'Błąd odczytu kalendarza') })
    return () => { active = false }
  }, [refreshCalendar])

  useEffect(() => {
    if (!selectedPlanId) { setCycles([]); return }
    let active = true
    void api.cycles(selectedPlanId).then((items) => { if (active) setCycles(items) })
      .catch((reason: unknown) => { if (active) setError(reason instanceof Error ? reason.message : 'Błąd odczytu periodyzacji') })
    return () => { active = false }
  }, [selectedPlanId])

  const selectedPlan = plans.find((item) => item.plan_id === selectedPlanId)
  const cycleParents = useMemo(() => {
    const expected = ({ macro: null, phase: 'macro', meso: 'phase', micro: 'meso' } as const)[cycle.cycle_type]
    return expected ? cycles.filter((item) => item.cycle_type === expected) : []
  }, [cycle.cycle_type, cycles])

  async function saveProfile(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setSaving(true); setError(null); setMessage(null)
    try {
      const saved = await api.saveProfile({ ...profile, ...Object.fromEntries(
        Object.entries(profileText).map(([key, value]) => [key, commaList(value)]),
      ) } as AthleteProfile)
      setProfile(saved.profile); setMessage('Profil zapisany lokalnie.')
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Nie udało się zapisać profilu') }
    finally { setSaving(false) }
  }

  function editGoal(item: TrainingGoal) {
    setEditingGoal(item.goal_id ?? null)
    setGoal({ goal_type: item.goal_type, event_name: item.event_name, event_date: item.event_date,
      distance_m: item.distance_m ?? null, target_time_s: item.target_time_s ?? null,
      priority: item.priority ?? 3, status: item.status ?? 'active', is_primary: item.is_primary ?? false })
  }
  async function saveGoal(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setSaving(true); setError(null); setMessage(null)
    try {
      const payload = { ...goal, event_name: goal.event_name.trim(),
        distance_m: goal.distance_m == null ? null : Number(goal.distance_m),
        target_time_s: goal.target_time_s == null ? null : Number(goal.target_time_s) }
      const saved = editingGoal ? await api.updateGoal(editingGoal, payload) : await api.createGoal(payload)
      setGoal(emptyGoal()); setEditingGoal(null); setMessage(`Zapisano cel „${saved.event_name}”.`); await refreshMeta()
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Nie udało się zapisać celu') }
    finally { setSaving(false) }
  }

  async function makePrimary(goalId: string) {
    try { await api.setPrimaryGoal(goalId); await refreshMeta(); setMessage('Zmieniono główny cel dashboardu.') }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Nie udało się ustawić celu') }
  }
  async function archive(goalId: string) {
    try { await api.archiveGoal(goalId); await refreshMeta(); setMessage('Cel przeniesiono do archiwum.') }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Nie udało się archiwizować celu') }
  }
  async function addPlan(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!selectedGoalId || !planTitle.trim()) return
    try {
      const created = await api.createPlan({ goal_id: selectedGoalId, title: planTitle.trim(), status: 'active' })
      setPlanTitle(''); setSelectedPlanId(created.plan_id); setMessage('Utworzono plan treningowy.')
      setPlans(await api.plans(selectedGoalId))
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Nie udało się utworzyć planu') }
  }
  async function saveCycle(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!selectedPlanId || !cycle.start_date || !cycle.end_date) return
    setSaving(true); setError(null)
    try {
      const payload = { cycle_type: cycle.cycle_type, title: cycle.title, start_date: cycle.start_date,
        end_date: cycle.end_date, parent_id: cycle.parent_id ?? null, sort_order: cycle.sort_order ?? 0 }
      const saved = editingCycle ? await api.updateCycle(editingCycle, payload) : await api.createCycle(selectedPlanId, payload)
      setCycles(await api.cycles(selectedPlanId)); setEditingCycle(null)
      setCycle({ title: '', cycle_type: 'macro', start_date: '', end_date: '', parent_id: null, sort_order: 0 })
      setMessage(`Zapisano ${cycleTypeName(saved.cycle_type).toLowerCase()}.`)
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Nie udało się zapisać periodyzacji') }
    finally { setSaving(false) }
  }
  async function saveWorkout(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!selectedPlanId) { setError('Najpierw utwórz plan dla wybranego celu.'); return }
    setSaving(true); setError(null)
    try {
      const steps = JSON.parse(workout.stepsText) as PlannedWorkout['steps']
      const payload = { plan_id: selectedPlanId, cycle_id: workout.cycle_id ?? null, local_date: workout.local_date,
        sport: workout.sport, name: workout.name.trim(), notes: workout.notes ?? '', steps, status: workout.status ?? 'planned' }
      if (editingWorkout) await api.updateWorkout(editingWorkout, payload)
      else await api.createWorkout(payload)
      setEditingWorkout(null); setWorkout({ name: '', local_date: '', sport: 'running', notes: '', stepsText: '[\n  { "type": "work", "duration_s": 3600 }\n]', status: 'planned', cycle_id: null })
      await refreshCalendar(); setMessage('Zapisano trening w planie.')
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Struktura kroków nie jest poprawnym JSON-em') }
    finally { setSaving(false) }
  }
  async function editWorkoutById(workoutId: string) {
    try {
      const items = await api.workouts(range[0], range[1])
      const item = items.find((candidate) => candidate.workout_id === workoutId)
      if (!item) return
      setEditingWorkout(item.workout_id)
      setWorkout({ ...item, stepsText: JSON.stringify(item.steps, null, 2) })
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Nie udało się wczytać treningu') }
  }
  async function onCalendarDrop(info: { event: { id: string; startStr: string }; revert: () => void }) {
    if (!info.event.id.startsWith('planned:')) { info.revert(); return }
    const workoutId = info.event.id.slice('planned:'.length)
    try {
      const items = await api.workouts(range[0], range[1])
      const item = items.find((candidate) => candidate.workout_id === workoutId)
      if (!item) throw new Error('Nie znaleziono treningu w aktualnym zakresie.')
      await api.updateWorkout(workoutId, { ...item, local_date: info.event.startStr })
      await refreshCalendar(); setMessage('Przeniesiono trening w kalendarzu.')
    } catch (reason) { info.revert(); setError(reason instanceof Error ? reason.message : 'Nie udało się przenieść treningu') }
  }
  async function deleteWorkout() {
    if (!editingWorkout) return
    try { await api.deleteWorkout(editingWorkout); setEditingWorkout(null); await refreshCalendar(); setMessage('Usunięto planowany trening.') }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Nie udało się usunąć treningu') }
  }
  async function chooseMatch(match: TrainingMatch, activityId: string) {
    try { await api.matchWorkout(match.workout_id, activityId); await refreshCalendar(); setMessage('Ręcznie przypisano aktywność.') }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Nie udało się przypisać aktywności') }
  }
  async function clearMatch(match: TrainingMatch) {
    try { await api.clearWorkoutMatch(match.workout_id); await refreshCalendar(); setMessage('Usunięto ręczne przypisanie.') }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Nie udało się rozłączyć aktywności') }
  }

  const fullCalendarEvents = events.map((event) => ({
    id: event.id, title: `${event.kind === 'planned' ? 'Plan' : 'Wykonano'} · ${event.title}`,
    start: event.start, allDay: true, editable: event.kind === 'planned',
    backgroundColor: event.kind === 'actual' ? color('actual-bg') : event.status === 'ambiguous' ? color('amber-tint') : color('info-tint'),
    borderColor: event.kind === 'actual' ? color('actual-border') : event.status === 'ambiguous' ? color('amber-border') : color('info-border'),
    textColor: color('text'), extendedProps: { kind: event.kind, activity_id: event.activity_id, workout_id: event.workout_id },
  }))

  return <>
    <div className="page-heading"><div><p className="eyebrow">PLANOWANIE</p><h1>Plan treningowy</h1><p className="lede">Cele, periodyzacja, planowane sesje oraz rozliczenie z aktywnościami.</p></div></div>
    {error && <Card className="error-state"><span className="error-mark">!</span><div><strong>Wystąpił problem</strong><p>{error}</p></div></Card>}
    {message && <Card className="planning-message">{message}</Card>}
    {loading ? <Card><p className="muted">Wczytuję profil i plany…</p></Card> : <div className="planning-grid">
      <Card className="planning-card profile-card"><div className="panel-heading"><div><p className="eyebrow">PROFIL</p><h2>Profil sportowca</h2></div><Badge tone="green">lokalnie</Badge></div>
        <form className="planning-form" onSubmit={(event) => void saveProfile(event)}>
          <label>Dostępne dni tygodnia<div className="weekday-pills">{DAY_OPTIONS.map(([key, label]) => <label key={key}><input type="checkbox" checked={profile.available_days.includes(key)} onChange={(event) => setProfile({ ...profile, available_days: event.target.checked ? [...profile.available_days, key] : profile.available_days.filter((day) => day !== key) })} /><span>{label}</span></label>)}</div></label>
          <label>Sesje w tygodniu<input type="number" min="1" max="14" value={profile.sessions_per_week ?? ''} onChange={(event) => setProfile({ ...profile, sessions_per_week: event.target.value ? Number(event.target.value) : null })} /></label>
          <label>Pory dnia<input value={profileText.preferred_times} onChange={(event) => setProfileText({ ...profileText, preferred_times: event.target.value })} placeholder="rano, wieczorem" /></label>
          <label>Preferencje<input value={profileText.preferences} onChange={(event) => setProfileText({ ...profileText, preferences: event.target.value })} placeholder="np. spokojne biegi" /></label>
          <label>Ograniczenia<input value={profileText.limitations} onChange={(event) => setProfileText({ ...profileText, limitations: event.target.value })} placeholder="np. dostępność sprzętu" /></label>
          <label>Sporty uzupełniające<input value={profileText.supplementary_sports} onChange={(event) => setProfileText({ ...profileText, supplementary_sports: event.target.value })} placeholder="np. CrossFit" /></label>
          <Button type="submit" disabled={saving}>{saving ? 'Zapisuję…' : 'Zapisz profil'}</Button>
        </form>
      </Card>

      <Card className="planning-card goals-card"><div className="panel-heading"><div><p className="eyebrow">CELE</p><h2>Cele sportowe</h2></div><Badge>{goals.filter((item) => item.status === 'active').length} aktywne</Badge></div>
        {goals.length ? <div className="goal-list">{goals.map((item) => <div className={`training-goal-row ${item.status === 'archived' ? 'archived' : ''}`} key={item.goal_id}>
          <div><strong>{item.event_name}</strong><small>{goalTypeName(item.goal_type)} · {formatDate(item.event_date)}{item.distance_m ? ` · ${(item.distance_m / 1000).toFixed(2)} km` : ''}{item.target_time_s ? ` · cel ${Math.floor(item.target_time_s / 3600) ? `${Math.floor(item.target_time_s / 3600)} h ` : ''}${Math.floor(item.target_time_s % 3600 / 60)} min` : ''}</small></div>
          <div className="training-goal-actions">{item.is_primary && <Badge tone="green">główny</Badge>}{item.status === 'active' && !item.is_primary && <Button variant="ghost" onClick={() => void makePrimary(item.goal_id!)}>Ustaw główny</Button>}{item.status === 'active' && <Button variant="ghost" onClick={() => editGoal(item)}>Edytuj</Button>}{item.status === 'active' && <Button variant="ghost" onClick={() => void archive(item.goal_id!)}>Archiwizuj</Button>}</div>
        </div>)}</div> : <p className="muted">Dodaj cel, żeby powiązać z nim plan treningowy.</p>}
        <form className="planning-form goal-edit-form" onSubmit={(event) => void saveGoal(event)}>
          <h3>{editingGoal ? 'Edytuj cel' : 'Dodaj cel'}</h3>
          <div className="form-two"><label>Rodzaj<select value={goal.goal_type} onChange={(event) => setGoal({ ...goal, goal_type: event.target.value })}>{GOAL_TYPES.map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label><label>Nazwa<input required maxLength={80} value={goal.event_name} onChange={(event) => setGoal({ ...goal, event_name: event.target.value })} /></label></div>
          <div className="form-three"><label>Data<input required type="date" value={goal.event_date} onChange={(event) => setGoal({ ...goal, event_date: event.target.value })} /></label><label>Dystans (km)<input type="number" min="0.1" max="200" step="0.01" value={goal.distance_m == null ? '' : goal.distance_m / 1000} onChange={(event) => setGoal({ ...goal, distance_m: event.target.value ? Number(event.target.value) * 1000 : null })} /></label><label>Cel czasu (min)<input type="number" min="1" max="2880" step="1" value={goal.target_time_s == null ? '' : Math.round(goal.target_time_s / 60)} onChange={(event) => setGoal({ ...goal, target_time_s: event.target.value ? Number(event.target.value) * 60 : null })} /></label></div>
          <label>Priorytet (1 = najwyższy)<input type="number" min="1" max="5" value={goal.priority ?? 3} onChange={(event) => setGoal({ ...goal, priority: Number(event.target.value) })} /></label>
          <label className="check-row"><input type="checkbox" checked={goal.is_primary ?? false} onChange={(event) => setGoal({ ...goal, is_primary: event.target.checked })} /> Główny cel pokazywany na dashboardzie</label>
          <div className="planning-actions"><Button type="submit" disabled={saving}>{editingGoal ? 'Zapisz zmiany' : 'Dodaj cel'}</Button>{editingGoal && <Button type="button" variant="outline" onClick={() => { setEditingGoal(null); setGoal(emptyGoal()) }}>Anuluj</Button>}</div>
        </form>
      </Card>

      <Card className="planning-card plan-card"><div className="panel-heading"><div><p className="eyebrow">PLAN</p><h2>Plan i periodyzacja</h2></div></div>
        <label>Cel planu<select value={selectedGoalId} onChange={(event) => setSelectedGoalId(event.target.value)}><option value="">Wybierz cel</option>{goals.filter((item) => item.status === 'active').map((item) => <option key={item.goal_id} value={item.goal_id}>{item.event_name}</option>)}</select></label>
        <form className="inline-form" onSubmit={(event) => void addPlan(event)}><label>Nazwa planu<input required maxLength={100} value={planTitle} onChange={(event) => setPlanTitle(event.target.value)} placeholder="np. Przygotowanie startowe" /></label><Button type="submit" disabled={!selectedGoalId}>Utwórz plan</Button></form>
        {plans.length > 0 && <label>Plan<select value={selectedPlanId} onChange={(event) => setSelectedPlanId(event.target.value)}>{plans.map((item) => <option key={item.plan_id} value={item.plan_id}>{item.title} · {item.status}</option>)}</select></label>}
        {!selectedPlan && <p className="muted small">Wybierz cel i utwórz plan, żeby dodać periodyzację i sesje.</p>}
        {selectedPlan && <>
          <div className="cycle-list">{cycles.map((item) => <div className="cycle-row" key={item.cycle_id}><span className={`cycle-mark cycle-${item.cycle_type}`} /><div><strong>{cycleTypeName(item.cycle_type)} · {item.title}</strong><small>{formatDate(item.start_date)} – {formatDate(item.end_date)}</small></div><Button variant="ghost" onClick={() => { setEditingCycle(item.cycle_id); setCycle({ ...item }) }}>Edytuj</Button></div>)}</div>
          <form className="planning-form cycle-form" onSubmit={(event) => void saveCycle(event)}><h3>{editingCycle ? 'Edytuj okres' : 'Dodaj okres periodyzacji'}</h3>
            <div className="form-two"><label>Poziom<select value={cycle.cycle_type} onChange={(event) => setCycle({ ...cycle, cycle_type: event.target.value as TrainingCycle['cycle_type'], parent_id: null })}>{CYCLE_TYPES.map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label><label>Nazwa<input required maxLength={100} value={cycle.title} onChange={(event) => setCycle({ ...cycle, title: event.target.value })} /></label></div>
            {cycle.cycle_type !== 'macro' && <label>Okres nadrzędny<select required value={cycle.parent_id ?? ''} onChange={(event) => setCycle({ ...cycle, parent_id: event.target.value || null })}><option value="">Wybierz {cycleTypeName(({ phase: 'macro', meso: 'phase', micro: 'meso' } as const)[cycle.cycle_type])}</option>{cycleParents.map((item) => <option key={item.cycle_id} value={item.cycle_id}>{item.title}</option>)}</select></label>}
            <div className="form-two"><label>Od<input required type="date" value={cycle.start_date} onChange={(event) => setCycle({ ...cycle, start_date: event.target.value })} /></label><label>Do<input required type="date" min={cycle.start_date || undefined} value={cycle.end_date} onChange={(event) => setCycle({ ...cycle, end_date: event.target.value })} /></label></div>
            <div className="planning-actions"><Button type="submit" disabled={saving}>{editingCycle ? 'Zapisz okres' : 'Dodaj okres'}</Button>{editingCycle && <Button type="button" variant="outline" onClick={() => { setEditingCycle(null); setCycle({ title: '', cycle_type: 'macro', start_date: '', end_date: '', parent_id: null, sort_order: 0 }) }}>Anuluj</Button>}</div>
          </form>
        </>}
      </Card>

      <Card className="planning-card calendar-card"><div className="panel-heading"><div><p className="eyebrow">KALENDARZ</p><h2>Kalendarz treningowy</h2></div><div className="calendar-legend"><Badge tone="blue">plan</Badge><Badge tone="green">wykonanie</Badge></div></div>
        <p className="muted small">Kliknij dzień, żeby zaplanować sesję. Przeciągnij plan na inną datę. Wykonane aktywności pozostają bez zmian.</p>
        <div className="calendar-frame"><FullCalendar plugins={[dayGridPlugin, interactionPlugin]} initialView="dayGridMonth" locale={plLocale}
          headerToolbar={{ left: 'prev,next today', center: 'title', right: 'dayGridMonth,dayGridWeek' }} buttonText={{ today: 'Dziś', month: 'Miesiąc', week: 'Tydzień' }}
          events={fullCalendarEvents} editable selectable dateClick={(info) => { setEditingWorkout(null); setWorkout({ name: '', local_date: info.dateStr, sport: 'running', notes: '', stepsText: '[\n  { "type": "work", "duration_s": 3600 }\n]', status: 'planned', cycle_id: null }) }}
          eventClick={(info) => { const props = info.event.extendedProps as { kind?: string; activity_id?: string; workout_id?: string }; if (props.kind === 'actual' && props.activity_id) navigate(`/trening/aktywnosci/${encodeURIComponent(props.activity_id)}`); else if (props.workout_id) void editWorkoutById(props.workout_id) }}
          eventDrop={(info) => void onCalendarDrop({ event: { id: info.event.id, startStr: info.event.startStr }, revert: info.revert })}
          datesSet={(info) => setRange([dateOnly(info.start), dateOnly(new Date(info.end.getTime() - 86400000))])} height="auto" />
        </div>
        {(workout.local_date || editingWorkout) && <form className="planning-form workout-form" onSubmit={(event) => void saveWorkout(event)}><div className="panel-heading"><h3>{editingWorkout ? 'Edytuj planowany trening' : 'Nowy trening'}</h3><Button type="button" variant="ghost" onClick={() => { setEditingWorkout(null); setWorkout({ name: '', local_date: '', sport: 'running', notes: '', stepsText: '[\n  { "type": "work", "duration_s": 3600 }\n]', status: 'planned', cycle_id: null }) }}>Zamknij</Button></div>
          <div className="form-three"><label>Data<input required type="date" value={workout.local_date} onChange={(event) => setWorkout({ ...workout, local_date: event.target.value })} /></label><label>Sport<select value={workout.sport} onChange={(event) => setWorkout({ ...workout, sport: event.target.value as PlannedWorkout['sport'], stepsText: event.target.value === 'rest' ? '[]' : workout.stepsText })}>{SPORTS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label><label>Okres<select value={workout.cycle_id ?? ''} onChange={(event) => setWorkout({ ...workout, cycle_id: event.target.value || null })}><option value="">Bez przypisania</option>{cycles.map((item) => <option key={item.cycle_id} value={item.cycle_id}>{cycleTypeName(item.cycle_type)} · {item.title}</option>)}</select></label></div>
          <label>Nazwa<input required maxLength={100} value={workout.name} onChange={(event) => setWorkout({ ...workout, name: event.target.value })} placeholder="np. Bieg spokojny" /></label>
          <label>Kroki treningu (JSON)<textarea rows={7} value={workout.stepsText} onChange={(event) => setWorkout({ ...workout, stepsText: event.target.value })} disabled={workout.sport === 'rest'} /></label>
          <label>Notatki<textarea rows={2} maxLength={2000} value={workout.notes ?? ''} onChange={(event) => setWorkout({ ...workout, notes: event.target.value })} /></label>
          <div className="planning-actions"><Button type="submit" disabled={!selectedPlanId || saving}>{editingWorkout ? 'Zapisz trening' : 'Dodaj trening'}</Button>{editingWorkout && <Button type="button" variant="outline" onClick={() => void deleteWorkout()}>Usuń</Button>}</div>
        </form>}
      </Card>

      <Card className="planning-card match-card"><div className="panel-heading"><div><p className="eyebrow">WYKONANIE</p><h2>Feedback i plan vs wykonanie</h2></div><Badge>{matches.length} planów</Badge></div>
        <p className="muted small">Feedback RPE, zmęczenie, ból i samopoczucie zapisujesz w szczegółach każdej aktywności.</p>
        {matches.length ? <div className="match-list">{matches.map((match) => {
          const event = events.find((item) => item.kind === 'planned' && item.workout_id === match.workout_id)
          return <div className="match-row" key={match.workout_id}><div><strong>{event?.title ?? 'Planowany trening'}</strong><small>{event ? formatDate(event.start) : ''} · <span className={`match-status status-${match.status}`}>{workoutStatusName(match.status)}</span></small>
            {match.activity && <Link className="text-link" to={`/trening/aktywnosci/${encodeURIComponent(match.activity.activity_id)}`}>{match.activity.activity_name || match.activity.category} · {formatDate(match.activity.local_date)}</Link>}
            {match.status === 'ambiguous' && <div className="match-candidates">{match.candidates.map((candidate) => <Button key={candidate.activity_id} variant="outline" onClick={() => void chooseMatch(match, candidate.activity_id)}>{candidate.activity_name || candidate.category} · {formatDate(candidate.local_date)}</Button>)}</div>}
          </div>{match.status === 'matched_manual' && <Button variant="ghost" onClick={() => void clearMatch(match)}>Rozłącz</Button>}</div>
        })}</div> : <div className="empty-match">Po dodaniu treningów do kalendarza pojawi się tu ich status wykonania.</div>}
      </Card>
    </div>}
  </>
}

export default TrainingPage
