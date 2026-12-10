import { useEffect, useRef, useState } from 'react'
import { bus, store } from '../store.js'
import { xhrUpload } from '../upload.js'
import FlowMode from './FlowMode.jsx'

// Estado del editor que sobrevive al cambiar de personaje mientras la página está abierta
const saved = {
  mode: 'reel', title: '', duration: 30, transition: 'fade', scenes: [], narrationId: '', subtitles: true,
  musicId: '', musicVolume: 25, scriptId: '',
}
let pendingDraft = null
export function queueNicoDraft(draft) { pendingDraft = draft }

const MOVES = [['auto', 'Auto'], ['zoom_in', 'Zoom +'], ['zoom_out', 'Zoom −'], ['pan_left', '← Paneo'], ['pan_right', 'Paneo →'], ['pan_up', '↑ Paneo'], ['pan_down', 'Paneo ↓'], ['none', 'Fijo']]
const FITS = [['auto', 'Auto'], ['cover', 'Llenar'], ['contain', 'Ajustar + fondo']]
const TRANSITIONS = [['fade', 'Fundido'], ['dissolve', 'Disolver'], ['slideleft', 'Deslizar ←'], ['slideup', 'Deslizar ↑'], ['smoothleft', 'Barrido suave'], ['circleopen', 'Círculo'], ['none', 'Corte directo']]
const short = (s, n = 48) => (s && s.length > n ? s.slice(0, n - 1) + '…' : s || '')
const secs = (d) => (d == null ? '' : `${d.toFixed(1)} s`)

export default function NicoStudio({ blockReason, onCreated }) {
  const [st, setSt] = useState(() => ({ ...saved }))
  const set = (patch) => setSt((s) => { const n = { ...s, ...patch }; Object.assign(saved, n); return n })
  const [assets, setAssets] = useState([])
  const [narrations, setNarrations] = useState([])
  const [scripts, setScripts] = useState([])
  const [ffmpeg, setFfmpeg] = useState(null)
  const [upload, setUpload] = useState(null) // {pct, label}
  const [rights, setRights] = useState(false)
  const [msg, setMsg] = useState('')
  const [sending, setSending] = useState(false)
  const fileRef = useRef(null)
  const musicRef = useRef(null)

  const loadAll = () => {
    fetch('/api/nico/assets').then((r) => r.json()).then(setAssets).catch(() => {})
    fetch('/api/nico/narrations').then((r) => r.json()).then(setNarrations).catch(() => {})
    store.agentJobs('tefi').then((h) => setScripts(h.filter((j) => j.status === 'done'))).catch(() => {})
  }
  useEffect(() => {
    loadAll()
    fetch('/api/nico/status').then((r) => r.json()).then(setFfmpeg).catch(() => setFfmpeg({ ok: false }))
    if (pendingDraft) {
      if (pendingDraft.narrationJobId) set({ narrationId: pendingDraft.narrationJobId })
      if (pendingDraft.scriptJobId) set({ scriptId: pendingDraft.scriptJobId })
      setMsg(pendingDraft.narrationJobId ? 'Narración de Voz cargada. Agrega fotos o clips y genera el reel.' : 'Guion de Tefi cargado como referencia.')
      pendingDraft = null
    }
    return bus.on('job-event', ({ event, job }) => {
      if (event === 'done' && (job.agent === 'voz' || job.agent === 'tefi')) loadAll()
    })
  }, [])

  const byId = Object.fromEntries(assets.map((a) => [a.id, a]))
  const media = assets.filter((a) => a.kind !== 'audio')
  const music = assets.filter((a) => a.kind === 'audio')
  const narration = narrations.find((n) => n.id === st.narrationId)
  const script = scripts.find((s) => s.id === st.scriptId)
  const T = st.transition === 'none' || st.scenes.length < 2 ? 0 : 0.5
  const sceneLen = st.scenes.length ? (st.duration + (st.scenes.length - 1) * T) / st.scenes.length : 0
  const problems = [
    !st.scenes.length && 'Agrega al menos una foto o clip.',
    st.scenes.length && sceneLen < 1.5 && `Demasiadas escenas para ${st.duration} s (mínimo 1,5 s cada una).`,
    narration && narration.duration > st.duration - 0.2 && `La narración dura ${secs(narration.duration)}: elige una duración mayor.`,
  ].filter(Boolean)

  const doUpload = (files, authorized = false) => {
    if (!files?.length) return
    const fd = new FormData()
    for (const f of files) fd.append('files', f)
    fd.append('authorized', authorized ? 'true' : 'false')
    setUpload({ pct: 0, label: 'Subiendo' })
    xhrUpload('/api/nico/uploads', fd, setUpload).then((data) => {
      const added = (data.saved || []).filter((a) => a.kind !== 'audio')
      if (added.length) set({ scenes: [...saved.scenes, ...added.map((a) => ({ asset_id: a.id, move: 'auto', fit: 'auto', start: 0 }))].slice(0, 20) })
      const musicAdded = (data.saved || []).find((a) => a.kind === 'audio')
      if (musicAdded) set({ musicId: musicAdded.id })
      const errs = (data.errors || []).map((e) => `${e.file}: ${e.error}`)
      setMsg([data.saved?.length ? `${data.saved.length} archivo(s) listo(s).` : '', ...errs].filter(Boolean).join(' '))
      loadAll()
    }).catch((e) => setMsg(e.message)).finally(() => setUpload(null))
  }

  // Clip importado de Google Flow: se añade como escena del reel actual
  const addClip = (asset) => {
    setAssets((list) => (list.some((a) => a.id === asset.id) ? list : [asset, ...list]))
    const scenes = [...saved.scenes, { asset_id: asset.id, move: 'none', fit: 'auto', start: 0 }].slice(0, 20)
    set({ scenes })
    return scenes.length
  }

  const moveScene = (i, d) => {
    const s = [...st.scenes]; const j = i + d
    if (j < 0 || j >= s.length) return
    ;[s[i], s[j]] = [s[j], s[i]]; set({ scenes: s })
  }
  const patchScene = (i, patch) => set({ scenes: st.scenes.map((s, k) => (k === i ? { ...s, ...patch } : s)) })

  const generate = async () => {
    setSending(true); setMsg('Enviando a Nico…')
    try {
      const res = await fetch('/api/nico/reels', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          title: st.title, duration: st.duration, aspect: '9:16', transition: st.transition,
          scenes: st.scenes.map(({ asset_id, move, fit, start }) => ({ asset_id, move, fit, start: Number(start) || 0 })),
          narration_job_id: st.narrationId || null, subtitles: st.subtitles,
          music_asset_id: st.musicId || null, music_volume: st.musicVolume / 100, script_job_id: st.scriptId || null,
        }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Revisa las escenas y los ajustes.')
      setMsg('Nico va a su escritorio a editar. El progreso es el avance real de FFmpeg.')
      onCreated?.(data.id)
    } catch (e) {
      setMsg(e.message); bus.emit('say', { agent: 'nico', text: e.message, ms: 4500 })
    } finally { setSending(false) }
  }

  const disabled = !!blockReason || sending || ffmpeg?.ok === false

  return (
    <div className="nico">
      <div className="tabs" role="tablist">
        <button role="tab" aria-selected={st.mode === 'reel'} className={st.mode === 'reel' ? 'on' : ''} onClick={() => set({ mode: 'reel' })}>Reel con fotos</button>
        <button role="tab" aria-selected={st.mode === 'ai'} className={st.mode === 'ai' ? 'on' : ''} onClick={() => set({ mode: 'ai' })}>Generar con IA gratis</button>
      </div>

      {st.mode === 'ai' ? (
        <FlowMode images={assets.filter((a) => a.kind === 'image')} disabled={!!blockReason || ffmpeg?.ok === false}
          onAssetsChanged={loadAll} onClipImported={addClip} />
      ) : (
        <>
          {ffmpeg && !ffmpeg.ok && <p className="warn">FFmpeg no está disponible en el servidor. Ejecuta <code>pip install -r requirements.txt</code> y reinicia.</p>}
          {ffmpeg?.ok && <p className="tiny">Render local con FFmpeg {ffmpeg.version?.split('-')[0]} ({ffmpeg.source}) · costo de API: US$ 0</p>}

          <div className={`drop ${disabled ? 'off' : ''}`}
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => { e.preventDefault(); if (!disabled) doUpload(e.dataTransfer.files) }}
            onClick={() => !disabled && fileRef.current?.click()}>
            <b>Sube fotos y clips</b>
            <small>JPG, PNG, WEBP (máx. 25 MB) · MP4, MOV, WEBM (máx. 500 MB, 10 min)</small>
            <input ref={fileRef} type="file" multiple hidden accept=".jpg,.jpeg,.png,.webp,.mp4,.mov,.m4v,.webm"
              onChange={(e) => { doUpload(e.target.files); e.target.value = '' }} />
          </div>
          {upload && <div className="bar"><span style={{ width: `${upload.pct}%` }} /><small>{upload.label} {upload.pct}%</small></div>}

          {media.length > 0 && (
            <>
              <h4>Biblioteca <small>(clic para añadir como escena)</small></h4>
              <div className="lib">
                {media.slice(0, 24).map((a) => (
                  <button key={a.id} title={a.original_name} disabled={disabled || st.scenes.length >= 20}
                    onClick={() => set({ scenes: [...st.scenes, { asset_id: a.id, move: 'auto', fit: 'auto', start: 0 }] })}>
                    {a.thumb_url ? <img src={a.thumb_url} alt="" /> : <span>{a.kind}</span>}
                    {a.kind === 'video' && <i>{a.source === 'google_flow' ? 'IA ' : '▶ '}{secs(a.duration)}</i>}
                  </button>
                ))}
              </div>
            </>
          )}

          <h4>Escenas <small>{st.scenes.length ? `${st.scenes.length} · ≈ ${sceneLen.toFixed(1)} s cada una` : ''}</small></h4>
          {st.scenes.length ? (
            <ol className="scenes">
              {st.scenes.map((sc, i) => {
                const a = byId[sc.asset_id]
                return (
                  <li key={`${sc.asset_id}-${i}`}>
                    {a?.thumb_url ? <img src={a.thumb_url} alt="" /> : <span className="ph" />}
                    <div className="opts">
                      <small>{i + 1}. {a?.source === 'google_flow' && <b className="badge">IA · Flow</b>} {short(a?.original_name, 22)}</small>
                      <div>
                        {a?.kind === 'image'
                          ? <select value={sc.move} onChange={(e) => patchScene(i, { move: e.target.value })} aria-label="Movimiento">{MOVES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
                          : <label className="start">desde <input type="number" min="0" step="0.5" value={sc.start} onChange={(e) => patchScene(i, { start: e.target.value })} /> s</label>}
                        <select value={sc.fit} onChange={(e) => patchScene(i, { fit: e.target.value })} aria-label="Encuadre">{FITS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
                      </div>
                    </div>
                    <div className="ord">
                      <button onClick={() => moveScene(i, -1)} disabled={i === 0} aria-label="Subir">↑</button>
                      <button onClick={() => moveScene(i, 1)} disabled={i === st.scenes.length - 1} aria-label="Bajar">↓</button>
                      <button onClick={() => set({ scenes: st.scenes.filter((_, k) => k !== i) })} aria-label="Quitar">✕</button>
                    </div>
                  </li>
                )
              })}
            </ol>
          ) : <p className="muted">Sube archivos o elígelos de la biblioteca.</p>}

          <div className="row2">
            <label><small>Duración</small>
              <select value={st.duration} onChange={(e) => set({ duration: Number(e.target.value) })}>
                {[15, 30, 60].map((d) => <option key={d} value={d}>{d} segundos</option>)}
              </select>
            </label>
            <label><small>Formato</small>
              <select value="9:16" disabled><option value="9:16">Vertical 9:16 · 1080×1920</option></select>
            </label>
            <label><small>Transición</small>
              <select value={st.transition} onChange={(e) => set({ transition: e.target.value })}>
                {TRANSITIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
            </label>
            <label><small>Título</small>
              <input value={st.title} maxLength={120} placeholder="Ej.: Velas de Tarija" onChange={(e) => set({ title: e.target.value })} />
            </label>
          </div>

          <h4>Narración de Voz</h4>
          <select value={st.narrationId} onChange={(e) => set({ narrationId: e.target.value })}>
            <option value="">Sin narración</option>
            {narrations.map((n) => <option key={n.id} value={n.id}>{secs(n.duration)} · {short(n.text, 46)}</option>)}
          </select>
          {narration && (
            <div className="nar">
              <audio controls preload="none" src={narration.audio_url} />
              <label className="check"><input type="checkbox" checked={st.subtitles} onChange={(e) => set({ subtitles: e.target.checked })} />
                Subtítulos {narration.has_srt ? 'con marcas de tiempo reales (SRT de Voznelya)' : 'alineados con las pausas reales del audio'}</label>
            </div>
          )}

          <h4>Música de fondo <small>(opcional)</small></h4>
          <div className="row2">
            <label><small>Pista</small>
              <select value={st.musicId} onChange={(e) => set({ musicId: e.target.value })}>
                <option value="">Sin música</option>
                {music.map((m) => <option key={m.id} value={m.id}>{short(m.original_name, 30)} · {secs(m.duration)}</option>)}
              </select>
            </label>
            <label><small>Volumen {st.musicVolume}%{narration ? ' (baja sola bajo la voz)' : ''}</small>
              <input type="range" min="0" max="100" value={st.musicVolume} onChange={(e) => set({ musicVolume: Number(e.target.value) })} disabled={!st.musicId} />
            </label>
          </div>
          <div className="music-up">
            <label className="check"><input type="checkbox" checked={rights} onChange={(e) => setRights(e.target.checked)} />
              Tengo derechos o licencia para usar esta música</label>
            <button className="ghost" disabled={!rights || disabled} onClick={() => musicRef.current?.click()}>Subir música autorizada</button>
            <input ref={musicRef} type="file" hidden accept=".mp3,.m4a,.wav,.ogg,.aac" onChange={(e) => { doUpload(e.target.files, true); e.target.value = '' }} />
          </div>

          <h4>Guion de Tefi <small>(referencia)</small></h4>
          <select value={st.scriptId} onChange={(e) => set({ scriptId: e.target.value })}>
            <option value="">Sin guion</option>
            {scripts.map((s) => <option key={s.id} value={s.id}>{short(s.task, 50)}</option>)}
          </select>
          {script && <details className="script"><summary>Ver guion</summary><pre>{script.result}</pre></details>}

          {problems.length > 0 && <ul className="problems">{problems.map((p) => <li key={p}>{p}</li>)}</ul>}
          <button className="go" onClick={generate} disabled={disabled || problems.length > 0}>
            {blockReason || 'Generar reel · render local'}
          </button>
          {msg && <p className="feedback" role="status">{msg}</p>}
        </>
      )}
    </div>
  )
}
