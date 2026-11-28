import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowUpRight, BookOpen, ChevronDown, Search } from 'lucide-react'
import { api, type Context, type ResearchResult, type ResearchSource, type ResearchStatus } from './api'
import { errorMessage, wasAborted } from './format'

function sourceLink(value: string) {
  if (value.startsWith('/api/manuals/')) return value
  try {
    const url = new URL(value)
    return url.protocol === 'https:' ? url.href : undefined
  } catch {
    return undefined
  }
}

function ResearchSources({ items }: { items: ResearchSource[] }) {
  const labels = { manual: 'Руководство', manufacturer: 'Документ или каталог изготовителя', forum: 'Наблюдение на форуме' }
  const scopes = { exact: 'Модель указана в источнике — сверьте исполнение', family: 'Семейство двигателей — нужна сверка применимости', unknown: 'Точная модификация не установлена' }
  return <ul className="research-sources">{items.map((item) => {
    const href = sourceLink(item.url)
    return <li key={item.source_id + ':' + (item.page ?? '')}>
      <span className={'research-kind ' + item.kind}>{labels[item.kind]}</span>
      {href ? <a href={href} target="_blank" rel="noopener noreferrer">{item.title}{item.page ? ' · PDF, стр. ' + item.page : ''}<ArrowUpRight size={13} /></a> : <strong>{item.title}</strong>}
      <small>{scopes[item.scope]}{item.relation === 'context' ? ' · Контекст для проверки гипотезы' : ''}</small>
      {item.note && <p>{item.note}</p>}
      {item.source_note && item.source_note !== item.note && <p className="research-source-note">{item.source_note}</p>}
    </li>
  })}</ul>
}

export function ResearchPanel({ context, ready, hasDiagnosis, engine }: {
  context: Context; ready: boolean; hasDiagnosis: boolean; engine: string
}) {
  const [status, setStatus] = useState<ResearchStatus | null>(null)
  const [query, setQuery] = useState('')
  const [result, setResult] = useState<ResearchResult | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const request = useRef<AbortController | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    api.researchStatus(controller.signal).then((value) => {
      if (!controller.signal.aborted) setStatus(value)
    }).catch((cause) => {
      if (!wasAborted(cause)) setError(errorMessage(cause))
    })
    return () => { controller.abort(); request.current?.abort() }
  }, [])

  async function run(analyze: boolean) {
    if (!ready || !status?.ready || request.current) return
    const controller = new AbortController()
    request.current = controller
    setBusy(true)
    setError('')
    setResult(null)
    try {
      const value = analyze ? await api.researchAnalyze(context, controller.signal)
        : await api.researchSearch(context, query.trim(), controller.signal)
      if (!controller.signal.aborted) setResult(value)
    } catch (cause) {
      if (!wasAborted(cause)) setError(errorMessage(cause))
    } finally {
      if (request.current === controller) request.current = null
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (query.trim()) void run(false)
  }

  return <details className="panel research-panel">
    <summary><BookOpen size={19} /><span><strong>Возможные причины и опыт ремонта</strong><small>Дополнительные источники для {engine}</small></span><ChevronDown size={17} /></summary>
    <div className="research-body">
      <p className="research-intro">Поиск по сохранённым карточкам причин и описаниям материалов изготовителей и профильных форумов.</p>
      {status?.ready && <p className="research-counts">{status.hypotheses} гипотеза · {status.sources} источников в базе, включая {status.forum_sources} форумных</p>}
      {status && !status.ready && <p role="status">Дополнительная база временно недоступна.</p>}
      <form className="research-form" onSubmit={search}>
        <label className="field"><span>Признак, узел или возможная причина</span><input type="search" maxLength={2000} placeholder="Например: стук, траверса или давление масла" value={query} onChange={(event) => setQuery(event.target.value)} /></label>
        <button type="submit" className="button secondary" disabled={!ready || !status?.ready || busy || !query.trim()}><Search size={16} />Найти материалы</button>
      </form>
      <button type="button" className="button secondary" disabled={!ready || !status?.ready || !hasDiagnosis || busy} onClick={() => void run(true)}>Подобрать причины по результату ML</button>
      {!hasDiagnosis && <p className="research-help">Для подбора по ML сначала получите результат диагностики.</p>}
      <p className="research-notice">Форумные наблюдения — гипотезы для очной проверки. Допуски, моменты затяжки и процедуры сверяйте с применимым документом изготовителя. В заявку входят работы и страницы из проверенных руководств.</p>
      {busy && <p role="status">Ищем по выбранному двигателю…</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {result && <div className="research-results" aria-live="polite">
        {result.reason && <p>{result.reason}</p>}
        {result.caveats.map((item) => <p className="research-caveat" key={item}>{item}</p>)}
        {result.hypotheses.map((item, index) => <article className="research-hypothesis" key={item.id}>
          <h3>{index + 1}. {item.cause}</h3>
          <p className="research-basis">{item.basis === 'symptoms' ? 'Совпавшие признаки: ' + item.matched_symptoms.join('; ') : item.basis === 'fault_code' ? 'Найдена по коду ML; совпадение описанных признаков не установлено.' : 'Найдена по поисковому запросу; связь с текущей записью ML не установлена.'}</p>
          <p><strong>Следующая проверка:</strong> {item.check}</p>
          <details className="research-evidence"><summary>Основания и ограничения источников</summary><ResearchSources items={item.evidence} /></details>
        </article>)}
        {Boolean(result.evidence?.length) && <ResearchSources items={result.evidence!} />}
        {Boolean(result.sources?.length) && <div><h3>Материалы по запросу</h3><ResearchSources items={result.sources!} /></div>}
        {Boolean(result.limitations?.length) && <details className="research-evidence"><summary>Ограничения по двигателю</summary><ul>{result.limitations!.map((item) => <li key={item}>{item}</li>)}</ul></details>}
      </div>}
    </div>
  </details>
}
