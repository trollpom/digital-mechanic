import { useEffect, useState } from 'react'
import { Activity, ArrowDown, ArrowRight, CircleHelp, ClipboardList, Gauge, LayoutGrid, RotateCw, Search, ShieldCheck, Truck, Wrench } from 'lucide-react'
import { api, type Context, type Vehicle } from './api'
import { errorMessage, recentSessions, resultKind, resultTitle, timeLabel, vehicleName, wasAborted } from './format'
import { Workbench } from './Workbench'

const filterOptions = [
  { value: 'all', label: 'Все машины' },
  { value: 'anomaly', label: 'Требуют внимания' },
  { value: 'failed', label: 'Повторить запись' },
  { value: 'normal', label: 'Без отклонений' },
] as const

type FleetFilter = typeof filterOptions[number]['value']

function Fleet({ vehicles, onOpen }: { vehicles: Vehicle[]; onOpen: (vehicle: Vehicle) => void }) {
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
          <div><h2 id="fleet-list-heading">Транспортные средства</h2><p><ArrowDown size={13} /> Отклонения выше по оценке ML, далее записи на повтор и норма</p></div>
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

export function App() {
  const [page, setPage] = useState<'workbench' | 'fleet'>('workbench')
  const [vehicles, setVehicles] = useState<Vehicle[]>([])
  const [selection, setSelection] = useState<Context | null>(null)
  const [catalogLoading, setCatalogLoading] = useState(true)
  const [catalogError, setCatalogError] = useState('')
  const [catalogVersion, setCatalogVersion] = useState(0)
  const [health, setHealth] = useState<'loading' | 'online' | 'degraded' | 'offline'>('loading')
  const [modelConfigured, setModelConfigured] = useState<boolean>()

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
    setPage('workbench')
  }

  const vehicle = vehicles.find((entry) => entry.vehicle_id === selection?.vehicle_id)
  const session = vehicle?.sessions.find((entry) => entry.session_id === selection?.session_id)

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">К основному содержимому</a>
      <aside className="sidebar">
        <button className="brand" type="button" onClick={() => setPage('workbench')} aria-label="MotorMind AI, диагностика">
          <span className="brand-icon"><Wrench size={22} strokeWidth={2.3} /></span>
          <span><strong>MotorMind <b>AI</b></strong><small>Цифровой механик</small></span>
        </button>
        <nav className="sidebar-nav" aria-label="Разделы">
          <button className={page === 'workbench' ? 'nav-button active' : 'nav-button'} aria-current={page === 'workbench' ? 'page' : undefined} type="button" onClick={() => setPage('workbench')}><Gauge /><span>Диагностика</span></button>
          <button className={page === 'fleet' ? 'nav-button active' : 'nav-button'} aria-current={page === 'fleet' ? 'page' : undefined} type="button" onClick={() => setPage('fleet')}><LayoutGrid /><span>Автопарк</span></button>
        </nav>
        <div className="sidebar-info">
          <div className="sidebar-info-icon"><CircleHelp size={16} /></div>
          <div><strong>Учебный стенд</strong><small>Синтетические данные НейроДВС</small></div>
        </div>
      </aside>

      <div className="main-shell">
        <header className="topbar">
          <div className="breadcrumbs"><span>Рабочее место механика</span><span className="crumb-separator">/</span><strong>{page === 'workbench' ? 'Диагностика' : 'Автопарк'}</strong></div>
          <div className={`health ${health}`}><span />{{ online: 'Сервис на связи', degraded: 'Частичная доступность', offline: 'Сервис недоступен', loading: 'Проверяем связь' }[health]}</div>
        </header>
        <main className="main-content" id="main-content">
          {catalogLoading || catalogError || !vehicle || !session || !selection ? (
            <>
              <div className="section-heading">
                <div><h1>{page === 'workbench' ? 'Диагностика двигателя' : 'Состояние автопарка'}</h1><p>Акустическая проверка, рекомендации по руководствам и заявки на дефектовку.</p></div>
              </div>
              <section className="panel catalog-state" aria-live="polite">
                {catalogLoading ? <><span className="loader" />Загружаем автопарк…</> : <><ClipboardList size={24} /><span>{catalogError || 'В каталоге нет доступных проверок.'}</span><button type="button" className="button secondary" onClick={() => { setCatalogError(''); setCatalogLoading(true); setCatalogVersion((current) => current + 1) }}>Обновить</button></>}
              </section>
            </>
          ) : (
            <>
              {page === 'fleet' && <Fleet vehicles={vehicles} onOpen={selectVehicle} />}
              <div hidden={page !== 'workbench'}>
                <Workbench
                  key={`${selection.vehicle_id}:${selection.session_id}`}
                  context={selection}
                  vehicle={vehicle}
                  session={session}
                  vehicles={vehicles}
                  modelConfigured={modelConfigured}
                  onVehicle={selectVehicle}
                  onSession={(sessionId) => setSelection({ ...selection, session_id: sessionId })}
                />
              </div>
            </>
          )}
        </main>
      </div>
    </div>
  )
}
