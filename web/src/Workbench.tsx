import { useEffect, useRef, useState, type FormEvent } from 'react'
import {
  Activity, ArrowUpRight, BookOpen, CalendarDays, ChartNoAxesColumn, Check, ChevronDown,
  CircleAlert, ClipboardCheck, ClipboardList, CornerDownLeft, FileText, Gauge, MoveUpRight, Radio,
  RotateCw, Send, Sparkles, Truck, Wrench,
} from 'lucide-react'
import { api, type Context, type Draft, type Receipt, type Reply, type Session, type Source, type Ticket, type Vehicle } from './api'
import { dayMonth, errorMessage, qualityText, recentSessions, resultKind, resultTitle, score, timeLabel, urgencyText, vehicleName, wasAborted } from './format'

interface WorkbenchProps {
  context: Context
  vehicle: Vehicle
  session: Session
  vehicles: Vehicle[]
  modelConfigured?: boolean
  onVehicle: (vehicle: Vehicle) => void
  onSession: (sessionId: string) => void
}

interface ChatEntry {
  role: 'user' | 'assistant'
  text: string
  sources: Source[]
  showExcerpts?: boolean
}

type Action = 'diagnose' | 'chat' | 'confirm'

const questionSuggestions = [
  'Что проверить в первую очередь?',
  'Какой момент затяжки крышек коренных подшипников?',
  'Можно ли перегнать машину на базу своим ходом?',
]

function safeLink(value: string) {
  if (typeof value !== 'string') return undefined
  try {
    const url = new URL(value, window.location.origin)
    return url.protocol === 'https:' || url.protocol === 'http:' ? url.href : undefined
  } catch {
    return undefined
  }
}

function Sources({ sources, showExcerpts = false }: { sources: Source[]; showExcerpts?: boolean }) {
  const unique = new Map(sources.map((source) => [`${source.manual}:${source.pdf_page}`, source]))
  if (!unique.size) return null
  return (
    <ul className="source-list" aria-label="Источники в руководствах">
      {[...unique].map(([key, source]) => {
        const url = safeLink(source.url)
        const content = <><BookOpen size={15} /><span>{source.manual} <span className="source-page">· PDF, стр. {source.pdf_page}</span></span>{url && <ArrowUpRight size={14} />}</>
        return (
          <li key={key}>
            {url ? <a href={url} target="_blank" rel="noopener noreferrer" className="source" aria-label={`${source.manual}, страница PDF ${source.pdf_page} (открыть в новой вкладке)`}>{content}</a> : <span className="source">{content}</span>}
            {showExcerpts && source.excerpt && <blockquote className="source-excerpt">{source.excerpt}</blockquote>}
          </li>
        )
      })}
    </ul>
  )
}

function formatInline(text: string) {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((part, index) => {
    if (part.startsWith('**') && part.endsWith('**')) return <strong key={index}>{part.slice(2, -2)}</strong>
    if (part.startsWith('`') && part.endsWith('`')) return <code key={index}>{part.slice(1, -1)}</code>
    return part
  })
}

function Answer({ text }: { text: string }) {
  return <div className="answer-text">{text.trim().split(/\n\s*\n/).map((paragraph, index) => (
    <p key={index}>{formatInline(paragraph.replace(/^#{1,5}\s+/gm, '').replace(/^[*-]\s+/gm, '• '))}</p>
  ))}</div>
}

function DiagnosticCard({ result }: { result: Reply }) {
  const diagnosis = result.diagnosis
  if (!diagnosis) return null
  const kind = resultKind(diagnosis)
  const Icon = kind === 'normal' ? Check : kind === 'anomaly' ? Activity : RotateCw
  return (
    <section className={`panel diagnosis-result ${kind}`} aria-labelledby="diagnosis-heading">
      <div className="diagnosis-top">
        <span className="diagnosis-icon"><Icon size={22} /></span>
        <div><p>Результат акустической проверки</p><h2 id="diagnosis-heading">{resultTitle[kind]}</h2></div>
        {kind === 'anomaly' && diagnosis.anomaly_type && <span className="badge anomaly">{diagnosis.anomaly_type}</span>}
      </div>
      {kind === 'anomaly' && diagnosis.anomaly_title && <p className="anomaly-title">{diagnosis.anomaly_title}</p>}
      <dl className="diagnosis-metrics">
        <div><dt>Качество записи</dt><dd className={diagnosis.signal_quality === 'good' ? '' : 'attention-text'}>{qualityText[diagnosis.signal_quality]}</dd></div>
        <div><dt>Оценка аномалии</dt><dd>{kind === 'failed' ? '—' : score(diagnosis.anomaly_score)}</dd></div>
        <div><dt>Уверенность ML</dt><dd>{kind === 'failed' ? '—' : score(diagnosis.confidence)}</dd></div>
        {kind === 'anomaly' && result.risk && <div><dt>Риск по проверке</dt><dd title={result.risk_reason ?? undefined}>{urgencyText[result.risk]}</dd></div>}
      </dl>
      {diagnosis.signal_quality === 'warning' && kind !== 'failed' && <p className="record-warning"><CircleAlert size={16} /> В записи есть помехи. Учитывайте это при оценке результата.</p>}
      {kind === 'anomaly' && result.risk_reason && <p className="risk-reason">{result.risk_reason}</p>}
    </section>
  )
}

function ScoreHistory({ sessions, selected }: { sessions: Session[]; selected: string }) {
  if (!sessions.some(({ anomaly_score, status, signal_quality }) => anomaly_score !== null && status !== 'check_failed' && signal_quality !== 'bad')) return null
  const chronological = [...sessions].reverse()
  const valid = chronological.filter((session) => session.anomaly_score !== null && resultKind(session) !== 'failed')
  const firstScore = valid[0]?.anomaly_score
  const lastScore = valid.at(-1)?.anomaly_score
  const trend = valid.length < 2 || firstScore === null || lastScore === null || firstScore === undefined || lastScore === undefined
    ? 'Для сравнения нужны две пригодные записи.'
    : firstScore === lastScore ? 'Первая и последняя пригодные записи имеют одинаковую оценку.'
      : `Оценка ${firstScore < lastScore ? 'выросла' : 'снизилась'} с ${score(firstScore)} до ${score(lastScore)} на пригодных записях.`
  return (
    <section className="panel side-card chart-card" aria-labelledby="chart-heading">
      <h2 id="chart-heading"><ChartNoAxesColumn size={17} /> Динамика оценки ML</h2>
      <div className="chart">
        <div className="chart-scale" aria-hidden="true"><span>1,0</span><span>0,5</span><span>0</span></div>
        <div className="chart-columns">
          {chronological.map((session) => {
            const value = resultKind(session) === 'failed' ? null : session.anomaly_score
            return (
              <div key={session.session_id} className={`chart-column ${session.session_id === selected ? 'selected' : ''}`}>
                <div className="chart-bar-track">
                  {value === null ? <span className="chart-no-score" title="Нет оценки">—</span> : <span className="chart-bar" style={{ height: `${value * 100}%` }} title={score(value)} />}
                  <span className="sr-only">{value === null ? 'Нет оценки' : score(value)}, </span>
                </div>
                <span className="chart-date">{timeLabel(session.checked_at, dayMonth)}</span>
              </div>
            )
          })}
        </div>
      </div>
      <p className="chart-trend">{trend}</p>
    </section>
  )
}

function VehicleDetails({ vehicle, session, tickets, ticketLoadFailed, selectionLocked, onSession }: {
  vehicle: Vehicle
  session: Session
  tickets: Ticket[]
  ticketLoadFailed: boolean
  selectionLocked: boolean
  onSession: (sessionId: string) => void
}) {
  const sessions = recentSessions(vehicle)
  return (
    <aside className="right-rail" aria-label="Сведения о выбранной машине">
      <section className="panel side-card vehicle-card" aria-labelledby="vehicle-heading">
        <h2 id="vehicle-heading"><Truck size={17} /> Карточка автомобиля</h2>
        <div className="vehicle-identity">
          <span className="vehicle-identity-icon"><Truck size={26} strokeWidth={1.8} /></span>
          <div><span className="vehicle-model">{vehicleName(vehicle)}</span><span className="vehicle-id">{vehicle.vehicle_id}</span></div>
        </div>
        <dl className="vehicle-meta">
          <div><dt>Двигатель</dt><dd>{vehicle.engine_model}</dd></div>
          <div><dt>Гаражный номер</dt><dd>{vehicle.garage_no}</dd></div>
          <div><dt>Топливо</dt><dd>{vehicle.fuel}</dd></div>
        </dl>
      </section>
      <section className="panel side-card history-card" aria-labelledby="history-heading">
        <h2 id="history-heading"><CalendarDays size={17} /> История проверок <span className="count">{sessions.length}</span></h2>
        <ul className="history-list">
          {sessions.map((item) => {
            const kind = resultKind(item)
            return <li key={item.session_id}>
              <button type="button" aria-pressed={item.session_id === session.session_id} className="history-row" disabled={selectionLocked} onClick={() => onSession(item.session_id)}>
                <span className={`history-dot ${kind}`} aria-hidden="true" />
                <span><strong>{timeLabel(item.checked_at)}</strong><small>{item.session_id}</small></span>
                <span className={`badge ${kind}`}>{resultTitle[kind]}</span>
              </button>
            </li>
          })}
        </ul>
      </section>
      <ScoreHistory sessions={sessions} selected={session.session_id} />
      <section className="panel side-card ticket-history" aria-labelledby="ticket-history-heading">
        <h2 id="ticket-history-heading"><ClipboardList size={17} /> Заявки на дефектовку</h2>
        {ticketLoadFailed ? <p>История заявок временно недоступна.</p> : tickets.length ? <ul>{tickets.map((ticket) => (
          <li key={`${ticket.ticket_id}:${ticket.session_id}:${ticket.created_at}`}><strong>{ticket.ticket_id}</strong><span>{ticket.session_id} · {timeLabel(ticket.created_at)}</span></li>
        ))}</ul> : <p>Заявок по этой машине пока нет.</p>}
      </section>
    </aside>
  )
}

function DraftPanel({ draft, onConfirm, busy, error }: { draft: Draft; onConfirm: () => void; busy: boolean; error: string }) {
  return (
    <section className="panel draft-panel" aria-labelledby="draft-heading">
      <div className="panel-title">
        <span className="panel-icon"><FileText size={20} /></span>
        <div><h2 id="draft-heading">Черновик заявки на дефектовку</h2><p>{draft.vehicle_id} · {draft.session_id} · {draft.anomaly_type}</p></div>
      </div>
      <div className="draft-body">
        <div className="draft-priority"><span>Приоритет</span><span className={`badge priority-${draft.urgency}`}>{urgencyText[draft.urgency]}</span></div>
        {draft.priority_reason && <p className="draft-note">{draft.priority_reason}</p>}
        <h3>Заключение</h3><p>{draft.conclusion}</p>
        <h3>Работы</h3><ol>{draft.operations.map((operation, index) => <li key={index}>{operation}</li>)}</ol>
        <h3>Запчасти</h3>
        {draft.spare_parts.length > 0 ? <ul>{draft.spare_parts.map((part, index) => <li key={index}>{part}</li>)}</ul> : <p>Не указаны.</p>}
        <h3>Основания в руководствах</h3><Sources sources={draft.references} />
        {error && <p className="error" role="alert"><CircleAlert size={16} />{error}</p>}
      </div>
      <div className="draft-footer">
        <p>Проверьте состав заявки перед отправкой.</p>
        <button type="button" onClick={onConfirm} className="button primary" disabled={busy}><ClipboardCheck size={17} />Подтвердить и отправить в ТОиР</button>
      </div>
    </section>
  )
}

export function Workbench({ context, vehicle, session, vehicles, modelConfigured, onVehicle, onSession }: WorkbenchProps) {
  const [connection, setConnection] = useState<'syncing' | 'ready' | 'failed'>('syncing')
  const [connectionAttempt, setConnectionAttempt] = useState(0)
  const [connectionError, setConnectionError] = useState('')
  const [activity, setActivity] = useState<Action | null>(null)
  const [actionError, setActionError] = useState<{ action: Action; message: string } | null>(null)
  const [result, setResult] = useState<Reply | null>(null)
  const [chat, setChat] = useState<ChatEntry[]>([])
  const [message, setMessage] = useState('')
  const [draft, setDraft] = useState<Draft | null>(null)
  const [receipt, setReceipt] = useState<Receipt | null>(null)
  const [tickets, setTickets] = useState<Ticket[]>([])
  const [ticketLoadFailed, setTicketLoadFailed] = useState(false)
  const actionController = useRef<AbortController | null>(null)
  const chatContainer = useRef<HTMLDivElement>(null)
  const draftContainer = useRef<HTMLDivElement>(null)
  const ready = connection === 'ready'
  const busy = activity !== null
  const selectionLocked = connection === 'syncing' || activity === 'confirm'

  useEffect(() => {
    const controller = new AbortController()
    api.context({ vehicle_id: context.vehicle_id, session_id: context.session_id }, controller.signal).then(() => {
      if (!controller.signal.aborted) setConnection('ready')
    }).catch((error) => {
      if (wasAborted(error)) return
      setConnectionError(errorMessage(error))
      setConnection('failed')
    })
    return () => controller.abort()
  }, [context.vehicle_id, context.session_id, connectionAttempt])

  useEffect(() => {
    const controller = new AbortController()
    api.tickets(context.vehicle_id, controller.signal).then(({ tickets: records }) => {
      if (controller.signal.aborted) return
      setTickets(records)
      setTicketLoadFailed(false)
    }).catch((error) => {
      if (!wasAborted(error)) setTicketLoadFailed(true)
    })
    return () => controller.abort()
  }, [context.vehicle_id, receipt])

  useEffect(() => () => actionController.current?.abort(), [])

  useEffect(() => {
    if (chatContainer.current) chatContainer.current.scrollTop = chatContainer.current.scrollHeight
  }, [chat.length, activity])

  useEffect(() => {
    if (draft) draftContainer.current?.scrollIntoView({ block: 'nearest' })
  }, [draft])

  async function run(action: Action, task: (signal: AbortSignal) => Promise<void>) {
    if (!ready || actionController.current) return
    const controller = new AbortController()
    actionController.current = controller
    setActionError(null)
    setActivity(action)
    try {
      await task(controller.signal)
    } catch (error) {
      if (!wasAborted(error)) setActionError({ action, message: errorMessage(error) })
    } finally {
      actionController.current = null
      if (!controller.signal.aborted) setActivity(null)
    }
  }

  function diagnose() {
    void run('diagnose', async (signal) => {
      const response = await api.diagnose(context, signal)
      if (signal.aborted) return
      setResult(response)
      setDraft(response.draft)
      setChat((items) => [...items, { role: 'assistant', text: response.text, sources: response.sources, showExcerpts: response.mode === 'extractive' }])
    })
  }

  function sendQuestion(question: string, prepare = false) {
    const text = question.trim()
    if (!text) return
    void run('chat', async (signal) => {
      setChat((items) => [...items, { role: 'user', text, sources: [] }])
      setMessage('')
      const response = prepare ? await api.prepare(context, signal) : await api.chat(context, text, signal)
      if (signal.aborted) return
      setChat((items) => [...items, { role: 'assistant', text: response.text, sources: response.sources, showExcerpts: response.mode === 'extractive' }])
      if (response.diagnosis) {
        setResult((previous) => previous ?? { ...response, text: response.diagnosis?.description ?? '', sources: [] })
      }
      if (response.draft) {
        setReceipt(null)
        setDraft(response.draft)
      }
    })
  }

  function sendTyped(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    sendQuestion(message)
  }

  function confirm() {
    if (!draft) return
    void run('confirm', async (signal) => {
      const response = await api.confirm(draft, signal)
      if (signal.aborted) return
      setReceipt(response)
      setDraft(null)
    })
  }

  const diagnosticKind = result?.diagnosis ? resultKind(result.diagnosis) : null
  const currentTicket = tickets.find((ticket) => ticket.session_id === context.session_id)
  const showPrepare = diagnosticKind === 'anomaly' && !draft && !receipt && !currentTicket

  return (
    <>
      <div className="section-heading">
        <div><h1>Диагностика двигателя</h1><p>Акустическая проверка, рекомендации по руководствам и заявки на дефектовку.</p></div>
      </div>
      <div className="workbench-grid">
        <div className="workbench-flow">
          <section className="panel selection-panel" aria-labelledby="selection-heading">
            <div className="panel-title">
              <span className="panel-icon"><Gauge size={21} /></span>
              <div><h2 id="selection-heading">Проверка двигателя</h2><p>Выберите машину и нужную запись.</p></div>
            </div>
            <div className="selection-body">
              <div className="selection-fields">
                <label className="field"><span>Транспортное средство</span>
                  <span className="select-wrap"><Truck size={17} /><select aria-label="Транспортное средство" value={vehicle.vehicle_id} disabled={selectionLocked} onChange={(event) => { const next = vehicles.find((item) => item.vehicle_id === event.target.value); if (next) onVehicle(next) }}>
                    {vehicles.map((item) => <option key={item.vehicle_id} value={item.vehicle_id}>{item.vehicle_id} — {vehicleName(item)}</option>)}
                  </select><ChevronDown size={16} /></span>
                </label>
                <label className="field"><span>Диагностическая проверка</span>
                  <span className="select-wrap"><CalendarDays size={16} /><select aria-label="Диагностическая проверка" value={session.session_id} disabled={selectionLocked} onChange={(event) => onSession(event.target.value)}>
                    {recentSessions(vehicle).map((item) => <option key={item.session_id} value={item.session_id}>{timeLabel(item.checked_at)} · {item.session_id}</option>)}
                  </select><ChevronDown size={16} /></span>
                </label>
              </div>
              {connection === 'failed' && <div className="error-line"><p className="error" role="alert"><CircleAlert size={16} />{connectionError}</p><button type="button" className="button secondary" onClick={() => { setConnection('syncing'); setConnectionAttempt((value) => value + 1) }}><RotateCw size={15} />Повторить</button></div>}
              {actionError?.action === 'diagnose' && <p className="error" role="alert"><CircleAlert size={16} />{actionError.message}</p>}
              <div className="selection-actions">
                <button type="button" className="button primary" onClick={diagnose} disabled={!ready || busy}>
                  {activity === 'diagnose' ? <span className="loader" /> : <Activity size={18} />}
                  {activity === 'diagnose' ? 'Получаем результат…' : 'Получить результат диагностики'}
                </button>
                <span className="selection-hint" aria-live="polite">{connection === 'syncing' ? 'Открываем проверку…' : <><Radio size={14} /> Акустическая диагностика</>}</span>
              </div>
            </div>
          </section>

          {result && <DiagnosticCard result={result} />}

          <section className="panel chat-panel" aria-labelledby="chat-heading">
            <div className="panel-title chat-title">
              <span className="panel-icon chat-icon"><Sparkles size={20} /></span>
              <div><h2 id="chat-heading">Чат с цифровым механиком</h2><p>Ответы по руководствам для {vehicle.engine_model}</p></div>
              <span className="chat-tool"><BookOpen size={15} /> База знаний</span>
            </div>
            {modelConfigured === false && <p className="limited-mode"><CircleAlert size={15} /> Модель не подключена. Доступны диагностика и поиск по руководствам.</p>}
            <div className="chat-scroll" ref={chatContainer} role="log" aria-label="История диалога" aria-live="polite">
              <div className="chat-row assistant">
                <span className="avatar" aria-hidden="true"><Wrench size={15} /></span>
                <div className="chat-entry"><strong className="chat-author">Цифровой механик</strong><div className="bubble">Получите результат проверки или задайте вопрос по двигателю. Я подскажу, что проверить, и покажу страницы руководства.</div></div>
              </div>
              {chat.map((item, index) => <div className={`chat-row ${item.role}`} key={index}>
                {item.role === 'assistant' && <span className="avatar" aria-hidden="true"><Wrench size={15} /></span>}
                <div className="chat-entry">
                  <strong className="chat-author">{item.role === 'assistant' ? 'Цифровой механик' : 'Вы'}</strong>
                  <div className="bubble">{item.role === 'user' ? item.text : <Answer text={item.text} />}</div>
                  <Sources sources={item.sources} showExcerpts={item.showExcerpts} />
                </div>
              </div>)}
              {activity === 'chat' && <div className="chat-pending"><span className="loader" /> Ищем ответ по руководствам…</div>}
            </div>
            {chat.length === 0 && <div className="suggestions" aria-label="Примеры вопросов">
              {questionSuggestions.map((question) => <button type="button" key={question} disabled={!ready || busy} onClick={() => sendQuestion(question)}>{question}<MoveUpRight size={12} /></button>)}
            </div>}
            {showPrepare && <div className="ticket-action"><button type="button" className="button secondary" disabled={!ready || busy} onClick={() => sendQuestion('Создать заявку на дефектовку', true)}><ClipboardList size={17} />Подготовить заявку на дефектовку</button></div>}
            {actionError?.action === 'chat' && <p className="error chat-error" role="alert"><CircleAlert size={16} />{actionError.message}</p>}
            <form className="chat-composer" onSubmit={sendTyped}>
              <input type="text" maxLength={2000} value={message} onChange={(event) => setMessage(event.target.value)} placeholder="Спросите о неисправности или проверке…" aria-label="Сообщение цифровому механику" />
              <button type="submit" disabled={!ready || busy || !message.trim()} aria-label="Отправить сообщение" title="Отправить сообщение" className="button primary"><Send size={18} /></button>
            </form>
            <p className="chat-foot"><CornerDownLeft size={12} /> Enter — отправить вопрос</p>
          </section>

          <div ref={draftContainer}>
            {draft && <DraftPanel draft={draft} onConfirm={confirm} busy={!ready || busy} error={actionError?.action === 'confirm' ? actionError.message : ''} />}
            {receipt && (
              <section className="panel receipt" aria-live="polite">
                <span className="receipt-icon"><Check size={21} /></span>
                <div><h2>Заявка создана</h2><p>ТОиР зарегистрировала заявку <strong>{receipt.ticket_id}</strong></p></div>
              </section>
            )}
          </div>
        </div>

        <VehicleDetails vehicle={vehicle} session={session} onSession={onSession} tickets={tickets} ticketLoadFailed={ticketLoadFailed} selectionLocked={selectionLocked} />
      </div>
    </>
  )
}
