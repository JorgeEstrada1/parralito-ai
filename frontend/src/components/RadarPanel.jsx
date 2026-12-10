import { useEffect, useMemo, useState } from 'react'
import { RADAR_STATE } from '../config.js'
import { store } from '../store.js'

// Panel de Radar AI. Todo lo que muestra sale del backend (SQLite + estado por WebSocket):
// no hay barras de progreso simuladas; el avance es «pasos completados / pasos totales».

const PROPOSAL_STATUS = {
  pending_approval: 'Pendiente', draft_review: 'Aprobada · guion en revisión',
  script_approved: 'Aprobada · guion aprobado', discarded: 'Descartada',
}
const RUN_KIND = { manual: 'Manual', scheduled: 'Programada', catchup: 'Recuperación', retry: 'Reintento' }
const RUN_STATUS = { running: 'En curso', done: 'Completa', partial: 'Parcial', error: 'Error', interrupted: 'Interrumpida' }
const SRC_STATUS = { ok: 'OK', cached: 'OK (caché)', error: 'Falló', unavailable: 'No disponible' }
const PLATFORMS = ['Google Trends', 'Wikipedia', 'YouTube', 'Calendario', 'TikTok', 'Instagram', 'YouTube Shorts', 'Facebook', 'Otro']
const METRIC = { busquedas_aprox: 'búsquedas aprox. (Google)', visitas_dia: 'visitas en un día (Wikipedia)', viewCount: 'vistas (YouTube)', likeCount: 'me gusta', commentCount: 'comentarios', duracion_s: 's de duración', vistas_por_hora_calculado: 'vistas/hora (calculado por Radar)' }
const isLocal = ['127.0.0.1', 'localhost', '[::1]'].includes(location.hostname)

const when = (iso) => (iso ? new Date(iso).toLocaleString('es-BO', { timeZone: 'America/La_Paz', day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '—')
const usd = (n) => `US$ ${(n || 0).toFixed(n && n < 0.01 ? 5 : 4)}`
const num = (v) => (typeof v === 'number' ? v.toLocaleString('es-BO') : v)
const readName = () => { try { return localStorage.getItem('parralito.reviewer') || '' } catch { return '' } }
const saveName = (v) => { try { localStorage.setItem('parralito.reviewer', v) } catch { /* sin almacenamiento */ } }

function Metrics({ metrics }) {
  const entries = Object.entries(metrics || {})
  if (!entries.length) return <span className="muted">sin métricas publicadas por la fuente</span>
  return <span>{entries.map(([k, v]) => `${num(v)} ${METRIC[k] || k.replace(/_/g, ' ')}`).join(' · ')}</span>
}

function Evidence({ items }) {
  if (!items?.length) return <p className="muted small">Sin evidencia de tendencia: propuesta editorial.</p>
  return (
    <ul className="evidence">
      {items.slice(0, 5).map((e, i) => <li key={i}>{e.url ? <a href={e.url} target="_blank" rel="noopener noreferrer nofollow">{e.label}</a> : e.label}</li>)}
    </ul>
  )
}

function Score({ p }) {
  const b = p.score_breakdown
  return (
    <span className="score" title={b ? Object.entries(b).map(([k, v]) => `${k.replace(/_/g, ' ')}: ${v.puntos}/${v.max} (${v.detalle})`).join('\n') : ''}>
      {p.score ?? '—'}/100 <small>estimación interna</small>
    </span>
  )
}

// ------------------------------------------------------------------ propuesta
function ProposalCard({ p, reviewer, blocked, onDone }) {
  const pl = p.payload
  const [confirm, setConfirm] = useState(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')
  const act = async (action) => {
    setBusy(true); setMsg('')
    try {
      await store.radarAction(p.id, action, action === 'discard'
        ? { reviewer, revision: p.revision, note: '' }
        : { approved: true, reviewer, revision: p.revision })
      onDone?.(action === 'discard' ? 'Propuesta descartada.' : 'Aprobada: Parri recibió la tarea y Tefi tiene un borrador local. Sin costo de API.')
    } catch (e) { setMsg(e.message) } finally { setBusy(false); setConfirm(null) }
  }
  const editorial = pl.origin !== 'radar_auto'
  return (
    <article className={`proposal st-${p.status}`}>
      <header>
        <b>{pl.title}</b>
        <span className={`tag ${p.status}`}>{PROPOSAL_STATUS[p.status] || p.status}</span>
      </header>
      {!editorial && p.status === 'pending_approval' && !Array.isArray(pl.commercial_hits) &&
        <p className="muted small">Generada antes de los filtros actuales.</p>}
      {editorial
        ? <p className="warn small">Propuesta editorial: no hay evidencia de que sea una tendencia ni de viralidad.</p>
        : <>
            <p className="small">Fuente: <b>{pl.source?.platform}</b>{pl.source?.url && <> · <a href={pl.source.url} target="_blank" rel="noopener noreferrer nofollow">ver original</a></>} · confianza del dato: {pl.confidence || '—'} · <Score p={pl} /></p>
            {pl.signal && <p className="small"><span className={`tag ${pl.trend_verified ? 'verified' : ''}`}>{pl.trend_verified ? 'Tendencia verificada' : 'No verificada'}</span> {pl.signal}</p>}
          </>}
      <dl className="facts">
        {pl.content_type && <><dt>Tipo</dt><dd>{pl.content_type} · dificultad {pl.difficulty} · {pl.duration_seconds} s</dd></>}
        {pl.hook && <><dt>Gancho 3 s</dt><dd>«{pl.hook}»</dd></>}
        <dt>Idea de reel</dt><dd>{pl.reel_idea || pl.brief}</dd>
        {pl.reason && <><dt>Por qué</dt><dd>{pl.reason}</dd></>}
        {pl.compatible && <><dt>Compatible con</dt><dd>{pl.compatible}</dd></>}
        {pl.copyright && <><dt>Derechos ({pl.copyright.nivel})</dt><dd>{pl.copyright.notas.join(' ')}</dd></>}
        <dt>Productos</dt><dd>Por confirmar con el inventario real (Radar no inventa productos ni precios).</dd>
      </dl>
      <details><summary>Evidencia verificable</summary><Evidence items={pl.evidence} /></details>
      {p.status === 'pending_approval' && (
        confirm
          ? <div className="confirm">
              <span>{confirm === 'approve-send' ? '¿Aprobar y enviar a Parri y Tefi? No se usa IA ni se gasta nada.' : '¿Descartar esta propuesta?'}</span>
              <button className="go" disabled={busy || blocked || !reviewer.trim()} onClick={() => act(confirm)}>Sí, confirmar</button>
              <button className="ghost" disabled={busy} onClick={() => setConfirm(null)}>Cancelar</button>
            </div>
          : <div className="actions">
              <button className="go" disabled={blocked || !reviewer.trim()} onClick={() => setConfirm('approve-send')}>Aprobar y enviar a Parri y Tefi</button>
              <button className="ghost" disabled={blocked || !reviewer.trim()} onClick={() => setConfirm('discard')}>Descartar</button>
            </div>
      )}
      {p.status === 'discarded' && <p className="muted small">Descartada por {p.discarded_by} · {when(p.discarded_at)}</p>}
      {['draft_review', 'script_approved'].includes(p.status) && <p className="muted small">Aprobada por {p.proposal_approved_by} · {when(p.proposal_approved_at)}. Revisa el guion en el panel de Tefi.</p>}
      {msg && <p className="error small" role="alert">{msg}</p>}
    </article>
  )
}

// ------------------------------------------------------------------ panel principal
function RadarMain({ office }) {
  const r = office.radar
  const [reviewer, setReviewer] = useState(readName)
  const [trends, setTrends] = useState(null)
  const [filters, setFilters] = useState({ date: '', platform: '', category: '', verified: '', historial: '' })
  const [ytKey, setYtKey] = useState('')
  const [ytLimit, setYtLimit] = useState('')
  const [showAll, setShowAll] = useState(false)
  const [runs, setRuns] = useState([])
  const [sources, setSources] = useState([])
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  const [claudeOk, setClaudeOk] = useState(false)
  const [budget, setBudget] = useState('')
  const [link, setLink] = useState({ title: '', url: '', platform: 'TikTok', category: 'humor', notes: '' })
  const [contact, setContact] = useState('')
  const lastId = r?.last_run?.id
  const running = r?.running

  useEffect(() => { saveName(reviewer) }, [reviewer])
  useEffect(() => {
    store.radarRuns().then(setRuns).catch(() => {})
    store.radarSources().then(setSources).catch(() => {})
  }, [lastId, running?.id])
  useEffect(() => {
    let active = true
    store.radarTrends(filters).then((data) => { if (active) setTrends(data) })
      .catch((e) => { if (active) setMsg(e.message) })
    return () => { active = false }
  }, [lastId, filters])
  useEffect(() => { if (r) setBudget(String(r.claude.budget_usd)) }, [r?.claude?.budget_usd])
  useEffect(() => { if (r) setContact(r.contact || '') }, [r?.contact])

  const props = office.proposals || []
  const pending = props.filter((p) => p.status === 'pending_approval')
  const others = props.filter((p) => p.status !== 'pending_approval').slice(0, 12)
  const blocked = busy || !office.connected || office.settings.paused
  const items = trends?.items || []
  const visible = showAll ? items : items.slice(0, 12)

  const doRun = async () => {
    setBusy(true); setMsg('')
    try { await store.radarRun(); setMsg('Investigación iniciada. Radar va a su consola; el avance aparece aquí en tiempo real.') } catch (e) { setMsg(e.message) } finally { setBusy(false) }
  }
  const setting = async (patch, ok) => {
    setBusy(true); setMsg('')
    try { await store.radarSettings(patch); if (ok) setMsg(ok) } catch (e) { setMsg(e.message) } finally { setBusy(false) }
  }
  const addLink = async (e) => {
    e.preventDefault(); setBusy(true); setMsg('')
    try {
      const res = await store.radarManual(link)
      setMsg(res.note); setLink({ ...link, title: '', url: '', notes: '' })
      store.radarTrends(filters).then(setTrends)
    } catch (err) { setMsg(err.message) } finally { setBusy(false) }
  }
  const review = async (t, status) => {
    try { await store.radarReviewTrend(t.id, status); store.radarTrends(filters).then(setTrends) } catch (e) { setMsg(e.message) }
  }

  if (!r) return <p>Conectando con Radar…</p>
  const state = RADAR_STATE[r.state] || RADAR_STATE.descansando
  const last = r.last_run
  return (
    <>
      <div className="who-card">
        <img src="/portraits/radar.png" alt="" />
        <div>
          <h2>Radar AI</h2>
          <p>Investigador de tendencias</p>
          <span className="pill" style={{ '--pc': state.color }} role="status">{state.label}</span>
        </div>
      </div>

      <section>
        <div className="radar-controls">
          <button className="go" onClick={doRun} disabled={blocked || !!running}>{running ? 'Investigando…' : 'Investigar ahora'}</button>
          <label className="switch">
            <input type="checkbox" checked={r.auto} disabled={blocked} onChange={(e) => setting({ auto: e.target.checked }, e.target.checked ? 'Investigación automática activada.' : 'Investigación automática desactivada.')} />
            <span>Investigación automática diaria ({r.time}, hora de Bolivia)</span>
          </label>
        </div>
        <p className="small">Próxima investigación: <b>{r.auto ? (r.next_run_local || '—') : 'desactivada'}</b></p>
        <p className="muted small">La investigación automática solo ocurre si la PC y el servidor de la oficina están encendidos. Si estaban apagados a las {r.time}, Radar hace una sola investigación de recuperación al volver a iniciarse.</p>
      </section>

      <section>
        <h3>Estado actual</h3>
        {running ? (
          <div className="run-now">
            <p><b>{running.stage_label || state.label}</b></p>
            <div className="radar-steps" role="img" aria-label={`Paso ${running.step_done} de ${running.step_total}`}>
              {Array.from({ length: running.step_total || 0 }, (_, i) => <span key={i} className={i < running.step_done ? 'on' : i === running.step_done ? 'cur' : ''} />)}
            </div>
            <p className="small">Paso {running.step_done} de {running.step_total} completados · iniciada {when(running.started_at)} · {RUN_KIND[running.kind]}</p>
          </div>
        ) : last ? (
          <div className="run-last">
            <p>Última investigación: <b>{RUN_STATUS[last.status]}</b> · {RUN_KIND[last.kind]} · {when(last.started_at)}</p>
            <p className="small">{last.sources_ok} fuentes OK · {last.sources_failed} fallaron · {last.sources_unavailable} no disponibles · {last.trends_found} hallazgos ({last.trends_new} nuevos hoy, {last.trends_sensitive} sensibles excluidos) · {last.proposals_created} propuestas nuevas · costo {usd(last.cost_usd)}</p>
            {last.error && <p className="error small">{last.error}</p>}
            {last.notes?.length > 0 && <details><summary>Notas del informe ({last.notes.length})</summary><ul className="small">{last.notes.map((n, i) => <li key={i}>{n}</li>)}</ul></details>}
          </div>
        ) : <p className="muted">Todavía no hay investigaciones. Pulsa «Investigar ahora» para la primera.</p>}
      </section>

      <section>
        <h3>Propuestas recomendadas {pending.length > 0 && <small>({pending.length} pendientes)</small>}</h3>
        <label className="reviewer">Tu nombre (queda registrado en cada aprobación)
          <input value={reviewer} maxLength={100} onChange={(e) => setReviewer(e.target.value)} placeholder="Ej.: Jorge" />
        </label>
        <p className="muted small">La puntuación es una estimación interna de Radar (relevancia comercial, actualidad, facilidad y evidencia): no mide ni garantiza viralidad. Aprobar no gasta créditos ni llama a ninguna IA.</p>
        {pending.length === 0 && <p className="muted">No hay propuestas pendientes.</p>}
        {pending.map((p) => <ProposalCard key={p.id + p.revision} p={p} reviewer={reviewer} blocked={blocked} onDone={setMsg} />)}
        {others.length > 0 && (
          <details>
            <summary>Propuestas aprobadas y descartadas ({others.length})</summary>
            {others.map((p) => <ProposalCard key={p.id + p.revision} p={p} reviewer={reviewer} blocked={blocked} />)}
          </details>
        )}
      </section>

      <section>
        <h3>Tendencias {trends?.date ? `del ${trends.date.split('-').reverse().join('/')}` : ''}</h3>
        <div className="filters">
          <select value={filters.date} onChange={(e) => setFilters({ ...filters, date: e.target.value })} aria-label="Fecha">
            <option value="">Último día</option>
            {(trends?.dates || []).map((d) => <option key={d} value={d}>{d.split('-').reverse().join('/')}</option>)}
          </select>
          <select value={filters.platform} onChange={(e) => setFilters({ ...filters, platform: e.target.value })} aria-label="Plataforma">
            <option value="">Todas las plataformas</option>
            {PLATFORMS.map((p) => <option key={p}>{p}</option>)}
          </select>
          <select value={filters.category} onChange={(e) => setFilters({ ...filters, category: e.target.value })} aria-label="Categoría">
            <option value="">Todas las categorías</option>
            {Object.entries(trends?.categories || {}).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </div>
        <label className="switch"><input type="checkbox" checked={!!filters.verified} onChange={(e) => setFilters({ ...filters, verified: e.target.checked ? '1' : '' })} /> <span>Solo tendencias verificadas (2 fuentes o 2 días en una lista oficial)</span></label>
        <label className="switch"><input type="checkbox" checked={!!filters.historial} onChange={(e) => setFilters({ ...filters, historial: e.target.checked ? '1' : '' })} /> <span>Incluir hallazgos de corridas anteriores</span></label>
        <p className="muted small">{trends?.note}</p>
        {items.length === 0 ? <p className="muted">Sin hallazgos para estos filtros.</p> : (
          <ul className="trends">
            {visible.map((t) => (
              <li key={t.id} className={t.review_status === 'descartada' ? 'dim' : ''}>
                <div className="t-head">
                  {t.url ? <a href={t.url} target="_blank" rel="noopener noreferrer nofollow"><b>{t.title}</b></a> : <b>{t.title}</b>}
                  <span className="score">{t.score ?? '—'}</span>
                </div>
                <div className="small">
                  <span className={`tag ${t.verified ? 'verified' : ''}`}>{t.verified ? 'Tendencia verificada' : (t.signal || t.platform)}</span>
                </div>
                <div className="small">
                  {t.platform}{t.also_in?.length ? ` + ${t.also_in.join(', ')}` : ''}{t.channel ? ` · ${t.channel}` : ''}{t.query ? ` · búsqueda «${t.query}»` : ''} · {trends.categories[t.category] || t.category} · {t.region} · confianza {t.confidence}
                  {t.is_new ? ' · nuevo hoy' : ` · visto ${t.seen_days} días`}
                  {t.current_run === false && ' · corrida anterior'}
                  {t.language_ok === 0 && ' · español sin confirmar'}
                  {t.query_category && t.commercial_hits?.length === 0 && ' · relevancia comercial sin confirmar'}
                  {t.sensitive?.length > 0 && <b className="warn"> · tema sensible: no se propone</b>}
                </div>
                <div className="small">Datos reales: <Metrics metrics={t.metrics} />{t.published_at ? ` · publicado ${when(t.published_at)}` : ''} · consultado {when(t.fetched_at)}</div>
                {t.description && <div className="small muted">{t.description}</div>}
                <div className="review">
                  {['sin_revisar', 'revisada', 'descartada'].map((s) => (
                    <button key={s} className={t.review_status === s ? 'on' : ''} onClick={() => review(t, s)}>{s.replace('_', ' ')}</button>
                  ))}
                </div>
              </li>
            ))}
          </ul>
        )}
        {items.length > 12 && <button className="ghost" onClick={() => setShowAll(!showAll)}>{showAll ? 'Ver menos' : `Ver los ${items.length}`}</button>}
      </section>

      <section>
        <details>
          <summary>Registrar un enlace manual (TikTok, Instagram…)</summary>
          <p className="muted small">TikTok e Instagram no ofrecen un acceso automático autorizado a tendencias. Pega aquí lo que veas: Radar lo guarda y lo considera en la próxima investigación, sin abrir ni descargar el enlace.</p>
          <form className="manual" onSubmit={addLink}>
            <input required minLength={3} maxLength={120} placeholder="Título o descripción corta" value={link.title} onChange={(e) => setLink({ ...link, title: e.target.value })} />
            <input required type="url" maxLength={500} placeholder="https://…" value={link.url} onChange={(e) => setLink({ ...link, url: e.target.value })} />
            <div className="row">
              <select value={link.platform} onChange={(e) => setLink({ ...link, platform: e.target.value })}>
                {['TikTok', 'Instagram', 'YouTube Shorts', 'Facebook', 'Otro'].map((p) => <option key={p}>{p}</option>)}
              </select>
              <select value={link.category} onChange={(e) => setLink({ ...link, category: e.target.value })}>
                {Object.entries(trends?.categories || {}).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </select>
            </div>
            <input maxLength={300} placeholder="Notas (opcional)" value={link.notes} onChange={(e) => setLink({ ...link, notes: e.target.value })} />
            <button className="go" disabled={busy || !office.connected}>Guardar enlace</button>
          </form>
        </details>
      </section>

      <section>
        <details>
          <summary>Fuentes verificables ({sources.filter((s) => s.available).length} de {sources.length} disponibles)</summary>
          <form className="manual" onSubmit={(e) => { e.preventDefault(); setting({ contact: contact.trim() }, contact.trim() ? 'Contacto guardado: Wikipedia queda disponible desde la próxima investigación.' : 'Contacto borrado.').then(() => store.radarSources().then(setSources)) }}>
            <label className="reviewer">Contacto para Wikimedia (tu correo o tu web)
              <input maxLength={120} value={contact} onChange={(e) => setContact(e.target.value)} placeholder="nombre@correo.com o https://tuweb" />
            </label>
            <p className="muted small">La política de Wikimedia exige un contacto en cada consulta automática; sin él responde «403». Solo se envía a Wikimedia y se guarda en tu base local.</p>
            <button className="ghost" disabled={busy || !office.connected || contact.trim() === (r.contact || '')}>Guardar contacto</button>
          </form>
          <div className="yt-box">
            <b>YouTube Data API v3</b> <span className={`tag ${r.youtube?.configured ? 'ok' : ''}`}>{r.youtube?.configured ? 'Clave configurada' : 'Sin clave'}</span>
            <p className="small">Cuota usada hoy: <b>{r.youtube?.units_today ?? 0}</b> de {r.youtube?.daily_limit} unidades (límite propio) · cuota gratuita de Google: {r.youtube?.free_quota?.toLocaleString('es-BO')} diarias · cada investigación usa ≈ {r.youtube?.per_run_units} unidades y repetirla el mismo día no gasta más. Se renueva a {r.youtube?.resets}.</p>
            <label className="budget">Límite diario propio (unidades)
              <input type="number" min="0" max="9000" step="50" value={ytLimit === '' ? (r.youtube?.daily_limit ?? '') : ytLimit} onChange={(e) => setYtLimit(e.target.value)} />
              <button className="ghost" disabled={blocked || ytLimit === '' || Number(ytLimit) === r.youtube?.daily_limit} onClick={() => setting({ yt_daily_units: Number(ytLimit) }, 'Límite de YouTube guardado.').then(() => setYtLimit(''))}>Guardar</button>
            </label>
            {isLocal ? (
              <form className="manual" onSubmit={async (e) => {
                e.preventDefault(); setBusy(true); setMsg('')
                try { const res = await store.api('/api/radar/youtube-key', 'POST', { key: ytKey.trim() }); setYtKey(''); setMsg(res.note); store.radarSources().then(setSources) } catch (err) { setMsg(err.message) } finally { setBusy(false) }
              }}>
                <input type="password" autoComplete="off" spellCheck={false} maxLength={60} value={ytKey} onChange={(e) => setYtKey(e.target.value)}
                  placeholder={r.youtube?.configured ? 'Pega una clave nueva solo si quieres reemplazarla' : 'Pega aquí la clave de API de YouTube'} aria-label="Clave de API de YouTube" />
                <button className="ghost" disabled={busy || ytKey.trim().length < 30}>Probar y guardar clave</button>
                <p className="muted small">Se prueba con 1 unidad de cuota y se guarda solo en el archivo .env de esta PC. Nunca se muestra ni se envía al navegador.</p>
              </form>
            ) : <p className="muted small">La clave solo se puede guardar desde la PC del servidor (http://127.0.0.1:8000).</p>}
          </div>
          <ul className="sources">
            {sources.map((s) => (
              <li key={s.id} className={s.available ? '' : 'dim'}>
                <b>{s.name}</b> <span className={`tag ${s.last_status || ''}`}>{s.available ? (SRC_STATUS[s.last_status] || 'sin consultar') : 'No disponible'}</span>
                <div className="small">{s.available ? (s.last_checked_at ? `Última consulta ${when(s.last_checked_at)} · ${s.last_items ?? 0} datos` : 'Aún no consultada') : s.availability}</div>
                {s.last_error && s.available && <div className="small error">{s.last_error}</div>}
                <div className="small muted">{s.terms} {s.docs_url && <a href={s.docs_url} target="_blank" rel="noopener noreferrer">Documentación</a>}</div>
              </li>
            ))}
          </ul>
        </details>
      </section>

      <section>
        <details>
          <summary>Historial de investigaciones ({runs.length})</summary>
          <table className="runs">
            <thead><tr><th>Inicio</th><th>Tipo</th><th>Estado</th><th>Fuentes</th><th>Hallazgos</th><th>Propuestas</th><th>Costo</th></tr></thead>
            <tbody>
              {runs.map((x) => (
                <tr key={x.id} title={(x.notes || []).join('\n')}>
                  <td>{when(x.started_at)}</td><td>{RUN_KIND[x.kind]}{x.attempt > 1 ? ` #${x.attempt}` : ''}</td>
                  <td className={`s-${x.status}`}>{RUN_STATUS[x.status]}</td>
                  <td>{x.sources_ok}✓ {x.sources_failed ? `${x.sources_failed}✗` : ''}</td>
                  <td>{x.trends_found}</td><td>{x.proposals_created}</td><td>{usd(x.cost_usd)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      </section>

      <section>
        <details>
          <summary>Consumo de tokens y presupuesto</summary>
          <p className="small">Hoy: <b>{usd(r.claude.spent_today_usd)}</b> de {usd(r.claude.budget_usd)} · {r.claude.tokens_today.input.toLocaleString('es-BO')} tokens de entrada, {r.claude.tokens_today.output.toLocaleString('es-BO')} de salida. Total histórico de Radar: {usd(r.claude.spent_total_usd)}.</p>
          <p className="muted small">La investigación básica no usa Claude (costo US$ 0). Si lo activas, Radar hace como máximo una llamada por investigación con {r.claude.model} (US$ {r.claude.pricing.input_usd_per_mtok} / {r.claude.pricing.output_usd_per_mtok} por millón de tokens) solo para redactar las propuestas ya elegidas, y se detiene al agotar el presupuesto diario. Nunca usa generadores de audio, imagen o video.</p>
          {r.claude.enabled ? (
            <button className="ghost" disabled={blocked} onClick={() => setting({ claude_enabled: false }, 'Claude desactivado para Radar.')}>Desactivar análisis con Claude</button>
          ) : (
            <div className="claude-auth">
              <label><input type="checkbox" checked={claudeOk} onChange={(e) => setClaudeOk(e.target.checked)} /> Autorizo que Radar use Claude (tiene costo) dentro del presupuesto diario.</label>
              <button className="go" disabled={blocked || !claudeOk || !r.claude.key_configured} onClick={() => setting({ claude_enabled: true, authorize_spend: true }, 'Claude activado para Radar.')}>Activar análisis con Claude</button>
              {!r.claude.key_configured && <p className="muted small">Falta ANTHROPIC_API_KEY en .env.</p>}
            </div>
          )}
          <label className="budget">Presupuesto diario (US$)
            <input type="number" min="0" max="5" step="0.01" value={budget} onChange={(e) => setBudget(e.target.value)} />
            <button className="ghost" disabled={blocked || budget === '' || Number(budget) === r.claude.budget_usd} onClick={() => setting({ budget_usd: Number(budget) }, 'Presupuesto guardado.')}>Guardar</button>
          </label>
        </details>
      </section>
      {office.settings.paused && <p className="warn">Oficina en pausa: reanuda para investigar o aprobar.</p>}
      {msg && <p role="status" className="msg">{msg}</p>}
    </>
  )
}

// ------------------------------------------------------------------ bandeja en Parri y Tefi
const TASK_STATUS = {
  recibida: 'Recibida', lista_para_produccion: 'Lista para producción', borrador_en_revision: 'Borrador en revisión',
  escribiendo_con_claude: 'Escribiendo con Claude', guion_aprobado: 'Guion aprobado',
}

function TefiDraft({ task, proposal, office }) {
  const [draft, setDraft] = useState(proposal.draft || '')
  const [reviewer, setReviewer] = useState(readName)
  const [confirmed, setConfirmed] = useState(false)
  const [authClaude, setAuthClaude] = useState(false)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')
  useEffect(() => { setDraft(proposal.draft || ''); setConfirmed(false) }, [proposal.id, proposal.revision])
  const job = office.jobs.find((j) => j.id === task.job_id)
  const blocked = busy || !office.connected || office.settings.paused
  const act = async (action, body, ok) => {
    setBusy(true); setMsg('')
    try { await store.radarAction(proposal.id, action, body); setMsg(ok) } catch (e) { setMsg(e.message) } finally { setBusy(false) }
  }
  if (proposal.status === 'script_approved') {
    return (
      <>
        <p className="small">Guion aprobado por {proposal.script_approved_by}. Está en el historial de Tefi: desde el panel de Voz puedes elegirlo como guion (requiere la palabra de activación y consume créditos de Voznelya), y Nico puede usar esa locución en un reel. Nada se envía solo.</p>
        <pre className="result">{proposal.draft}</pre>
      </>
    )
  }
  return (
    <>
      <label>Guion · borrador local (completa los campos entre corchetes con datos reales)
        <textarea className="radar-draft" value={draft} maxLength={15000} onChange={(e) => setDraft(e.target.value)} disabled={blocked} />
      </label>
      {job?.status === 'done' && job.agent === 'tefi' && job.result && (
        <p className="small">Tefi (Claude) terminó una versión · costo {usd(job.cost_usd)}. <button className="ghost" onClick={() => setDraft(job.result)}>Usar como borrador</button></p>
      )}
      {job && ['queued', 'working'].includes(job.status) && <p className="small">Tefi está escribiendo con Claude: {job.stage || 'en curso'}…</p>}
      <div className="actions">
        <button disabled={blocked || draft === proposal.draft || draft.trim().length < 20} onClick={() => act('draft', { draft, revision: proposal.revision }, 'Guion guardado. Sin consumo de API.')}>Guardar cambios</button>
      </div>
      <label>Tu nombre<input value={reviewer} maxLength={100} onChange={(e) => { setReviewer(e.target.value); saveName(e.target.value) }} /></label>
      <label><input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} /> Revisé el guion, el inventario, los precios y los permisos del material.</label>
      <button className="go" disabled={blocked || !confirmed || !reviewer.trim() || draft !== proposal.draft || /[[\]]/.test(draft)}
        onClick={() => act('approve-script', { approved: true, reviewer, revision: proposal.revision }, 'Guion aprobado. No se generó audio ni video.')}>Aprobar guion · sin API</button>
      <details>
        <summary>Pedir a Tefi que lo escriba con Claude (tiene costo)</summary>
        <label><input type="checkbox" checked={authClaude} onChange={(e) => setAuthClaude(e.target.checked)} /> Autorizo una llamada a Claude con el modelo configurado para Tefi. El costo real aparecerá en su historial.</label>
        <button disabled={blocked || !authClaude || !reviewer.trim() || (job && ['queued', 'working'].includes(job.status))}
          onClick={() => act('tefi-claude', { authorized: true, reviewer, revision: proposal.revision }, 'Tefi está escribiendo con Claude.')}>Escribir con Claude</button>
      </details>
      {msg && <p role="status" className="msg">{msg}</p>}
    </>
  )
}

function Inbox({ office, agentId }) {
  const tasks = (office.radarTasks || []).filter((t) => t.agent === agentId)
  const byId = useMemo(() => Object.fromEntries((office.proposals || []).map((p) => [p.id, p])), [office.proposals])
  useEffect(() => { store.loadRadarTasks() }, [])
  return (
    <section className="radar-workflow">
      <h3>Tareas de Radar AI {tasks.length > 0 && <small>({tasks.length})</small>}</h3>
      {tasks.length === 0 && <p className="muted small">Cuando apruebes una propuesta en el panel de Radar, aparecerá aquí.</p>}
      {tasks.map((t) => {
        const p = byId[t.proposal_id]
        const pl = t.payload
        return (
          <details key={t.id} className="task" open={tasks[0].id === t.id}>
            <summary><b>{t.title}</b> <span className="tag">{TASK_STATUS[t.status] || t.status}</span></summary>
            {agentId === 'parri' ? (
              <dl className="facts">
                <dt>Objetivo</dt><dd>{pl.objective}</dd>
                <dt>Descripción</dt><dd>{pl.description}</dd>
                <dt>Motivo</dt><dd>{pl.reason}</dd>
                <dt>Productos sugeridos</dt><dd>{pl.suggested_products?.length ? pl.suggested_products.join(', ') : pl.products_note}</dd>
                {pl.compatible && <><dt>Compatible con</dt><dd>{pl.compatible}</dd></>}
                <dt>Evidencia</dt><dd><Evidence items={pl.evidence} /></dd>
                {!pl.trend_verified && <dd className="warn small">Sin evidencia verificada de tendencia.</dd>}
              </dl>
            ) : p ? <TefiDraft task={t} proposal={p} office={office} /> : <p className="muted">Propuesta no disponible.</p>}
          </details>
        )
      })}
    </section>
  )
}

export default function RadarPanel({ office, agentId = 'radar', embedded = false }) {
  if (embedded) return <Inbox office={office} agentId={agentId} />
  return <aside className="panel radar-panel" style={{ '--c': '#3fc1a5' }}><RadarMain office={office} /></aside>
}
