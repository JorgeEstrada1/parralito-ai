import { useEffect, useRef, useState } from 'react'
import { FLOW_OPTIONS, FLOW_URL, buildFlowPrompt } from '../flowPrompt.js'
import { xhrUpload } from '../upload.js'

// Estado que sobrevive al cambiar de personaje mientras la página está abierta
const flowSaved = {
  productId: '', product: '', brand: '', movement: '', camera: 'push_in', setting: 'wood', light: 'soft', pace: 'calm',
  audio: 'silent', lang: 'en', hands: false, prompt: '', edited: false, promptId: null, lastSaved: '', imported: null,
}
const short = (s, n = 60) => (s && s.length > n ? s.slice(0, n - 1) + '…' : s || '')
const fmtDate = (iso) => (iso ? new Date(iso).toLocaleString('es-BO', { dateStyle: 'short', timeStyle: 'short' }) : '')

async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true } catch {
    const ta = document.createElement('textarea'); ta.value = text; document.body.appendChild(ta); ta.select()
    const ok = document.execCommand('copy'); ta.remove(); return ok
  }
}

export default function FlowMode({ images, disabled, onAssetsChanged, onClipImported }) {
  const [f, setF] = useState(() => ({ ...flowSaved }))
  const set = (patch) => setF((s) => { const n = { ...s, ...patch }; Object.assign(flowSaved, n); return n })
  const [history, setHistory] = useState([])
  const [upload, setUpload] = useState(null)
  const [msg, setMsg] = useState('')
  const [preview, setPreview] = useState(null)
  const photoRef = useRef(null)
  const clipRef = useRef(null)
  const importFor = useRef(null)

  const template = buildFlowPrompt(f)
  const prompt = f.edited ? f.prompt : template
  const product = images.find((a) => a.id === f.productId)
  const options = { product: f.product, brand: f.brand, camera: f.camera, setting: f.setting, light: f.light, pace: f.pace, audio: f.audio, hands: f.hands }

  const loadHistory = () => fetch('/api/nico/flow/prompts').then((r) => r.json()).then(setHistory).catch(() => {})
  useEffect(() => { loadHistory() }, [])

  // Guarda el prompt en SQLite la primera vez que lo usas (y lo actualiza si cambió)
  const ensureSaved = async () => {
    if (f.promptId && f.lastSaved === prompt) return f.promptId
    const body = { product_asset_id: f.productId || null, movement: f.movement, options, prompt, lang: f.lang }
    const res = await fetch(f.promptId ? `/api/nico/flow/prompts/${f.promptId}` : '/api/nico/flow/prompts', {
      method: f.promptId ? 'PUT' : 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    })
    const data = await res.json().catch(() => ({}))
    if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'No se pudo guardar el prompt.')
    set({ promptId: data.id, lastSaved: prompt })
    loadHistory()
    return data.id
  }

  const onCopy = async (text = prompt, save = true) => {
    try {
      if (save) await ensureSaved()
      setMsg((await copyText(text)) ? 'Prompt copiado. Pégalo en Google Flow.' : 'No se pudo copiar: selecciona el texto y copia con Ctrl+C.')
    } catch (e) { setMsg(e.message) }
  }

  const onOpenFlow = async () => {
    try { await ensureSaved() } catch (e) { setMsg(e.message); return }
    window.open(FLOW_URL, '_blank', 'noopener,noreferrer')
    setMsg('Flow se abrió en otra pestaña. Sigue los pasos de abajo y luego importa aquí el MP4.')
  }

  const uploadPhoto = (files) => {
    if (!files?.length) return
    const fd = new FormData(); fd.append('files', files[0]); fd.append('authorized', 'false')
    setUpload({ pct: 0, label: 'Subiendo foto' })
    xhrUpload('/api/nico/uploads', fd, (p) => setUpload(p)).then((data) => {
      const a = (data.saved || [])[0]
      if (a && a.kind === 'image') { set({ productId: a.id }); setMsg('Foto del producto lista.'); onAssetsChanged?.() }
      else setMsg((data.errors || []).map((e) => e.error).join(' ') || 'Sube una foto JPG, PNG o WEBP.')
    }).catch((e) => setMsg(e.message)).finally(() => setUpload(null))
  }

  const startImport = (promptId) => { importFor.current = promptId; clipRef.current?.click() }

  const importClip = (files) => {
    if (!files?.length) return
    const fd = new FormData(); fd.append('file', files[0])
    const pid = importFor.current || flowSaved.promptId
    if (pid) fd.append('prompt_id', pid)
    setUpload({ pct: 0, label: 'Importando clip de Flow' })
    xhrUpload('/api/nico/flow/import', fd, (p) => setUpload(p)).then((data) => {
      const a = data.asset
      set({ imported: a })
      setPreview(a)
      const n = onClipImported?.(a)
      setMsg(`Clip importado y añadido como escena ${n} del reel actual. Combínalo con otros clips, narración y subtítulos en «Reel con fotos».`)
      onAssetsChanged?.(); loadHistory()
    }).catch((e) => setMsg(e.message)).finally(() => { setUpload(null); importFor.current = null })
  }

  const sel = (key, label) => (
    <label><small>{label}</small>
      <select value={f[key]} onChange={(e) => set({ [key]: e.target.value })}>
        {FLOW_OPTIONS[key].map(([v, l]) => <option key={v} value={v}>{l}</option>)}
      </select>
    </label>
  )

  return (
    <div className="flow">
      <div className="free-note">
        <b>Gratis desde la oficina:</b> Nico no usa APIs de pago ni gasta tokens de Claude. Prepara el prompt con plantillas locales;
        tú generas el video en <b>Google Flow</b> con tu cuenta (en su plan gratuito, con los créditos diarios que te dé Google) y lo importas aquí.
        Nico no automatiza Flow.
      </div>

      <h4>1 · Foto del producto</h4>
      <div className="row2">
        <label><small>Elegir de la biblioteca</small>
          <select value={f.productId} onChange={(e) => set({ productId: e.target.value })}>
            <option value="">Sin foto</option>
            {images.map((a) => <option key={a.id} value={a.id}>{short(a.original_name, 34)}</option>)}
          </select>
        </label>
        <label><small>o subir una nueva</small>
          <button className="ghost slim" disabled={disabled} onClick={() => photoRef.current?.click()}>Subir foto</button>
          <input ref={photoRef} type="file" hidden accept=".jpg,.jpeg,.png,.webp" onChange={(e) => { uploadPhoto(e.target.files); e.target.value = '' }} />
        </label>
      </div>
      {product && (
        <div className="product">
          <img src={product.thumb_url} alt="" />
          <div>
            <small>{product.width}×{product.height}px</small>
            <a className="ghost slim" href={product.file_url} download={product.original_name}>Descargar foto para Flow</a>
          </div>
        </div>
      )}

      <h4>2 · Movimiento y escena</h4>
      <div className="row2">
        <label><small>Producto (opcional)</small>
          <input value={f.product} maxLength={120} placeholder="Ej.: vela de soya en frasco de vidrio" onChange={(e) => set({ product: e.target.value })} /></label>
        <label><small>Marca (opcional)</small>
          <input value={f.brand} maxLength={60} placeholder="Ej.: Aroma Chapaco" onChange={(e) => set({ brand: e.target.value })} /></label>
      </div>
      <label className="full"><small>Movimiento deseado</small>
        <textarea className="short" value={f.movement} maxLength={1000} onChange={(e) => set({ movement: e.target.value })}
          placeholder="Ej.: la llama de la vela se enciende y el humo sube lentamente mientras la cámara se acerca" /></label>
      <div className="row2">
        {sel('camera', 'Cámara')}
        {sel('setting', 'Escenario')}
        {sel('light', 'Iluminación')}
        {sel('pace', 'Ritmo')}
        {sel('audio', 'Audio del clip')}
        <label><small>Idioma del prompt</small>
          <select value={f.lang} onChange={(e) => set({ lang: e.target.value })}>
            <option value="en">Inglés (recomendado para Veo)</option>
            <option value="es">Español</option>
          </select>
        </label>
      </div>
      <label className="check"><input type="checkbox" checked={f.hands} onChange={(e) => set({ hands: e.target.checked })} /> Permitir manos sosteniendo el producto</label>

      <h4>3 · Prompt para Google Flow <small>{f.edited ? '(editado por ti)' : '(plantilla local)'}</small></h4>
      <textarea className="prompt" value={prompt} onChange={(e) => set({ prompt: e.target.value, edited: true })} maxLength={5000} />
      {f.edited && <button className="link" onClick={() => set({ edited: false, prompt: '' })}>Volver a la plantilla</button>}
      <div className="send-row">
        <button className="ghost" onClick={() => onCopy()} disabled={disabled}>Copiar prompt</button>
        <button className="ghost flow-btn" onClick={onOpenFlow} disabled={disabled}>Abrir Google Flow</button>
      </div>
      <ol className="steps">
        <li>En Flow crea un proyecto y elige generar video a partir de una imagen (por ejemplo «Frames to Video»).</li>
        <li>Sube la foto del producto como cuadro inicial y elige formato vertical 9:16 si está disponible.</li>
        <li>Pega el prompt, genera y descarga el MP4 que más te guste.</li>
        <li>Vuelve aquí y pulsa «Importar MP4 de Flow».</li>
      </ol>

      <h4>4 · Importar el video de Flow</h4>
      <button className="go" disabled={disabled} onClick={() => startImport(f.promptId)}>Importar MP4 de Flow</button>
      <input ref={clipRef} type="file" hidden accept=".mp4,.mov,.m4v,.webm" onChange={(e) => { importClip(e.target.files); e.target.value = '' }} />
      {upload && <div className="bar"><span style={{ width: `${upload.pct}%` }} /><small>{upload.label} {upload.pct}%</small></div>}
      {preview && (
        <div className="audio videobox">
          <video controls playsInline preload="metadata" src={preview.file_url} />
          <small>{short(preview.original_name, 40)} · {preview.duration?.toFixed(1)} s · {preview.width}×{preview.height}</small>
        </div>
      )}
      {msg && <p className="feedback" role="status">{msg}</p>}

      <h4>Historial de prompts y clips</h4>
      {history.length ? (
        <ul className="flow-hist">
          {history.map((h) => (
            <li key={h.id}>
              {h.product?.thumb_url ? <img src={h.product.thumb_url} alt="" /> : <span className="ph" />}
              <div className="info">
                <small>{fmtDate(h.created_at)} · {h.status}</small>
                <span>{short(h.movement || h.prompt.split('\n')[0], 70)}</span>
                <div className="acts">
                  <button className="link" onClick={() => onCopy(h.prompt, false)}>Copiar</button>
                  {h.clip
                    ? <>
                        <button className="link" onClick={() => setPreview(h.clip)}>Ver clip</button>
                        <button className="link" onClick={() => { const n = onClipImported?.(h.clip); setMsg(`Clip añadido como escena ${n} del reel actual.`) }}>Añadir al reel</button>
                      </>
                    : <button className="link" disabled={disabled} onClick={() => startImport(h.id)}>Importar MP4</button>}
                </div>
              </div>
            </li>
          ))}
        </ul>
      ) : <p className="muted">Todavía no hay prompts guardados.</p>}
    </div>
  )
}
