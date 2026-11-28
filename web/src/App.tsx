import { useEffect, useRef, useState } from 'react'
import { Activity, ArrowDown, ArrowRight, CircleHelp, ClipboardList, Gauge, LayoutGrid, RotateCw, Search, ShieldCheck, Truck, Wrench } from 'lucide-react'
import { api, type Context, type Vehicle } from './api'
import { errorMessage, recentSessions, resultKind, resultTitle, timeLabel, vehicleName, wasAborted } from './format'
import { Workbench } from './Workbench'
import { ChecklistPage } from './ChecklistPage'
import { FleetReportPage } from './FleetReportPage'

const filterOptions = [
  { value: 'all', label: 'Все машины' },
  { value: 'anomaly', label: 'Требуют внимания' },
  { value: 'failed', label: 'Повторить запись' },
  { value: 'normal', label: 'Без отклонений' },
] as const

type FleetFilter = typeof filterOptions[number]['value']

function Fleet({ vehicles, onOpen, onReport, onReports }: { vehicles: Vehicle[]; onOpen: (vehicle: Vehicle) => void; onReport: (id: string) => void; onReports: () => void }) {
  const [reportBusy, setReportBusy] = useState(false)
  const [reportError, setReportError] = useState('')
  const reportRequest = useRef<AbortController | null>(null)
  useEffect(() => () => reportRequest.current?.abort(), [])
  async function runReport() {
    if (reportRequest.current) return
    const request = new AbortController(); reportRequest.current = request; setReportBusy(true); setReportError('')
    try { const result = await api.runFleetReport(request.signal); if (!request.signal.aborted) onReport(result.id) }
    catch (cause) { if (!wasAborted(cause) && !request.signal.aborted) setReportError(errorMessage(cause)) }
    finally { if (reportRequest.current === request) reportRequest.current = null; if (!request.signal.aborted) setReportBusy(false) }
  }
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<FleetFilter>('all')
  const byAttention = new Map([['anomaly', 0], ['failed', 1], ['normal', 2]])
  const fleet = vehicles.map((vehicle) => {
    const last = recentSessions(vehicle)[0]
    return { vehicle, last, kind: last ? resultKind(last) : null }
  })
  const search = query.trim().toLocaleLowerCase('ru-RU')
  const matching = fleet.filter(({ vehicle, kind }) => {
    const fields = [vehicle.vehicle_id, vehicle.garage_no, vehicle.model, vehicle.engine_model].join(' ').toLocaleLowerCase('ru-RU')
    return (filter === 'all' || kind === filter) && fields.includes(search)
  }).sort((left, right) => {
    const order = (byAttention.get(left.kind ?? '') ?? 3) - (byAttention.get(right.kind ?? '') ?? 3)
    if (order) return order
    if (left.kind === 'anomaly' && right.kind === 'anomaly') {
      const scoreOrder = (right.last?.anomaly_score ?? -1) - (left.last?.anomaly_score ?? -1)
      if (scoreOrder) return scoreOrder
    }
    return (right.last ? Date.parse(right.last.checked_at) : 0) - (left.last ? Date.parse(left.last.checked_at) : 0)
  })

  return (
    <>
      <div className="section-heading">
        <div><h1>Состояние автопарка</h1><p>Обзор по последней акустической проверке каждой машины.</p></div>
      </div>
      <section className="panel mechanic-section-body"><h2>Проверка всего транспорта</h2><p>Соберите результаты последних записей всех автомобилей в один отчёт.</p><div className="fleet-report-actions"><button className="button primary mechanic-button" type="button" disabled={reportBusy} onClick={() => void runReport()}>{reportBusy ? <span className="loader" /> : <ClipboardList size={23} />}{reportBusy ? 'Проверяем транспорт…' : 'Проверить весь транспорт'}</button><button className="button secondary mechanic-button" type="button" onClick={onReports}>Сохранённые отчёты</button></div>{reportError && <p className="mechanic-error" role="alert">{reportError}</p>}</section>
      <div className="fleet-summary" aria-label="Фильтр машин по состоянию">
        {filterOptions.map(({ value, label }) => (
          <button type="button" key={value} onClick={() => setFilter(value)} aria-pressed={filter === value} className="fleet-metric">
            <span className={`fleet-metric-icon ${value}`}>{value === 'all' ? <Truck /> : value === 'normal' ? <ShieldCheck /> : value === 'failed' ? <RotateCw /> : <Activity />}</span>
            <span><span className="fleet-metric-number">{value === 'all' ? fleet.length : fleet.filter(({ kind }) => kind === value).length}</span><span className="fleet-metric-label">{label}</span></span>
          </button>
        ))}
      </div>
      <section className="panel fleet-panel" aria-labelledby="fleet-list-heading">
        <div className="panel-title fleet-toolbar">
          <div><h2 id="fleet-list-heading">Транспортные средства</h2><p><ArrowDown size={13} /> Сначала машины, которым нужна проверка</p></div>
          <label className="fleet-search"><Search size={18} /><input type="search" placeholder="Номер, модель или двигатель" value={query} onChange={(event) => setQuery(event.target.value)} aria-label="Поиск по автопарку" /></label>
        </div>
        {matching.length ? (
          <ul className="fleet-list">
            {matching.map(({ vehicle, last, kind }) => (
              <li key={vehicle.vehicle_id}>
                <button className="fleet-row" type="button" onClick={() => onOpen(vehicle)}>
                  <span className="fleet-vehicle"><span className="fleet-vehicle-icon"><Truck size={18} /></span><span><strong>{vehicleName(vehicle)}</strong><span>{vehicle.vehicle_id} · {vehicle.garage_no}</span></span></span>
                  <span className="fleet-engine">{vehicle.engine_model}</span>
                  <span className="fleet-time">{last ? timeLabel(last.checked_at) : '—'}</span>
                  {kind ? <span className={`badge ${kind}`}>{resultTitle[kind]}</span> : <span className="badge">Нет проверок</span>}
                  <ArrowRight size={17} className="fleet-arrow" />
                </button>
              </li>
            ))}
          </ul>
        ) : <div className="list-empty">Машины с такими параметрами не найдены.</div>}
      </section>
    </>
  )
}

type Page = { kind: 'workbench' | 'fleet' } | { kind: 'checklists'; id?: string; version?: number } | { kind: 'reports'; id?: string }
function locationPage(): Page {
  const query = new URLSearchParams(window.location.search)
  const match = window.location.pathname.match(/^\/checklists(?:\/([^/]+))?\/?$/)
  if (match) { const version = Number(query.get('version')); return { kind: 'checklists', id: match[1], version: Number.isInteger(version) && version > 0 ? version : undefined } }
  if (window.location.pathname === '/fleet-reports') return { kind: 'reports', id: query.get('id') ?? undefined }
  return { kind: window.location.pathname === '/fleet' ? 'fleet' : 'workbench' }
}
function pagePath(page: Page) {
  if (page.kind === 'checklists') return `/checklists${page.id ? `/${encodeURIComponent(page.id)}` : ''}${page.version ? `?version=${page.version}` : ''}`
  if (page.kind === 'reports') return `/fleet-reports${page.id ? `?id=${encodeURIComponent(page.id)}` : ''}`
  return page.kind === 'fleet' ? '/fleet' : '/'
}

export function App() {
  const [page, setPage] = useState<Page>(locationPage)
  const [vehicles, setVehicles] = useState<Vehicle[]>([])
  const [selection, setSelection] = useState<Context | null>(null)
  const [catalogLoading, setCatalogLoading] = useState(true)
  const [catalogError, setCatalogError] = useState('')
  const [catalogVersion, setCatalogVersion] = useState(0)
  const [health, setHealth] = useState<'loading' | 'online' | 'degraded' | 'offline'>('loading')
  const [modelConfigured, setModelConfigured] = useState<boolean>()

  useEffect(() => { const onPop = () => setPage(locationPage()); window.addEventListener('popstate', onPop); return () => window.removeEventListener('popstate', onPop) }, [])
  function navigate(next: Page) { window.history.pushState(null, '', pagePath(next)); setPage(next); window.scrollTo({ top: 0, behavior: 'instant' }) }

  useEffect(() => {
    const controller = new AbortController()
    api.vehicles(controller.signal).then(({ vehicles: incoming }) => {
      setVehicles(incoming)
      setSelection((current) => {
        const vehicle = incoming.find((entry) => entry.vehicle_id === current?.vehicle_id) ?? incoming[0]
        const session = vehicle && (vehicle.sessions.find((entry) => entry.session_id === current?.session_id) ?? recentSessions(vehicle)[0])
        return vehicle && session ? { vehicle_id: vehicle.vehicle_id, session_id: session.session_id } : null
      })
    }).catch((error) => {
      if (!wasAborted(error)) setCatalogError(errorMessage(error))
    }).finally(() => {
      if (!controller.signal.aborted) setCatalogLoading(false)
    })
    return () => controller.abort()
  }, [catalogVersion])

  useEffect(() => {
    const controller = new AbortController()
    async function refreshHealth() {
      try {
        const { status, model_configured } = await api.health(controller.signal)
        setHealth(status === 'ok' || status === 'ready' ? 'online' : 'degraded')
        setModelConfigured(model_configured)
      } catch (error) {
        if (!wasAborted(error)) setHealth('offline')
      }
    }
    void refreshHealth()
    const timer = window.setInterval(refreshHealth, 45_000)
    return () => { controller.abort(); window.clearInterval(timer) }
  }, [])

  function selectVehicle(vehicle: Vehicle) {
    const session = recentSessions(vehicle)[0]
    if (!session) return
    setSelection({ vehicle_id: vehicle.vehicle_id, session_id: session.session_id })
    navigate({ kind: 'workbench' })
  }

  const vehicle = vehicles.find((entry) => entry.vehicle_id === selection?.vehicle_id)
  const session = vehicle?.sessions.find((entry) => entry.session_id === selection?.session_id)

  return (
    <div className="app-shell mechanic-mode">
      <a className="skip-link" href="#main-content">К основному содержимому</a>
      <aside className="sidebar">
        <button className="brand" type="button" onClick={() => navigate({ kind: 'workbench' })} aria-label="Цифровой механик, проверка автомобиля">
          <span className="brand-icon"><Wrench size={22} strokeWidth={2.3} /></span>
          <span><strong>Цифровой механик</strong><small>Рабочее место</small></span>
        </button>
        <nav className="sidebar-nav" aria-label="Разделы">
          <button className={page.kind === 'workbench' ? 'nav-button active' : 'nav-button'} aria-current={page.kind === 'workbench' ? 'page' : undefined} type="button" onClick={() => navigate({ kind: 'workbench' })}><Gauge /><span>Проверка автомобиля</span></button>
          <button className={page.kind === 'fleet' ? 'nav-button active' : 'nav-button'} aria-current={page.kind === 'fleet' ? 'page' : undefined} type="button" onClick={() => navigate({ kind: 'fleet' })}><LayoutGrid /><span>Автопарк</span></button>
          <button className={page.kind === 'checklists' ? 'nav-button active' : 'nav-button'} aria-current={page.kind === 'checklists' ? 'page' : undefined} type="button" onClick={() => navigate({ kind: 'checklists' })}><ClipboardList /><span>Чек-листы</span></button>
        </nav>
        <div className="sidebar-info">
          <div className="sidebar-info-icon"><CircleHelp size={16} /></div>
          <div><strong>Учебный стенд</strong><small>Демонстрационные записи</small></div>
        </div>
      </aside>

      <div className="main-shell">
        <header className="topbar">
          <div className="breadcrumbs"><span>Рабочее место механика</span><span className="crumb-separator">/</span><strong>{page.kind === 'workbench' ? 'Проверка автомобиля' : page.kind === 'checklists' ? 'Чек-листы' : page.kind === 'reports' ? 'Отчёт по автопарку' : 'Автопарк'}</strong></div>
          <div className={`health ${health}`}><span />{{ online: 'Готов к работе', degraded: 'Частичная доступность', offline: 'Сервис недоступен', loading: 'Проверяем связь' }[health]}</div>
        </header>
        <main className="main-content" id="main-content">
          {page.kind === 'checklists' && <ChecklistPage key={`${page.id ?? 'list'}:${page.version ?? ''}`} id={page.id} version={page.version} onOpen={(id, version) => navigate({ kind: 'checklists', id, version })} onList={() => navigate({ kind: 'checklists' })} onWorkbench={() => navigate({ kind: 'workbench' })} />}
          {page.kind === 'reports' && <FleetReportPage key={page.id ?? 'list'} id={page.id} onOpen={(id) => navigate({ kind: 'reports', id })} onList={() => navigate({ kind: 'reports' })} onFleet={() => navigate({ kind: 'fleet' })} />}
          <div hidden={page.kind === 'checklists' || page.kind === 'reports'}>

          {catalogLoading || catalogError || !vehicle || !session || !selection ? (
            <>
              <div className="section-heading">
                <div><h1>{page.kind === 'workbench' ? 'Проверка автомобиля' : 'Состояние автопарка'}</h1><p>Акустическая проверка, рекомендации по руководствам и заявки на дефектовку.</p></div>
              </div>
              <section className="panel catalog-state" aria-live="polite">
                {catalogLoading ? <><span className="loader" />Загружаем автопарк…</> : <><ClipboardList size={24} /><span>{catalogError || 'В каталоге нет доступных проверок.'}</span><button type="button" className="button secondary" onClick={() => { setCatalogError(''); setCatalogLoading(true); setCatalogVersion((current) => current + 1) }}>Обновить</button></>}
              </section>
            </>
          ) : (
            <>
              {page.kind === 'fleet' && <Fleet vehicles={vehicles} onOpen={selectVehicle} onReport={(id) => navigate({ kind: 'reports', id })} onReports={() => navigate({ kind: 'reports' })} />}
              <div hidden={page.kind !== 'workbench'}>
                <Workbench
                  key={`${selection.vehicle_id}:${selection.session_id}`}
                  context={selection}
                  vehicle={vehicle}
                  session={session}
                  vehicles={vehicles}
                  modelConfigured={modelConfigured}
                  onChecklist={(id, version) => navigate({ kind: 'checklists', id, version })}
                  onVehicle={selectVehicle}
                  onSession={(sessionId) => setSelection({ ...selection, session_id: sessionId })}
                />
              </div>
            </>
          )}
          </div>
        </main>
      </div>
    </div>
  )
}
