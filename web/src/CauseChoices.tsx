import { ArrowUpRight, BookOpen } from 'lucide-react'
import type { InspectionCause, Source } from './api'

function safeLink(value: string) {
  if (value.startsWith('/api/manuals/')) return value
  try { const url = new URL(value); return url.protocol === 'https:' && !url.username && !url.password ? url.href : undefined } catch { return undefined }
}

export function ManualLinks({ sources }: { sources: Source[] }) {
  return <ul className="mechanic-source-list">{sources.map((source) => {
    const href = safeLink(source.url)
    return <li key={source.manual + ':' + source.pdf_page}>{href ? <a href={href} target="_blank" rel="noopener noreferrer"><BookOpen size={18} />{source.manual} · страница {source.pdf_page}<ArrowUpRight size={16} /></a> : <span>{source.manual} · страница {source.pdf_page}</span>}</li>
  })}</ul>
}

export function CauseChoices({ causes, selected, disabled, onToggle }: {
  causes: InspectionCause[]; selected: string[]; disabled: boolean; onToggle: (id: string) => void
}) {
  return <div className="mechanic-causes">{causes.map((cause) => <article key={cause.id} className={'mechanic-cause' + (selected.includes(cause.id) ? ' is-selected' : '')}>
    <label className="mechanic-cause-label">
      <input type="checkbox" checked={selected.includes(cause.id)} disabled={disabled} onChange={() => onToggle(cause.id)} />
      <span>{cause.label}</span>
    </label>
    <details className="mechanic-evidence"><summary>Что проверить и на чём основана версия</summary>
      <p>{cause.check}</p>
      {cause.references.length > 0 && <ManualLinks sources={cause.references} />}
      {cause.evidence.map((source) => {
        const href = safeLink(source.url)
        return <div className="mechanic-web-source" key={source.source_id}>
          {href ? <a href={href} target="_blank" rel="noopener noreferrer">{source.title}<ArrowUpRight size={16} /></a> : <strong>{source.title}</strong>}
          {source.excerpt && <blockquote>{source.excerpt}</blockquote>}
          {source.scope !== 'exact' && <p>Нужно сверить, подходит ли источник к этому исполнению двигателя.</p>}
          {source.content_basis === 'search_summary' && <p>Полная страница недоступна. Есть только краткое описание публикации.</p>}
        </div>
      })}
    </details>
  </article>)}</div>
}
