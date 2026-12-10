import RadarPanel from './RadarPanel.jsx'
import { useEffect, useState } from 'react'
import { AGENT_BY_ID, STATUS_LABEL } from '../config.js'
import { bus, store } from '../store.js'
import NicoStudio, { queueNicoDraft } from './NicoStudio.jsx'
import GuionesTefi from './GuionesTefi.jsx'

const fmtDate = (iso) => (iso ? new Date(iso).toLocaleString('es-BO', { dateStyle: 'short', timeStyle: 'short' }) : '')
const seconds = (a, b) => (a && b ? Math.max(0, (new Date(b) - new Date(a)) / 1000).toFixed(1) + ' s' : null)
const short = (s, n = 60) => (s && s.length > n ? s.slice(0, n - 1) + '…' : s || '')

// Borrador para Voz creado desde un resultado de Tefi (sobrevive al cambio de agente)
let pendingVozDraft = null

export default function AgentPanel({ agentId, office }) {
  const cfg = AGENT_BY_ID[agentId]
  const st = office.agentStates[agentId]
  const voice = office.settings.voice || {}
  const wake = voice.wake_word || 'p1p1'
  const isVoz = agentId === 'voz'
  const [history, setHistory] = useState([])
  const [jobId, setJobId] = useState(null)
  const [task, setTask] = useState('')
  const [feedback, setFeedback] = useState('')
  const [sending, setSending] = useState(false)
  const [copied, setCopied] = useState(false)
  // Solo Voz
  const [scripts, setScripts] = useState([])
  const [sourceId, setSourceId] = useState('')
  const [voices, setVoices] = useState([])
  const [voiceId, setVoiceId] = useState('')

  // Historial del agente: se recarga al cambiar de agente y con cada cambio real de estado de sus trabajos
  useEffect(() => {
    let alive = true
    const load = () => store.agentJobs(agentId).then((h) => alive && setHistory(h)).catch(() => {})
    setJobId(null); setFeedback(''); setTask(''); setSourceId(''); load()
    if (agentId === 'voz' && pendingVozDraft) {
      setSourceId(pendingVozDraft.sourceJobId)
      setTask(`${wake} `)
      setFeedback('Guion de Tefi AI cargado. Revisa y envía para activar a Voz.')
      pendingVozDraft = null
    }
    const off = bus.on('job-event', ({ event, job }) => { if (job.agent === agentId && event !== 'progress') load() })
    return () => { alive = false; off() }
  }, [agentId])

  // Seleccionar automáticamente el trabajo recién terminado de este agente
  useEffect(() => bus.on('job-event', ({ event, job }) => {
    if (job.agent === agentId && (event === 'done' || event === 'error')) setJobId(job.id)
  }), [agentId])

  // Voz: guiones terminados de Tefi y voces de Voznelya
  useEffect(() => {
    if (!isVoz) return
    let alive = true
    const loadScripts = () => store.agentJobs('tefi')
      .then((h) => alive && setScripts(h.filter((j) => j.status === 'done' && j.result))).catch(() => {})
    loadScripts()
    if (voice.configured) {
      store.vozVoices().then((v) => alive && setVoices(v)).catch(() => {})
    }
    const off = bus.on('job-event', ({ event, job }) => { if (job.agent === 'tefi' && event === 'done') loadScripts() })
    return () => { alive = false; off() }
  }, [isVoz, voice.configured])

  useEffect(() => { if (isVoz && !voiceId && voice.default_voice_id) setVoiceId(voice.default_voice_id) }, [isVoz, voice.default_voice_id])

  const job = office.jobs.find((j) => j.id === jobId) || history.find((j) => j.id === jobId)
  const status = !st.enabled ? 'pending' : st.status
  const blockReason = !st.enabled ? cfg.pending
    : isVoz && !voice.configured ? 'Configura VOZNELYA_API_KEY en .env y reinicia el servidor.'
    : office.settings.paused ? 'La oficina está en pausa.'
    : !office.connected ? 'Sin conexión con el servidor.' : ''

  const send = async (e) => {
    e.preventDefault()
    if (task.trim().length < 3 && !(isVoz && sourceId)) { setFeedback('Escribe una tarea de al menos 3 caracteres.'); return }
    setSending(true); setFeedback('Enviando…')
    try {
      const extra = isVoz ? { source_job_id: sourceId || null, voice_id: voiceId || null } : {}
      const r = await store.createJob(agentId, task.trim(), extra)
      setTask(''); setJobId(r.id); setSourceId('')
      setFeedback(isVoz ? 'Voz activada. Mira a Voz ir a su escritorio.' : `Tarea aceptada. Mira a ${cfg.name} ir a su escritorio.`)
    } catch (err) {
      setFeedback(err.message)
      if (isVoz) bus.emit('say', { agent: 'voz', text: err.message, ms: 4500 })
    } finally { setSending(false) }
  }

  const copy = async () => {
    try { await navigator.clipboard.writeText(job.result); setCopied(true); setTimeout(() => setCopied(false), 1500) } catch { /* sin permiso */ }
  }

  const sendToVoz = () => {
    pendingVozDraft = { sourceJobId: job.id }
    bus.emit('select', 'voz')
  }

  const sendToNico = (draft) => {
    queueNicoDraft(draft)
    bus.emit('select', 'nico')
  }
  const progressSource = agentId === 'nico' ? 'avance real de FFmpeg' : 'informado por Voznelya'

  const voiceName = (id) => voices.find((v) => v.voice_id === id)?.name?.split(' - ')[0] || id

  return (
    <aside className="panel" style={{ '--c': cfg.color }}>
      <div className="who-card">
        <img src={`/portraits/${agentId}.png`} alt="" />
        <div>
          <h2>{cfg.name}</h2>
          <p>{cfg.role}</p>
          <span className={`pill st-${status}`}>{STATUS_LABEL[status]}</span>
        </div>
      </div>

      {agentId === 'tefi' && (
        <section>
          <h3>Guiones para grabar</h3>
          <GuionesTefi blockReason={blockReason} office={office} />
        </section>
      )}
      {['parri', 'tefi'].includes(agentId) && <RadarPanel office={office} agentId={agentId} embedded />}
      <section>
        <h3>Ahora</h3>
        {st.job ? (
          <div className="now">
            <small>
              {st.job.stage
                ? `${st.job.stage}${Number.isFinite(st.job.progress) ? ` · ${st.job.progress}% (${progressSource})` : ''}`
                : st.job.status === 'working' ? 'Claude está procesando (sin porcentaje: la API no lo informa)' : 'En cola'}
            </small>
            <p>{st.job.narration_text || st.job.task}</p>
            {st.activeCount > 1 && <small>+{st.activeCount - 1} trabajo(s) más en cola</small>}
          </div>
        ) : <p className="muted">{st.enabled ? 'Sin tareas en curso. Descansando.' : cfg.pending}</p>}
      </section>

      {agentId === 'nico' ? (
        <section>
          <h3>Editor de reels</h3>
          <NicoStudio blockReason={blockReason} onCreated={(id) => setJobId(id)} />
        </section>
      ) : (
      <section>
        <h3>{isVoz ? 'Activar a Voz' : 'Asignar tarea'}</h3>
        {isVoz && (
          <p className="wake">
            Voz solo genera audio si el mensaje empieza con <code>{wake}</code>. Escribe <code>{wake}</code> + el texto a locutar,
            o elige un guion de Tefi AI (Claude extrae solo la voz en off, sin inventar texto).
          </p>
        )}
        <form onSubmit={send}>
          {isVoz && (
            <div className="row2">
              <label>
                <small>Texto a locutar</small>
                <select value={sourceId} onChange={(e) => setSourceId(e.target.value)} disabled={!!blockReason || sending}>
                  <option value="">Lo que escribo después de {wake}</option>
                  {scripts.map((s) => <option key={s.id} value={s.id}>Guion de Tefi · {short(s.task, 40)}</option>)}
                </select>
              </label>
              <label>
                <small>Voz (Voznelya)</small>
                <select value={voiceId} onChange={(e) => setVoiceId(e.target.value)} disabled={!!blockReason || sending || !voices.length}>
                  {!voices.length && <option value={voiceId}>{voiceId ? 'Voz predeterminada' : 'Cargando…'}</option>}
                  {voices.map((v) => <option key={v.voice_id} value={v.voice_id}>{v.name}</option>)}
                </select>
              </label>
            </div>
          )}
          <textarea value={task} onChange={(e) => setTask(e.target.value)} disabled={!!blockReason || sending} maxLength={10000}
            placeholder={blockReason || (isVoz ? `${wake} Hola, bienvenidos a El Parralito, talento que da frutos.`
              : agentId === 'tefi' ? 'Ej.: guion de 30 s para presentar una marca de velas artesanales' : `¿Qué necesitas de ${cfg.name}?`)} />
          <button disabled={!!blockReason || sending}>{isVoz ? 'Generar audio' : `Enviar a ${cfg.name}`}</button>
        </form>
        {feedback && <p className="feedback" role="status">{feedback}</p>}
      </section>
      )}

      <section>
        <h3>{agentId === 'nico' ? 'Proyectos y videos' : 'Historial'}</h3>
        <div className="history">
          {history.length ? history.map((j) => (
            <button key={j.id} className={`job ${j.id === jobId ? 'sel' : ''}`} onClick={() => setJobId(j.id)}>
              <span className={`dot st-${j.status}`} />
              {j.poster_path ? <img className="poster" src={`/api/jobs/${j.id}/poster`} alt="" /> : null}
              <span className="txt">{j.audio_path ? '♪ ' : j.video_path ? '▶ ' : ''}{j.narration_text || j.task}</span>
              <small>{fmtDate(j.created_at)}</small>
            </button>
          )) : <p className="muted">Aún no hay trabajos de {cfg.name}.</p>}
        </div>
      </section>

      {job && (
        <section>
          <h3>Resultado</h3>
          <div className="meta">
            <span className={`pill st-${job.status}`}>{STATUS_LABEL[job.status] || job.status}</span>
            {job.input_tokens != null && <span>{job.input_tokens + job.output_tokens} tokens</span>}
            {job.cost_usd != null && <span>US$ {job.cost_usd.toFixed(4)}</span>}
            {job.credits_used != null && <span>{job.credits_used} créditos Voznelya</span>}
            {job.voice_id && <span>Voz: {voiceName(job.voice_id)}</span>}
            {job.output_duration != null && <span>{job.output_duration.toFixed(1)} s · 1080×1920</span>}
            {job.render_seconds != null && <span>render {job.render_seconds} s</span>}
            {job.render_seconds == null && seconds(job.started_at, job.finished_at) && <span>{seconds(job.started_at, job.finished_at)}</span>}
          </div>
          {job.video_path && job.status === 'done' && (
            <div className="audio videobox">
              <video controls playsInline preload="metadata" poster={job.poster_path ? `/api/jobs/${job.id}/poster` : undefined} src={`/api/jobs/${job.id}/video`} />
              <a className="ghost" href={`/api/jobs/${job.id}/video?download=true`}>Descargar MP4</a>
              <small>Guardado en <code>{job.video_path}</code></small>
            </div>
          )}
          {job.audio_path && job.status === 'done' && (
            <div className="audio">
              <audio controls preload="metadata" src={`/api/jobs/${job.id}/audio`} />
              <a className="ghost" href={`/api/jobs/${job.id}/audio?download=true`}>Descargar MP3</a>
              <small>Guardado en <code>{job.audio_path}</code> para que Nico lo use en la edición.</small>
            </div>
          )}
          <pre className="result">{job.result || (job.status === 'working' ? (job.stage || 'Procesando…') : 'En cola…')}</pre>
          {job.status === 'done' && <button className="ghost" onClick={copy}>{copied ? 'Copiado' : isVoz ? 'Copiar texto locutado' : 'Copiar resultado'}</button>}
          {job.status === 'done' && agentId === 'tefi' && (
            <div className="send-row">
              <button className="ghost to-voz" onClick={sendToVoz}>Enviar este guion a Voz</button>
              <button className="ghost to-voz" onClick={() => sendToNico({ scriptJobId: job.id })}>Enviar guion a Nico</button>
            </div>
          )}
          {job.status === 'done' && isVoz && job.audio_path && (
            <button className="ghost to-voz" onClick={() => sendToNico({ narrationJobId: job.id })}>Enviar narración a Nico</button>
          )}
        </section>
      )}
    </aside>
  )
}
