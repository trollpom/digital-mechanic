import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, ArrowRight, Download, Printer, Save, Truck } from 'lucide-react'
import { api, type FleetDecision, type FleetReport, type FleetReportEntry, type FleetReportVehicle } from './api'
import { ManualLinks } from './CauseChoices'
import { errorMessage, timeLabel, wasAborted } from './format'

const decisions: { value: FleetDecision; label: string }[] = [
  { value: 'pending', label: 'Решение ещё не принято' },
  { value: 'ready', label: 'Готов к эксплуатации' },
  { value: 'next_service', label: 'Перепроверить на следующем ТО' },
  { value: 'prohibited', label: 'Эксплуатация запрещена' },
]
const statuses = { normal: 'Отклонений в записи нет', attention: 'Нужна дефектовка', urgent: 'Срочная дефектовка', repeat: 'Повторить запись', unavailable: 'Нет данных' }
function ReportRow({ row, busy, onSave }: { row: FleetReportVehicle; busy: boolean; onSave: (id: string, decision: FleetDecision) => void }) {
  const [choice, setChoice] = useState<FleetDecision>(row.decision)
  useEffect(() => setChoice(row.decision), [row.decision])
  return <tr>
    <th scope="row"><strong>{row.vehicle_id}</strong><span>{row.make} {row.model}</span><small>Гаражный № {row.garage_no}</small><small>{row.engine_model}</small></th>
    <td><span className={'fleet-result-status ' + row.status}>{statuses[row.status]}</span>{row.checked_at && <small>{timeLabel(row.checked_at)}</small>}{row.diagnosis?.anomaly_title && <strong>{row.diagnosis.anomaly_title}</strong>}<p>{row.reason}</p></td>
    <td><p>{row.recommendation}</p>{row.references.length > 0 && <details className="mechanic-evidence"><summary>Основание в руководстве</summary><ManualLinks sources={row.references} /></details>}</td>
    <td><label className="field"><span>Решение механика для {row.vehicle_id}</span><select value={choice} disabled={busy} onChange={(event) => setChoice(event.target.value as FleetDecision)}>{decisions.map((item) => <option value={item.value} key={item.value}>{item.label}</option>)}</select></label><button className="button secondary mechanic-button" type="button" disabled={busy || choice === row.decision} onClick={() => onSave(row.vehicle_id, choice)}><Save size={20} />Сохранить решение</button><small className={'fleet-saved-decision ' + row.decision}>Сохранено: {row.decision_text}{row.decision_at ? ` · ${timeLabel(row.decision_at)}` : ''}</small></td>
  </tr>
}
function downloadCsv(report: FleetReport) {
  function cell(value: unknown) { let text = String(value ?? ''); if (/^[=+\-@\t\r]/.test(text)) text = "'" + text; return '"' + text.replace(/"/g, '""') + '"' }
  const data = [['Автомобиль', 'Гаражный номер', 'Модель', 'Двигатель', 'Дата записи', 'Результат записи', 'Признаки', 'Рекомендация', 'Решение механика', 'Дата решения'], ...report.vehicles.map((row) => [row.vehicle_id, row.garage_no, `${row.make} ${row.model ?? ''}`, row.engine_model, row.checked_at, statuses[row.status], row.reason, row.recommendation, row.decision_text, row.decision_at])]
  const url = URL.createObjectURL(new Blob(['\ufeff' + data.map((row) => row.map(cell).join(';')).join('\r\n')], { type: 'text/csv;charset=utf-8' }))
  const link = document.createElement('a'); link.href = url; link.download = `Автопарк-${report.id}.csv`; link.click(); URL.revokeObjectURL(url)
}
interface Props { id?: string; onOpen: (id: string) => void; onFleet: () => void; onList: () => void }
export function FleetReportPage({ id, onOpen, onFleet, onList }: Props) {
  const [report, setReport] = useState<FleetReport | null>(null)
  const [items, setItems] = useState<FleetReportEntry[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [saving, setSaving] = useState<string | null>(null)
  const [saved, setSaved] = useState('')
  const [filter, setFilter] = useState<'all' | FleetDecision>('all')
  const saveRequest = useRef<AbortController | null>(null)
  useEffect(() => {
    const request = new AbortController()
    setLoading(true); setReport(null); setError(''); setSaving(null); setSaved('')
    async function load() {
      try {
        if (id) { const data = await api.fleetReport(id, request.signal); if (!request.signal.aborted) setReport(data) }
        else { const data = await api.fleetReports(request.signal); if (!request.signal.aborted) setItems(data.reports) }
      } catch (cause) { if (!wasAborted(cause) && !request.signal.aborted) setError(errorMessage(cause)) }
      finally { if (!request.signal.aborted) setLoading(false) }
    }
    void load()
    return () => { request.abort(); saveRequest.current?.abort(); saveRequest.current = null }
  }, [id, attempt])
  async function save(vehicleId: string, decision: FleetDecision) {
    if (!report || saveRequest.current) return
    const request = new AbortController(); saveRequest.current = request; setSaving(vehicleId); setError(''); setSaved('')
    try { const data = await api.fleetDecision(report.id, vehicleId, decision, request.signal); if (!request.signal.aborted) { setReport(data); setSaved(`Решение для ${vehicleId} сохранено`) } }
    catch (cause) { if (!wasAborted(cause) && !request.signal.aborted) setError(errorMessage(cause)) }
    finally { if (saveRequest.current === request) saveRequest.current = null; if (!request.signal.aborted) setSaving(null) }
  }
  const visible = report?.vehicles.filter((row) => filter === 'all' || row.decision === filter) ?? []
  return <div className="mechanic-workbench fleet-report-page">
    <div className="section-heading"><h1>{id ? 'Отчёт по автопарку' : 'Отчёты автопарка'}</h1><p>{id ? 'Результаты записей, рекомендации и решения механика.' : 'Сохранённые проверки всего транспорта.'}</p></div>
    <button className="button secondary mechanic-button no-print" type="button" onClick={id ? onList : onFleet}><ArrowLeft size={22} />{id ? 'Все отчёты' : 'К автопарку'}</button>
    {loading ? <section className="panel mechanic-section-body" role="status"><span className="loader" />Загружаем отчёт…</section> : <>
      {report && <>
        <section className="panel mechanic-section-body"><h2>Проверено автомобилей: {report.summary.total}</h2><p>Отчёт создан: {timeLabel(report.created_at)}</p><p className="mechanic-note">Проверена последняя запись каждой машины. Решение о допуске автомобиля к работе принимает механик после необходимых осмотров.</p><div className="fleet-decision-summary"><span><strong>{report.summary.ready}</strong>Готовы к эксплуатации</span><span><strong>{report.summary.next_service}</strong>Перепроверить на ТО</span><span><strong>{report.summary.prohibited}</strong>Эксплуатация запрещена</span><span><strong>{report.summary.pending}</strong>Ожидают решения</span></div><div className="fleet-report-actions no-print"><a className="button primary mechanic-button" href={`/api/fleet/reports/${encodeURIComponent(report.id)}/download`} download><Download size={22} />Скачать отчёт</a><button type="button" className="button secondary mechanic-button" onClick={() => downloadCsv(report)}><Download size={22} />Таблица для Excel</button><button type="button" className="button secondary mechanic-button" onClick={() => window.print()}><Printer size={22} />Распечатать</button></div></section>
        <label className="field fleet-report-filter no-print"><span>Показать автомобили</span><select value={filter} onChange={(event) => setFilter(event.target.value as typeof filter)}><option value="all">Все автомобили</option>{decisions.map((item) => <option value={item.value} key={item.value}>{item.label}</option>)}</select></label>
        <p role="status" className="mechanic-success">{saving ? `Сохраняем решение для ${saving}…` : saved}</p>
        {visible.length ? <div className="panel fleet-report-table-wrap"><table className="fleet-report-table"><caption className="sr-only">Результаты проверки автомобилей и решения механика</caption><thead><tr><th scope="col">Автомобиль</th><th scope="col">Результат записи</th><th scope="col">Что сделать</th><th scope="col">Решение механика</th></tr></thead><tbody>{visible.map((row) => <ReportRow row={row} busy={saving !== null} onSave={(vehicleId, decision) => void save(vehicleId, decision)} key={row.vehicle_id} />)}</tbody></table></div> : <section className="panel mechanic-section-body">Автомобилей с выбранным решением пока нет.</section>}
      </>}
      {!id && (items.length ? <ul className="checklist-list">{items.map((item) => <li className="panel" key={item.id}><button className="checklist-list-link" type="button" onClick={() => onOpen(item.id)}><Truck size={28} className="checklist-list-icon" /><span><strong>Проверка {timeLabel(item.created_at)}</strong><span>Автомобилей: {item.summary.total}</span><small>Ожидают решения: {item.summary.pending}</small></span><ArrowRight size={23} /></button></li>)}</ul> : !error && <section className="panel mechanic-section-body"><h2>Отчётов пока нет</h2><p>В автопарке нажмите «Проверить весь транспорт».</p><button className="button primary mechanic-button" type="button" onClick={onFleet}>Открыть автопарк</button></section>)}
    </>}
    {error && <div className="mechanic-error" role="alert"><p>{error}</p><button className="button secondary mechanic-button" type="button" disabled={saving !== null} onClick={() => setAttempt((value) => value + 1)}>Обновить отчёт</button></div>}
  </div>
}
