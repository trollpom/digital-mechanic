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
}

export interface Reply {
  diagnosis: Diagnostic | null
  text: string
  sources: Source[]
  draft: Draft | null
  mode?: string
  risk?: Urgency | null
  risk_reason?: string | null
}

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
  prepare: (context: Context, signal?: AbortSignal) => post<Reply>('/tickets/draft', context, signal),
  confirm: (draft: Draft, signal?: AbortSignal) => post<Receipt>('/tickets/confirm', {
    draft_id: draft.id,
    version: draft.version,
    vehicle_id: draft.vehicle_id,
    session_id: draft.session_id,
  }, signal),
  tickets: (vehicleId: string, signal?: AbortSignal) => call<{ tickets: Ticket[] }>(`/vehicles/${encodeURIComponent(vehicleId)}/tickets`, { signal }),
}
