import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, ArrowRight, Check, ClipboardCheck, RotateCw } from 'lucide-react'
import { api, type Checklist } from './api'
import { ManualLinks } from './CauseChoices'
import { errorMessage, wasAborted } from './format'

interface Props { id?: string; version?: number; onOpen: (id: string, version: number) => void; onList: () => void; onWorkbench: () => void }
function title(item: Checklist) { return item.ticket_id ? `Заявка № ${item.ticket_id}` : 'Черновик заявки' }
function completed(item: Checklist) { return item.steps.filter((step) => step.completed).length }
export function ChecklistPage({ id, version, onOpen, onList, onWorkbench }: Props) {
  const [detail, setDetail] = useState<Checklist | null>(null)
  const [items, setItems] = useState<Checklist[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [saving, setSaving] = useState<string | null>(null)
  const [saved, setSaved] = useState('')
  const saveRequest = useRef<AbortController | null>(null)
  useEffect(() => {
    const request = new AbortController()
    setLoading(true); setError(''); setDetail(null); setSaving(null); setSaved('')
    async function load() {
      try {
        if (id) { const result = await api.checklist(id, version, request.signal); if (!request.signal.aborted) setDetail(result) }
        else { const result = await api.checklists(request.signal); if (!request.signal.aborted) setItems(result.checklists) }
      } catch (cause) { if (!wasAborted(cause) && !request.signal.aborted) setError(errorMessage(cause)) }
      finally { if (!request.signal.aborted) setLoading(false) }
    }
    void load()
    return () => { request.abort(); saveRequest.current?.abort(); saveRequest.current = null }
  }, [id, version, attempt])
  async function toggle(stepId: string, value: boolean) {
    if (!detail || detail.state !== 'created' || saveRequest.current) return
    const request = new AbortController(); saveRequest.current = request
    setSaving(stepId); setError(''); setSaved('')
    try { const result = await api.completeChecklistStep(detail.id, detail.version, stepId, value, request.signal); if (!request.signal.aborted) { setDetail(result); setSaved('Отметка сохранена') } }
    catch (cause) { if (!wasAborted(cause) && !request.signal.aborted) setError(errorMessage(cause)) }
    finally { if (saveRequest.current === request) saveRequest.current = null; if (!request.signal.aborted) setSaving(null) }
  }
  return <div className="mechanic-workbench checklist-page">
    <div className="section-heading"><h1>{id ? 'Чек-лист дефектовки' : 'Чек-листы'}</h1><p>{id ? 'Выполняйте действия по порядку и отмечайте сделанное.' : 'Заявки и действия для проверки автомобиля.'}</p></div>
    <button className="button secondary mechanic-button" type="button" onClick={id ? onList : onWorkbench}><ArrowLeft size={22} />{id ? 'Все чек-листы' : 'К проверке автомобиля'}</button>
    {loading ? <section className="panel mechanic-section-body" role="status"><span className="loader" />Загружаем чек-листы…</section> : <>
      {detail && <>
        <section className="panel mechanic-section-body"><h2>{title(detail)}</h2><p>Автомобиль: <strong>{detail.vehicle_id}</strong></p><p className="checklist-progress" role="status"><ClipboardCheck size={24} />Выполнено: {completed(detail)} из {detail.steps.length}</p>{detail.state !== 'created' && <p className="mechanic-note">Это план работ к черновику. Галочки можно ставить после создания заявки.</p>}<p className="mechanic-muted">Галочка означает, что действие выполнено. Результат проверки каждой причины оценивает механик.</p></section>
        <ol className="checklist-steps" aria-label="Действия по дефектовке">{detail.steps.map((step, index) => <li className={'panel checklist-step' + (step.completed ? ' is-completed' : '')} key={step.id}>
          <div className="checklist-step-heading"><span className="checklist-number" aria-hidden="true">{step.completed ? <Check size={23} /> : index + 1}</span><h2>{step.action}</h2></div>
          <div className="checklist-step-body"><p className="checklist-cause"><strong>Проверяем причину:</strong> {step.cause}</p><div className="checklist-instruction"><h3>Как выполнить и что проверить</h3><p>{step.instruction}</p></div>{step.note && <p className="mechanic-note">{step.note}</p>}<ManualLinks sources={step.references} /><label className={'checklist-complete' + (step.completed ? ' is-completed' : '')}><input type="checkbox" checked={Boolean(step.completed)} disabled={detail.state !== 'created' || saving !== null} onChange={(event) => void toggle(step.id, event.target.checked)} aria-label={'Выполнено: ' + step.action} /><span>{saving === step.id ? 'Сохраняем отметку…' : step.completed ? 'Выполнено' : 'Отметить как выполненное'}</span></label></div>
        </li>)}</ol><p className="checklist-save-status" role="status">{saved}</p>
      </>}
      {!id && (items.length ? <ul className="checklist-list">{items.map((item) => <li key={item.id + ':' + item.version} className="panel"><button className="checklist-list-link" type="button" onClick={() => onOpen(item.id, item.version)}><ClipboardCheck size={28} className="checklist-list-icon" /><span><strong>{title(item)}</strong><span>Автомобиль: {item.vehicle_id}</span><small>{item.state === 'created' ? `Выполнено: ${completed(item)} из ${item.steps.length}` : `План работ: ${item.steps.length} действий`}</small></span><ArrowRight size={23} /></button></li>)}</ul> : !error && <section className="panel mechanic-section-body"><h2>Чек-листов пока нет</h2><p>На странице проверки автомобиля выберите возможные причины и подготовьте заявку. Вместе с ней появится чек-лист действий по руководству.</p><button className="button primary mechanic-button" type="button" onClick={onWorkbench}>Проверка автомобиля<ArrowRight size={22} /></button></section>)}
    </>}
    {error && <div className="mechanic-error" role="alert"><p>{error}</p><button className="button secondary mechanic-button" type="button" disabled={saving !== null} onClick={() => setAttempt((value) => value + 1)}><RotateCw size={21} />Обновить чек-лист</button></div>}
  </div>
}
