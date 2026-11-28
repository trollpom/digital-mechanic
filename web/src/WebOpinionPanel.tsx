import { useEffect, useState } from 'react'
import { ArrowUpRight, Globe, RotateCw } from 'lucide-react'
import { api, type Context, type Diagnostic, type WebResearchResult, type WebResearchSource } from './api'
import { errorMessage, wasAborted } from './format'

function safeExternal(value: string) {
  try {
    const url = new URL(value)
    return url.protocol === 'https:' && !url.username && !url.password ? url.href : undefined
  } catch { return undefined }
}

function WebSource({ source }: { source: WebResearchSource }) {
  const href = safeExternal(source.url)
  return <div className="web-opinion-source">
    {href ? <a href={href} target="_blank" rel="noopener noreferrer">{source.title}<ArrowUpRight size={13} /></a> : <strong>{source.title}</strong>}
    <small>{source.scope === 'exact' ? 'Модель упомянута в публикации; комплектацию нужно сверить.' : 'Применимость к этой модификации не подтверждена.'} {source.content_basis === 'page' ? 'Доступен текст страницы.' : 'Доступно только описание из поисковой выдачи.'}</small>
    {source.excerpt && <blockquote>{source.excerpt}</blockquote>}
  </div>
}

export function WebOpinionPanel({ context, diagnosis, ready }: {
  context: Context; diagnosis: Diagnostic | null; ready: boolean
}) {
  const [result, setResult] = useState<WebResearchResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const eligible = diagnosis?.status === 'anomaly' && diagnosis.signal_quality !== 'bad'

  useEffect(() => {
    setResult(null)
    setError('')
    if (!ready || !diagnosis || diagnosis.status !== 'anomaly' || diagnosis.signal_quality === 'bad') {
      setBusy(false)
      return
    }
    const controller = new AbortController()
    setBusy(true)
    api.researchWeb({ vehicle_id: context.vehicle_id, session_id: context.session_id }, controller.signal).then((value) => {
      if (!controller.signal.aborted) setResult(value)
    }).catch((cause) => {
      if (!wasAborted(cause) && !controller.signal.aborted) setError(errorMessage(cause))
    }).finally(() => { if (!controller.signal.aborted) setBusy(false) })
    return () => controller.abort()
  }, [ready, context.vehicle_id, context.session_id, diagnosis, attempt])

  if (!eligible) return null
  const google = result?.google_url ? safeExternal(result.google_url) : undefined
  const checked = result?.checked_at ? new Date(result.checked_at).toLocaleString('ru-RU') : ''
  return <section className="panel web-opinion-panel" aria-labelledby="web-opinion-heading">
    <div className="panel-title"><span className="panel-icon"><Globe size={20} /></span><div><h2 id="web-opinion-heading">Альтернативное мнение из интернета</h2><p>Поиск по модели двигателя и описанию выявленного отклонения.</p></div></div>
    <div className="web-opinion-body" aria-live="polite">
      <p className="research-notice">Версии из публикаций требуют проверки механиком. Совпадение симптомов не подтверждает неисправность.</p>
      {busy && <p className="web-opinion-pending" role="status"><span className="loader" />Ищем публикации и сопоставляем возможные причины…</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {result && <>
        {result.query && <p className="research-help">Запрос: {result.query}</p>}
        {result.reason && <p>{result.reason}</p>}
        {result.caveats.map((text) => <p className="research-caveat" key={text}>{text}</p>)}
        {result.hypotheses.map((item, index) => <article className="research-hypothesis" key={item.cause + index}>
          <h3>Возможная причина: {item.cause}</h3>
          {item.evidence.map((source) => <WebSource key={source.source_id} source={source} />)}
        </article>)}
        {Boolean(result.sources.length) && <details className="research-evidence"><summary>Найденные публикации ({result.sources.length})</summary>{result.sources.map((source) => <WebSource key={source.source_id} source={source} />)}</details>}
        {checked && <p className="research-help">Поиск выполнен {checked}{result.cached ? ' · сохранённый результат, не старше 15 минут' : ''}. Провайдер: DeepSeek Web Search.</p>}
        {google && <p><a href={google} target="_blank" rel="noopener noreferrer">Открыть этот запрос в Google <ArrowUpRight size={13} /></a></p>}
      </>}
      {!busy && <button type="button" className="button secondary" disabled={!ready} onClick={() => setAttempt((value) => value + 1)}><RotateCw size={15} />Повторить поиск</button>}
    </div>
  </section>
}
