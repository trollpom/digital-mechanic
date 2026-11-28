import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Activity, BookOpen, Check, ChevronDown, ClipboardCheck, Wrench, MessageCircle, RotateCw, Search, Send } from 'lucide-react'
import { api, type Context, type Draft, type InspectionAdditional, type InspectionExplanation, type Receipt, type RepairReport, type Reply, type Session, type Ticket, type Vehicle } from './api'
import { CauseChoices, ManualLinks } from './CauseChoices'
import { RepairPanel } from './RepairPanel'
import { errorMessage, recentSessions, resultKind, timeLabel, vehicleName, wasAborted } from './format'

interface WorkbenchProps {
  context: Context
  vehicle: Vehicle
  session: Session
  vehicles: Vehicle[]
  modelConfigured?: boolean
  onVehicle: (vehicle: Vehicle) => void
  onSession: (sessionId: string) => void
  onChecklist: (id: string, version: number) => void
}

type Action = 'explain' | 'web' | 'prepare' | 'confirm' | 'question' | 'repair'

function DraftReview({ draft, busy, onConfirm, onChecklist }: { draft: Draft; busy: boolean; onConfirm: () => void; onChecklist: (id: string, version: number) => void }) {
  return <section className="panel mechanic-review" aria-labelledby="draft-heading">
    <div className="mechanic-section-head"><span className="mechanic-step"><ClipboardCheck size={23} /></span><div><h2 id="draft-heading">Проверьте заявку</h2><p>Будет отправлена заявка на осмотр и проверку выбранных причин.</p></div></div>
    <div className="mechanic-section-body">
      <p>{draft.conclusion}</p>
      <p><strong>Приоритет: {{ low: 'низкий', medium: 'средний', high: 'высокий' }[draft.urgency]}.</strong> {draft.priority_reason}</p>
      <h3>Конкретные действия на автомобиле</h3>
      <ol className="mechanic-work-list">{draft.operations.map((text, index) => <li key={index}>{text}</li>)}</ol>
      <h3>Запчасти</h3>
      {draft.spare_parts.length ? <ul>{draft.spare_parts.map((part, index) => <li key={index}>{part}</li>)}</ul> : <p>Не назначены. Состав запчастей определяется после подтверждения дефекта.</p>}
      {!!draft.checklist?.length && <button type="button" className="button secondary mechanic-button" disabled={busy} onClick={() => onChecklist(draft.id, draft.version)}><ClipboardCheck size={22} />Открыть чек-лист с инструкциями</button>}
      <details className="mechanic-evidence"><summary>Руководства для проверки</summary><ManualLinks sources={draft.references} /></details>
      <button type="button" className="button primary mechanic-button" disabled={busy} onClick={onConfirm}><ClipboardCheck size={22} />{busy ? 'Отправляем заявку…' : 'Подтвердить и отправить заявку'}</button>
    </div>
  </section>
}

export function Workbench({ context, vehicle, session, vehicles, onVehicle, onSession, onChecklist }: WorkbenchProps) {
  const [connection, setConnection] = useState<'syncing' | 'ready' | 'failed'>('syncing')
  const [connectionAttempt, setConnectionAttempt] = useState(0)
  const [connectionError, setConnectionError] = useState('')
  const [activity, setActivity] = useState<Action | null>(null)
  const [error, setError] = useState('')
  const [explanation, setExplanation] = useState<InspectionExplanation | null>(null)
  const [additional, setAdditional] = useState<InspectionAdditional | null>(null)
  const [selected, setSelected] = useState<string[]>([])
  const [draft, setDraft] = useState<Draft | null>(null)
  const [repairReport, setRepairReport] = useState<RepairReport | null>(null)
  const [receipt, setReceipt] = useState<Receipt | null>(null)
  const [createdChecklist, setCreatedChecklist] = useState<{ id: string; version: number } | null>(null)
  const [tickets, setTickets] = useState<Ticket[]>([])
  const [question, setQuestion] = useState('')
  const [answer, setAnswer] = useState<Reply | null>(null)
  const controller = useRef<AbortController | null>(null)
  const review = useRef<HTMLDivElement>(null)
  const ready = connection === 'ready'
  const busy = activity !== null
  const diagnosis = explanation?.diagnosis
  const kind = diagnosis ? resultKind(diagnosis) : null
  const causes = [...(explanation?.causes ?? []), ...(additional?.causes ?? [])]
  const chosen = causes.filter((cause) => selected.includes(cause.id))
  const currentTicket = tickets.find((item) => item.session_id === context.session_id)

  useEffect(() => {
    const request = new AbortController()
    api.context(context, request.signal).then(() => { if (!request.signal.aborted) setConnection('ready') }).catch((cause) => {
      if (!wasAborted(cause)) { setConnectionError(errorMessage(cause)); setConnection('failed') }
    })
    return () => request.abort()
  }, [context.vehicle_id, context.session_id, connectionAttempt])

  useEffect(() => {
    const request = new AbortController()
    api.tickets(context.vehicle_id, request.signal).then((value) => { if (!request.signal.aborted) setTickets(value.tickets) }).catch(() => {})
    return () => request.abort()
  }, [context.vehicle_id, receipt])
  useEffect(() => () => controller.current?.abort(), [])
  useEffect(() => { if (draft) review.current?.scrollIntoView({ block: 'nearest' }) }, [draft])

  async function run(action: Action, task: (signal: AbortSignal) => Promise<void>) {
    if (!ready || controller.current) return
    const request = new AbortController()
    controller.current = request
    setActivity(action)
    setError('')
    try { await task(request.signal) } catch (cause) { if (!wasAborted(cause) && !request.signal.aborted) setError(errorMessage(cause)) } finally {
      if (controller.current === request) controller.current = null
      if (!request.signal.aborted) setActivity(null)
    }
  }

  function explain() {
    void run('explain', async (signal) => {
      setExplanation(null); setAdditional(null); setSelected([]); setDraft(null); setAnswer(null); setRepairReport(null)
      const result = await api.explainInspection(context, signal)
      if (!signal.aborted) setExplanation(result)
    })
  }

  function moreCauses() {
    void run('web', async (signal) => {
      setSelected((items) => items.filter((id) => explanation?.causes.some((cause) => cause.id === id)))
      setAdditional(null); setDraft(null); setRepairReport(null)
      const result = await api.additionalInspection(context, signal)
      if (!signal.aborted) setAdditional(result)
    })
  }

  function toggle(id: string) {
    if (busy) return
    setDraft(null)
    setError('')
    setRepairReport(null)
    setSelected((items) => items.includes(id) ? items.filter((value) => value !== id) : items.length < 8 ? [...items, id] : items)
  }

  function prepare() {
    void run('prepare', async (signal) => {
      const result = await api.prepare(context, signal)
      if (!signal.aborted) {
        setDraft(result.draft)
        if (!result.draft) setError(result.text)
      }
    })
  }

  function recommendRepair() {
    if (!selected.length) return
    void run('repair', async (signal) => {
      const result = await api.repairRecommendations(context, selected, signal)
      if (!signal.aborted) setRepairReport(result)
    })
  }

  function confirm() {
    if (!draft) return
    void run('confirm', async (signal) => {
      const result = await api.confirm(draft, signal)
      if (!signal.aborted) { setReceipt(result); setCreatedChecklist(draft.checklist?.length ? { id: draft.id, version: draft.version } : null); setDraft(null) }
    })
  }

  function ask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!question.trim()) return
    void run('question', async (signal) => {
      setDraft(null)
      const result = await api.chat(context, question.trim(), signal)
      if (!signal.aborted) { setAnswer(result); setDraft(result.draft); setQuestion('') }
    })
  }

  return <div className="mechanic-workbench">
    <div className="section-heading"><h1>Проверка автомобиля</h1><p>Расшифруйте запись и отметьте, что нужно проверить на машине.</p></div>
    <section className="panel mechanic-selection" aria-labelledby="selection-heading">
      <div className="mechanic-section-body">
        <h2 id="selection-heading">Выберите машину и запись</h2>
        <div className="mechanic-selection-fields">
          <label className="field"><span>Машина</span><span className="select-wrap"><select aria-label="Машина" value={vehicle.vehicle_id} disabled={connection === 'syncing' || busy} onChange={(event) => { const next = vehicles.find((item) => item.vehicle_id === event.target.value); if (next) onVehicle(next) }}>{vehicles.map((item) => <option key={item.vehicle_id} value={item.vehicle_id}>{item.vehicle_id} — {vehicleName(item)}</option>)}</select><ChevronDown size={20} /></span></label>
          <label className="field"><span>Запись проверки</span><span className="select-wrap"><select aria-label="Запись проверки" value={session.session_id} disabled={connection === 'syncing' || busy} onChange={(event) => onSession(event.target.value)}>{recentSessions(vehicle).map((item) => <option key={item.session_id} value={item.session_id}>{timeLabel(item.checked_at)}</option>)}</select><ChevronDown size={20} /></span></label>
        </div>
        <p className="mechanic-muted">Двигатель: {vehicle.engine_model} · Гаражный номер: {vehicle.garage_no}</p>
        {connection === 'failed' && <div role="alert"><p>{connectionError}</p><button className="button secondary mechanic-button" onClick={() => { setConnection('syncing'); setConnectionAttempt((value) => value + 1) }}>Попробовать ещё раз</button></div>}
        <button type="button" className="button primary mechanic-button" onClick={explain} disabled={!ready || busy}>{activity === 'explain' ? <span className="loader" /> : <Activity size={23} />}{activity === 'explain' ? 'Ищем пояснение в руководствах…' : 'Расшифровать результат'}</button>
      </div>
    </section>

    {explanation && <>
      <section className={'panel mechanic-result ' + kind} aria-live="polite">
        <h2>{kind === 'normal' ? 'Отклонений не обнаружено' : kind === 'failed' ? 'Нужна новая запись' : 'Нужна очная проверка'}</h2>
        {kind === 'anomaly' && <p className="mechanic-result-title">{diagnosis?.anomaly_title}</p>}
        <p>{kind === 'failed' ? 'По этой записи нельзя определить причину. Повторите запись и расшифруйте результат ещё раз.' : diagnosis?.description}</p>
        {kind === 'anomaly' && diagnosis?.signal_quality === 'warning' && <p className="mechanic-notice">В записи есть помехи. Перед выводом о поломке повторите проверку.</p>}
      </section>
      {kind === 'anomaly' && <>
        <section className="panel" aria-labelledby="manual-causes-heading">
          <div className="mechanic-section-head"><span className="mechanic-step">1</span><div><h2 id="manual-causes-heading">Возможные причины по руководству</h2><p>Отметьте версии, для которых нужен подробный план ремонта после подтверждения дефекта.</p></div></div>
          <div className="mechanic-section-body">
            {explanation.causes.length ? <CauseChoices causes={explanation.causes} selected={selected} disabled={busy} onToggle={toggle} /> : <p>{explanation.cause_reason || 'Подтверждённых вариантов в руководстве не найдено. Нужен осмотр специалиста.'}</p>}
            <details className="mechanic-evidence"><summary><BookOpen size={18} />Пояснение и страницы руководства</summary><p className="mechanic-answer">{explanation.text}</p>{diagnosis?.confidence != null && <p>Уверенность модели: {Math.round(diagnosis.confidence * 100)}%. Это показатель модели, а не вероятность поломки.</p>}{explanation.sources.map((source) => source.excerpt ? <blockquote className="mechanic-answer" key={source.manual + ':' + source.pdf_page}>{source.excerpt}</blockquote> : null)}<ManualLinks sources={explanation.sources} /></details>
          </div>
        </section>
        <section className="panel" aria-labelledby="additional-causes-heading">
          <div className="mechanic-section-head"><span className="mechanic-step">2</span><div><h2 id="additional-causes-heading">Другие возможные причины</h2><p>Дополнительные версии из публикаций и опыта ремонта.</p></div></div>
          <div className="mechanic-section-body">
            {!additional && <button type="button" className="button secondary mechanic-button" disabled={!ready || busy} onClick={moreCauses}>{activity === 'web' ? <span className="loader" /> : <Search size={23} />}{activity === 'web' ? 'Ищем другие возможные причины…' : 'Получить ещё варианты неисправностей'}</button>}
            {additional && <>
              <p className="mechanic-note">Эти версии нужно проверить на вашем двигателе. Они могут не подходить к его исполнению.</p>
              {additional.causes.length ? <CauseChoices causes={additional.causes} selected={selected} disabled={busy} onToggle={toggle} /> : <p>{additional.reason || 'Дополнительных версий с проверяемыми источниками не найдено.'}</p>}
              <button type="button" className="button secondary mechanic-button" disabled={!ready || busy} onClick={moreCauses}><RotateCw size={21} />{activity === 'web' ? 'Ищем…' : 'Повторить поиск других причин'}</button>
            </>}
          </div>
        </section>
        <section className="panel mechanic-section-body" aria-labelledby="repair-heading">
          <h2 id="repair-heading">План ремонта</h2>
          <p>Отметьте возможные причины выше. План покажет типовой ход ремонта и конкретные процедуры из руководства вашего двигателя.</p>
          {chosen.length > 0 && <ul>{chosen.map((cause) => <li key={cause.id}>{cause.label}</li>)}</ul>}
          <button type="button" className="button secondary mechanic-button" disabled={!ready || busy || !chosen.length} onClick={recommendRepair}>{activity === 'repair' ? <span className="loader" /> : <Wrench size={23} />}{activity === 'repair' ? 'Готовим рекомендации…' : 'Рекомендации по ремонту'}</button>
        </section>
        {repairReport && <RepairPanel report={repairReport} />}
        <section className="panel mechanic-ticket-selection" aria-labelledby="selected-heading">
          <div className="mechanic-section-body">
            <h2 id="selected-heading">Заявка на дефектовку</h2>
            {currentTicket || receipt ? <p className="mechanic-success"><Check size={23} />Заявка № {receipt?.ticket_id ?? currentTicket?.ticket_id} уже создана для этой записи.</p> : <>
              <p>Агент подготовит заявку на дефектовку по результату проверки и руководству двигателя. Состав работ можно проверить перед отправкой.</p>
              <button type="button" className="button primary mechanic-button" disabled={!ready || busy} onClick={prepare}>{activity === 'prepare' ? <span className="loader" /> : <ClipboardCheck size={23} />}{activity === 'prepare' ? 'Готовим заявку…' : 'Подготовить заявку на дефектовку'}</button>
              <p className="mechanic-muted">Перед отправкой вы сможете проверить заявку.</p>
            </>}
          </div>
        </section>
      </>}
    </>}
    {error && <p className="mechanic-error" role="alert">{error}</p>}
    <div ref={review}>{draft && <DraftReview draft={draft} busy={busy} onConfirm={confirm} onChecklist={onChecklist} />}</div>
    {receipt && <section className="panel mechanic-result normal" aria-live="polite"><h2>Заявка создана</h2><p>Номер заявки: <strong>{receipt.ticket_id}</strong></p>{createdChecklist && <button className="button primary mechanic-button" type="button" onClick={() => onChecklist(createdChecklist.id, createdChecklist.version)}><ClipboardCheck size={22} />Открыть чек-лист работ</button>}</section>}
    <details className="panel mechanic-question"><summary><MessageCircle size={23} />Задать вопрос по руководству</summary><div className="mechanic-section-body">
      <form onSubmit={ask}><label className="field"><span>Ваш вопрос</span><input type="text" maxLength={2000} value={question} onChange={(event) => setQuestion(event.target.value)} placeholder="Например: при каких условиях проверить зазор?" /></label><button className="button secondary mechanic-button" disabled={!ready || busy || !question.trim()}><Send size={21} />{activity === 'question' ? 'Ищем ответ…' : 'Получить ответ'}</button></form>
      {answer && <div className="mechanic-question-answer" aria-live="polite"><p className="mechanic-answer">{answer.text}</p><ManualLinks sources={answer.sources} /></div>}
    </div></details>
  </div>
}
