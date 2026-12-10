import { useEffect, useRef, useState } from 'react'
import { bus, store } from '../store.js'
import { xhrUpload } from '../upload.js'

// Guiones para grabar: Tefi escribe (Claude) → subes un clip por toma → Voz narra (p1p1) → Nico edita.
// Todo lo que se ve sale del backend: estados, tomas, avance de Voznelya y de FFmpeg.

const ESTADO = {
  por_grabar: ['Por grabar', 'pending'], listo: ['Listo para producir', 'queued'],
  produciendo: ['Produciendo', 'working'], terminado: ['Reel listo', 'done'], error: ['Error', 'error'],
}
const IDEAS = [
  ['Navidad', 'Navidad en El Parralito: regalos por presupuesto, un regalo para cada persona de la lista, amigo secreto, envolvemos por 2 Bs y regalos de último minuto.'],
  ['Amigo secreto', 'Ideas de regalos para amigo secreto con productos de las marcas de la tienda.'],
  ['Último minuto', 'Regalos de último minuto: eliges, te lo envolvemos y sales listo.'],
]
const draft = { pedido: '', cantidad: 5, duracion: 30, open: null }
const fmtDate = (iso) => (iso ? new Date(iso).toLocaleDateString('es-BO', { day: 'numeric', month: 'short' }) : '')

export default function GuionesTefi({ blockReason, office }) {
  const [list, setList] = useState([])
  const [form, setForm] = useState({ ...draft })
  const setF = (p) => setForm((f) => { const n = { ...f, ...p }; Object.assign(draft, n); return n })
  const [msg, setMsg] = useState('')
  const [sending, setSending] = useState(false)
  const [ctx, setCtx] = useState(null)
  const [ctxMsg, setCtxMsg] = useState('')

  const load = () => store.api('/api/guiones').then(setList).catch(() => {})
  useEffect(() => {
    load()
    const offG = bus.on('guion', (g) => setList((l) => (l.some((x) => x.id === g.id) ? l.map((x) => (x.id === g.id ? g : x)) : [g, ...l])))
    const offJ = bus.on('job-event', ({ event, job }) => {
      if (job.agent === 'tefi' && (event === 'done' || event === 'error') && job.task?.startsWith('Guiones para grabar')) {
        load()
        setMsg(event === 'done' ? 'Tefi terminó: abre cada guion, graba las tomas y súbelas.' : job.result)
      }
    })
    return () => { offG(); offJ() }
  }, [])

  const tefiBusy = office.jobs.some((j) => j.agent === 'tefi' && ['queued', 'working'].includes(j.status) && j.task?.startsWith('Guiones para grabar'))

  const escribir = async (e) => {
    e.preventDefault()
    if (form.pedido.trim().length < 5) { setMsg('Cuéntale a Tefi qué quieres grabar (al menos 5 letras).'); return }
    setSending(true); setMsg('Enviando a Tefi…')
    try {
      await store.api('/api/guiones/escribir', 'POST', { pedido: form.pedido.trim(), cantidad: form.cantidad, duracion: form.duracion })
      setMsg('Tefi va a su escritorio a escribir con Claude. El costo real queda en el historial.')
    } catch (err) {
      setMsg(err.message); bus.emit('say', { agent: 'tefi', text: err.message, ms: 4500 })
    } finally { setSending(false) }
  }

  const openCtx = async (ev) => {
    if (!ev.currentTarget.open || ctx !== null) return
    try { setCtx((await store.api('/api/guiones/contexto')).texto) } catch (err) { setCtxMsg(err.message) }
  }
  const saveCtx = async () => {
    try { setCtx((await store.api('/api/guiones/contexto', 'PUT', { texto: ctx })).texto); setCtxMsg('Guardado. Tefi lo usará en los próximos guiones.') } catch (err) { setCtxMsg(err.message) }
  }

  return (
    <div className="guiones">
      <p className="tiny">Tefi escribe qué grabar. Tú subes un clip por toma (desde la PC o el celular) y un botón hace la voz y el reel.</p>
      <form onSubmit={escribir}>
        <div className="ideas">
          {IDEAS.map(([label, text]) => (
            <button type="button" key={label} className={form.pedido === text ? 'on' : ''} onClick={() => setF({ pedido: text })}>{label}</button>
          ))}
        </div>
        <textarea value={form.pedido} onChange={(e) => setF({ pedido: e.target.value })} maxLength={2000} disabled={!!blockReason || sending}
          placeholder={blockReason || '¿Qué quieres grabar? Ej.: Navidad: regalos por presupuesto y amigo secreto'} />
        <div className="row2">
          <label><small>Guiones</small>
            <select value={form.cantidad} onChange={(e) => setF({ cantidad: Number(e.target.value) })}>
              {[1, 2, 3, 4, 5, 6, 7].map((n) => <option key={n} value={n}>{n}</option>)}
            </select>
          </label>
          <label><small>Duración de cada reel</small>
            <select value={form.duracion} onChange={(e) => setF({ duracion: Number(e.target.value) })}>
              {[15, 30, 60].map((d) => <option key={d} value={d}>{d} segundos</option>)}
            </select>
          </label>
        </div>
        <button disabled={!!blockReason || sending || tefiBusy}>{tefiBusy ? 'Tefi está escribiendo…' : 'Escribir guiones con Tefi'}</button>
      </form>
      {msg && <p className="feedback" role="status">{msg}</p>}

      <details className="ctx" onToggle={openCtx}>
        <summary>Datos de la tienda que usa Tefi</summary>
        {ctx === null ? <p className="muted">Cargando…</p> : (
          <>
            <textarea className="ctx-text" value={ctx} onChange={(e) => setCtx(e.target.value)} maxLength={12000} />
            <button type="button" className="ghost" onClick={saveCtx}>Guardar datos</button>
          </>
        )}
        {ctxMsg && <p className="tiny">{ctxMsg}</p>}
      </details>

      {list.length ? (
        <ol className="g-list">
          {list.map((g) => (
            <GuionCard key={g.id} g={g} office={office} blockReason={blockReason}
              open={form.open === g.id} onToggle={() => setF({ open: form.open === g.id ? null : g.id })} />
          ))}
        </ol>
      ) : <p className="muted">Aún no hay guiones para grabar.</p>}
    </div>
  )
}

function GuionCard({ g, office, blockReason, open, onToggle }) {
  const [label, tone] = ESTADO[g.estado] || [g.estado, 'pending']
  const hechas = g.tomas.filter((t) => t.asset).length
  return (
    <li className={`g-card ${open ? 'open' : ''}`}>
      <button className="g-head" onClick={onToggle} aria-expanded={open}>
        <b>{g.titulo}</b>
        <span className={`pill st-${tone}`}>{label}{g.estado === 'por_grabar' ? ` · ${hechas}/${g.tomas.length}` : ''}</span>
        <small>{g.duracion} s · {g.tomas.length} tomas · {fmtDate(g.created_at)}</small>
      </button>
      {open && <GuionBody g={g} office={office} blockReason={blockReason} />}
    </li>
  )
}

function GuionBody({ g, office, blockReason }) {
  const [nar, setNar] = useState(g.narracion)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')
  const [confirm, setConfirm] = useState('')
  const [up, setUp] = useState({}) // n -> {pct,label}
  const [copied, setCopied] = useState(false)
  const files = useRef({})
  const wake = office.settings.voice?.wake_word || 'p1p1'
  const producing = g.estado === 'produciendo'
  const locked = producing || busy
  useEffect(() => { setNar(g.narracion) }, [g.narracion])

  const words = (nar.match(/[\p{L}\p{N}_]+/gu) || []).length
  const put = async (body, ok) => {
    setBusy(true)
    try { await store.api(`/api/guiones/${g.id}`, 'PUT', body); if (ok) setMsg(ok) } catch (e) { setMsg(e.message) } finally { setBusy(false) }
  }

  const subir = (n, file) => {
    if (!file) return
    const fd = new FormData()
    fd.append('files', file); fd.append('authorized', 'false')
    setUp((u) => ({ ...u, [n]: { pct: 0, label: 'Subiendo' } }))
    xhrUpload('/api/nico/uploads', fd, (p) => setUp((u) => ({ ...u, [n]: p })))
      .then(async (data) => {
        const a = (data.saved || []).find((x) => x.kind === 'video' || x.kind === 'image')
        if (!a) throw new Error((data.errors || []).map((e) => e.error).join(' ') || 'Sube un clip o una foto.')
        await store.api(`/api/guiones/${g.id}/tomas/${n}`, 'PUT', { asset_id: a.id })
        setMsg(`Toma ${n + 1} lista.`)
      })
      .catch((e) => setMsg(e.message))
      .finally(() => setUp((u) => { const c = { ...u }; delete c[n]; return c }))
  }

  const producir = async () => {
    setBusy(true); setMsg('Enviando a Voz y Nico…')
    try {
      const r = await store.api(`/api/guiones/${g.id}/producir`, 'POST', { confirmacion: g.voz_reutilizable ? '' : confirm })
      setConfirm('')
      setMsg(r.voz_reutilizada ? 'Uso el audio de Voz que ya estaba hecho (sin gastar créditos). Nico va a editar.' : 'Voz va a su escritorio a locutar; después Nico edita el reel.')
    } catch (e) { setMsg(e.message) } finally { setBusy(false) }
  }

  const copyPost = async () => {
    try { await navigator.clipboard.writeText(`${g.texto_publicar}\n\n${g.hashtags.join(' ')}`.trim()); setCopied(true); setTimeout(() => setCopied(false), 1500) } catch { /* sin permiso */ }
  }

  // Avance en vivo: los trabajos reales de Voz y Nico vienen por WebSocket
  const live = (j) => (j ? office.jobs.find((x) => x.id === j.id) || j : null)
  const voz = live(g.voz)
  const nico = live(g.nico)
  const stage = (j, src) => j && ['queued', 'working'].includes(j.status)
    ? `${j.stage || (j.status === 'queued' ? 'en cola' : 'trabajando')}${Number.isFinite(j.progress) ? ` · ${j.progress}% (${src})` : ''}` : null

  return (
    <div className="g-body">
      {g.idea && <p className="tiny">{g.idea}</p>}

      <h4>Voz en off <small>{words}/{g.max_palabras} palabras para {g.duracion} s</small></h4>
      <textarea value={nar} onChange={(e) => setNar(e.target.value)} disabled={locked} maxLength={3000} />
      {words > g.max_palabras && <p className="warn">Puede no entrar en {g.duracion} s: acórtala o sube la duración.</p>}
      <div className="row2">
        <button className="ghost" disabled={locked || nar === g.narracion} onClick={() => put({ narracion: nar }, 'Narración guardada.')}>Guardar narración</button>
        <label><small>Duración</small>
          <select value={g.duracion} disabled={locked} onChange={(e) => put({ duracion: Number(e.target.value) }, 'Duración cambiada.')}>
            {[15, 30, 60].map((d) => <option key={d} value={d}>{d} segundos</option>)}
          </select>
        </label>
      </div>

      <h4>Tomas <small>graba cada una de unos {g.grabar_segundos} s, en vertical y sin hablar</small></h4>
      <ol className="g-tomas">
        {g.tomas.map((t, n) => (
          <li key={n} className={t.asset ? 'ok' : ''}>
            <span className="num">{n + 1}</span>
            <p>{t.texto}</p>
            <div className="slot">
              {t.asset?.thumb_url ? <img src={t.asset.thumb_url} alt="" /> : <span className="ph">{t.asset ? '✓' : ''}</span>}
              <button className="ghost slim" disabled={locked || !!blockReason || !!up[n]} onClick={() => files.current[n]?.click()}>
                {up[n] ? `${up[n].label} ${up[n].pct}%` : t.asset ? 'Cambiar' : 'Subir'}
              </button>
              <input ref={(el) => { files.current[n] = el }} type="file" hidden accept="video/*,image/*,.mov,.mp4,.webm,.jpg,.jpeg,.png,.webp"
                onChange={(e) => { subir(n, e.target.files[0]); e.target.value = '' }} />
            </div>
          </li>
        ))}
      </ol>

      <h4>Producir reel</h4>
      {g.estado === 'error' && g.error && <p className="warn">{g.error}</p>}
      {stage(voz, 'informado por Voznelya') && <p className="now"><small>Voz: {stage(voz, 'informado por Voznelya')}</small></p>}
      {stage(nico, 'avance real de FFmpeg') && <p className="now"><small>Nico: {stage(nico, 'avance real de FFmpeg')}</small></p>}
      {!producing && (
        <>
          <p className="tiny">
            {g.voz_reutilizable ? 'El audio de Voz ya está hecho: producir de nuevo no gasta créditos.' : `Voz usa créditos de Voznelya. Escribe ${wake} para confirmar.`}
          </p>
          <div className="g-go">
            {!g.voz_reutilizable && <input value={confirm} onChange={(e) => setConfirm(e.target.value)} placeholder={wake} aria-label={`Escribe ${wake}`} disabled={locked} />}
            <button className="go" disabled={locked || !!blockReason || !g.completo || (!g.voz_reutilizable && confirm.trim().toLowerCase() !== wake.toLowerCase())}
              onClick={producir}>
              {g.completo ? (g.estado === 'terminado' ? 'Producir de nuevo' : 'Producir reel · Voz + Nico') : 'Sube todas las tomas'}
            </button>
          </div>
        </>
      )}
      {msg && <p className="feedback" role="status">{msg}</p>}

      {g.estado === 'terminado' && g.nico?.video_url && (
        <div className="audio videobox">
          <video controls playsInline preload="metadata" poster={g.nico.poster_url || undefined} src={g.nico.video_url} />
          <a className="ghost" href={g.nico.download_url}>Descargar MP4</a>
        </div>
      )}

      <h4>Texto para publicar</h4>
      <pre className="result">{g.texto_publicar}{g.hashtags.length ? `\n\n${g.hashtags.join(' ')}` : ''}</pre>
      <button className="ghost" onClick={copyPost}>{copied ? 'Copiado' : 'Copiar texto'}</button>
    </div>
  )
}
