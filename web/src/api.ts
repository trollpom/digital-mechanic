export type EngineStatus = 'normal' | 'anomaly' | 'check_failed'
export type Quality = 'good' | 'warning' | 'bad'
export type Urgency = 'low' | 'medium' | 'high'

export interface Context {
  vehicle_id: string
  session_id: string
}

export interface Diagnostic extends Context {
  status: EngineStatus
  anomaly_type: string | null
  anomaly_title: string | null
  anomaly_score: number | null
  confidence: number | null
  signal_quality: Quality
  description: string
  model_version: string
}

export interface Session extends Diagnostic {
  checked_at: string
}

export interface Vehicle {
  vehicle_id: string
  garage_no: string
  make: string
  model: string | null
  vehicle_type: string
  engine_model: string
  fuel: string
  sessions: Session[]
}

export interface Source {
  manual: string
  pdf_page: number
  url: string
  title?: string
  excerpt?: string
  presentation?: 'table' | 'text'
}

export interface Draft extends Context {
  id: string
  version: number
  anomaly_type: string
  conclusion: string
  urgency: Urgency
  operations: string[]
  spare_parts: string[]
  references: Source[]
  priority_reason?: string | null
  selected_causes?: InspectionCause[]
  checklist?: ChecklistStep[]
}

export interface ChecklistStep { id: string; cause_id: string; cause: string; action: string; instruction: string; references: Source[]; note?: string; completed?: boolean }
export interface Checklist extends Context { id: string; version: number; ticket_id: string | null; state: string; steps: ChecklistStep[]; selected_causes: InspectionCause[] }
export type FleetDecision = 'pending' | 'ready' | 'next_service' | 'prohibited'
export type FleetStatus = 'normal' | 'attention' | 'urgent' | 'repeat' | 'unavailable'
export interface FleetReportSummary { total: number; normal: number; attention: number; urgent: number; repeat: number; unavailable: number; ready: number; next_service: number; prohibited: number; pending: number }
export interface FleetReportVehicle { vehicle_id: string; garage_no: string; make: string; model: string | null; engine_model: string; session_id: string | null; checked_at: string | null; diagnosis: Diagnostic | null; status: FleetStatus; recommendation: string; reason: string; references: Source[]; decision: FleetDecision; decision_text: string; decision_at: string | null }
export interface FleetReport { id: string; created_at: string; summary: FleetReportSummary; vehicles: FleetReportVehicle[] }
export type FleetReportEntry = Pick<FleetReport, 'id' | 'created_at' | 'summary'>

export interface Reply {
  diagnosis: Diagnostic | null
  text: string
  sources: Source[]
  draft: Draft | null
  mode?: string
  risk?: Urgency | null
  risk_reason?: string | null
}

export interface ResearchSource {
  source_id: string
  kind: 'manual' | 'manufacturer' | 'forum'
  title: string
  url: string
  scope: 'exact' | 'family' | 'unknown'
  relation?: 'supports' | 'context'
  page?: number | null
  note: string
  source_note?: string
}

export interface ResearchResult extends Context {
  state: 'search' | 'hypotheses' | 'normal' | 'repeat_recording' | 'not_applicable' | 'insufficient'
  engine_model: string
  reason?: string
  caveats: string[]
  limitations?: string[]
  evidence?: ResearchSource[]
  hypotheses: {
    id: string
    cause: string
    check: string
    basis: 'symptoms' | 'fault_code' | 'query'
    matched_symptoms: string[]
    evidence: ResearchSource[]
  }[]
  sources?: ResearchSource[]
}

export interface WebResearchSource {
  source_id: string
  title: string
  url: string
  scope: 'exact' | 'unknown'
  excerpt?: string
  content_basis: 'page' | 'search_summary'
}

export interface WebResearchResult extends Context {
  state: 'hypotheses' | 'normal' | 'repeat_recording' | 'not_applicable' | 'insufficient' | 'unavailable'
  engine_model: string
  query: string
  google_url: string
  checked_at: string | null
  cached: boolean
  reason?: string
  caveats: string[]
  hypotheses: { cause: string; evidence: WebResearchSource[] }[]
  sources: WebResearchSource[]
}

export interface InspectionCause {
  id: string
  label: string
  origin: 'manual' | 'web'
  check: string
  references: Source[]
  evidence: WebResearchSource[]
}

export interface InspectionExplanation extends Reply {
  causes: InspectionCause[]
  cause_reason: string
}

export interface InspectionAdditional extends WebResearchResult {
  causes: InspectionCause[]
}

export interface ResearchStatus {
  ready: boolean
  hypotheses?: number
  sources?: number
  forum_sources?: number
}

export interface RepairStage { code: string; title: string; actions: string[]; procedures: Source[]; gaps: string[] }
export interface RepairPlan { cause: string; kind: string; basis: string; stages: RepairStage[]; parts: string[]; general_sources: { title: string; url: string }[] }
export interface RepairReport extends Context { id: string; created_at: string; vehicle_name: string; engine_model: string; selected_causes: string[]; plans: RepairPlan[]; notice: string }

export interface Ticket {
  ticket_id: string
  session_id: string
  created_at: string
}

export interface Receipt {
  ticket_id: string
  status: 'created'
}

async function call<T>(path: string, options?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(`/api${path}`, options)
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new Error('Нет связи с сервером. Повторите попытку.')
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    const detail = body?.detail
    if (typeof detail === 'string' && /[а-яё]/i.test(detail)) throw new Error(detail)
    if (typeof detail?.message === 'string') throw new Error(detail.message)
    if (response.status === 404) throw new Error('Запись не найдена. Проверьте выбранную машину и проверку.')
    if (response.status === 409) throw new Error('Черновик изменился или уже отправлен. Проверьте актуальное состояние заявки.')
    if (response.status === 422) throw new Error('Проверьте введённые данные и повторите попытку.')
    if (response.status === 429) throw new Error('Слишком много запросов. Попробуйте чуть позже.')
    throw new Error('Сервис временно недоступен. Повторите попытку.')
  }
  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}

function post<T>(path: string, body: object, signal?: AbortSignal) {
  return call<T>(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal })
}

export const api = {
  vehicles: (signal?: AbortSignal) => call<{ vehicles: Vehicle[] }>('/vehicles', { signal }),
  health: (signal?: AbortSignal) => call<{ status: string; model_configured?: boolean }>('/health', { signal }),
  context: (context: Context, signal?: AbortSignal) => post<unknown>('/context', context, signal),
  diagnose: (context: Context, signal?: AbortSignal) => post<Reply>('/diagnose', context, signal),
  chat: (context: Context, message: string, signal?: AbortSignal) => post<Reply>('/chat', { ...context, message }, signal),
  researchStatus: (signal?: AbortSignal) => call<ResearchStatus>('/research/status', { signal }),
  researchSearch: (context: Context, message: string, signal?: AbortSignal) => post<ResearchResult>('/research/search', { ...context, message }, signal),
  researchAnalyze: (context: Context, signal?: AbortSignal) => post<ResearchResult>('/research/analyze', context, signal),
  researchWeb: (context: Context, signal?: AbortSignal) => post<WebResearchResult>('/research/web', context, signal),

  explainInspection: (context: Context, signal?: AbortSignal) => post<InspectionExplanation>('/inspection/explain', context, signal),
  additionalInspection: (context: Context, signal?: AbortSignal) => post<InspectionAdditional>('/inspection/web', context, signal),
  inspectionDraft: (context: Context, choiceIds: string[], signal?: AbortSignal) => post<Draft>('/inspection/draft', { ...context, choice_ids: choiceIds }, signal),
  repairRecommendations: (context: Context, choiceIds: string[], signal?: AbortSignal) => post<RepairReport>('/repair/reports', { ...context, choice_ids: choiceIds }, signal),
  prepare: (context: Context, signal?: AbortSignal) => post<Reply>('/tickets/draft', context, signal),
  confirm: (draft: Draft, signal?: AbortSignal) => post<Receipt>('/tickets/confirm', {
    draft_id: draft.id,
    version: draft.version,
    vehicle_id: draft.vehicle_id,
    session_id: draft.session_id,
  }, signal),
  checklists: (signal?: AbortSignal) => call<{ checklists: Checklist[] }>('/checklists', { signal }),
  checklist: (id: string, version?: number, signal?: AbortSignal) => call<Checklist>(`/checklists/${encodeURIComponent(id)}${version ? `?version=${version}` : ''}`, { signal }),
  completeChecklistStep: (id: string, version: number, stepId: string, completed: boolean, signal?: AbortSignal) => call<Checklist>(`/checklists/${encodeURIComponent(id)}/steps/${encodeURIComponent(stepId)}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ version, completed }), signal }),
  runFleetReport: (signal?: AbortSignal) => post<FleetReport>('/fleet/reports', {}, signal),
  fleetReports: (signal?: AbortSignal) => call<{ reports: FleetReportEntry[] }>('/fleet/reports', { signal }),
  fleetReport: (id: string, signal?: AbortSignal) => call<FleetReport>(`/fleet/reports/${encodeURIComponent(id)}`, { signal }),
  fleetDecision: (id: string, vehicleId: string, decision: FleetDecision, signal?: AbortSignal) => call<FleetReport>(`/fleet/reports/${encodeURIComponent(id)}/vehicles/${encodeURIComponent(vehicleId)}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ decision }), signal }),
  tickets: (vehicleId: string, signal?: AbortSignal) => call<{ tickets: Ticket[] }>(`/vehicles/${encodeURIComponent(vehicleId)}/tickets`, { signal }),
}
