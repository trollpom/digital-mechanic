import { Download, Wrench } from 'lucide-react'
import type { RepairReport } from './api'
import { ManualLinks } from './CauseChoices'

export function RepairPanel({ report }: { report: RepairReport }) {
  return <section className="panel mechanic-repair-report" aria-labelledby="repair-report-heading" aria-live="polite">
    <div className="mechanic-section-head"><span className="mechanic-step"><Wrench size={23} /></span><div><h2 id="repair-report-heading">Рекомендации по ремонту</h2><p>{report.vehicle_id} · {report.engine_model}</p></div></div>
    <div className="mechanic-section-body">
      <p className="mechanic-notice">{report.notice}</p>
      <a className="button primary mechanic-button" href={`/api/repair/reports/${encodeURIComponent(report.id)}/pdf`} download><Download size={22} />Скачать рекомендации в PDF</a>
      <p className="mechanic-muted">В PDF включены план работ и оригинальные заводские страницы со схемами, таблицами и примечаниями.</p>
      {report.plans.map((plan, planIndex) => <article key={planIndex} className="repair-plan">
        <h3>{plan.cause}</h3><p>{plan.basis}</p>
        {plan.stages.map((stage, index) => <details key={`${stage.code}-${index}`} className="repair-stage" open={index === 0}>
          <summary>{index + 1}. {stage.title}</summary>
          {stage.actions.map((text, actionIndex) => <p key={actionIndex}>{text}</p>)}
          {stage.procedures.map((source, sourceIndex) => <div className="repair-procedure" key={sourceIndex}><strong>По руководству двигателя</strong><p className="mechanic-answer">{source.presentation === 'table' ? 'Заводская таблица сохранена в оригинальном виде в приложении PDF. Откройте её по ссылке или скачайте рекомендации.' : source.excerpt}</p><ManualLinks sources={[source]} /></div>)}
          {stage.gaps.map((text, gapIndex) => <p className="mechanic-muted" key={gapIndex}>{text}</p>)}
        </details>)}
        {plan.parts.length > 0 && <><h3>Детали и расходники</h3><ul>{plan.parts.map((part, index) => <li key={index}>{part}</li>)}</ul></>}
        {plan.general_sources.length > 0 && <details className="mechanic-evidence"><summary>Источники типового порядка ремонта</summary><p>Общие рекомендации производителя уплотнений. Применимость и параметры определяются руководством двигателя.</p><ul>{plan.general_sources.map((source) => <li key={source.url}><a href={source.url} target="_blank" rel="noreferrer">{source.title}</a></li>)}</ul></details>}
      </article>)}
    </div>
  </section>
}
