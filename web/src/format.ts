import type { Diagnostic, Urgency, Vehicle } from './api'

const moscowTime = { timeZone: 'Europe/Moscow' }
export const fullDate = new Intl.DateTimeFormat('ru-RU', { ...moscowTime, dateStyle: 'short', timeStyle: 'short' })
export const dayMonth = new Intl.DateTimeFormat('ru-RU', { ...moscowTime, day: '2-digit', month: '2-digit' })
const decimal = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 })

export const qualityText = { good: 'Хорошее', warning: 'С помехами', bad: 'Непригодна' }
export const urgencyText: Record<Urgency, string> = { low: 'Низкий', medium: 'Средний', high: 'Высокий' }

export function resultKind(item: Diagnostic): 'normal' | 'anomaly' | 'failed' {
  if (item.status === 'check_failed' || item.signal_quality === 'bad') return 'failed'
  return item.status
}

export const resultTitle = { normal: 'Норма', anomaly: 'Отклонение', failed: 'Повторить запись' }

export function vehicleName(vehicle: Vehicle) {
  return vehicle.model || vehicle.make
}

export function score(value: number | null) {
  return value === null ? '—' : decimal.format(value)
}

export function timeLabel(value: string, format = fullDate) {
  const date = new Date(value)
  return Number.isNaN(date.valueOf()) ? '—' : format.format(date)
}

export function recentSessions(vehicle: Vehicle) {
  return [...vehicle.sessions].sort((left, right) => Date.parse(right.checked_at) - Date.parse(left.checked_at))
}

export function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : 'Произошла ошибка. Повторите попытку.'
}

export function wasAborted(error: unknown) {
  return error instanceof DOMException && error.name === 'AbortError'
}
