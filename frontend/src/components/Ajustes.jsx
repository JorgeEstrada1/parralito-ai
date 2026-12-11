import { useEffect, useState } from 'react'
import { store } from '../store.js'

// Ajustes: claves (se guardan solo en el servidor y nunca se muestran), actualización y sesión.
const CLAVES = [
  { id: 'anthropic', label: 'Claude (Anthropic)', hint: 'Empieza con sk-ant-. Se prueba sin gastar tokens.', ph: 'sk-ant-…' },
  { id: 'voznelya', label: 'Voznelya (Voz)', hint: 'La «Clave de API» de voznelya.site/docs. Se prueba sin gastar créditos.', ph: 'Clave de Voznelya' },
  { id: 'youtube', label: 'YouTube (Radar)', hint: 'Clave restringida a YouTube Data API v3. La prueba usa 1 unidad de la cuota gratuita.', ph: 'AIza…' },
]

export default function Ajustes({ onClose }) {
  const [info, setInfo] = useState(null)
  const [vals, setVals] = useState({})
  const [msg, setMsg] = useState({})
  const [busy, setBusy] = useState('')
  const [pw, setPw] = useState({ actual: '', nueva: '', repetir: '' })

  const load = () => store.api('/api/ajustes').then(setInfo).catch((e) => setMsg({ general: e.message }))
  useEffect(() => { load() }, [])
  useEffect(() => {
    const esc = (e) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', esc)
    return () => window.removeEventListener('keydown', esc)
  }, [onClose])

  const say = (k, text) => setMsg((m) => ({ ...m, [k]: text }))
  const guardar = async (id) => {
    const valor = (vals[id] || '').trim()
    if (!valor) return
    setBusy(id); say(id, 'Probando la clave…')
    try {
      const r = id === 'youtube'
        ? await store.api('/api/radar/youtube-key', 'POST', { key: valor })
        : await store.api('/api/ajustes/clave', 'PUT', { nombre: id, valor })
      setVals((v) => ({ ...v, [id]: '' }))
      say(id, r.nota || r.note || 'Clave guardada.')
      load()
      if (id === 'voznelya') store.refreshVozCredits()
    } catch (e) { say(id, e.message) } finally { setBusy('') }
  }

  const actualizar = async () => {
    setBusy('update'); say('update', 'Buscando la última versión en GitHub…')
    try {
      const r = await store.api('/api/ajustes/actualizar', 'POST')
      say('update', r.mensaje)
      if (r.actualizado) setTimeout(() => location.reload(), 9000)
    } catch (e) { say('update', e.message) } finally { setBusy('') }
  }

  const cambiar = async (e) => {
    e.preventDefault()
    if (pw.nueva !== pw.repetir) { say('pw', 'Las contraseñas nuevas no coinciden.'); return }
    setBusy('pw')
    try {
      await store.api('/api/acceso/cambiar', 'POST', { actual: pw.actual, nueva: pw.nueva })
      setPw({ actual: '', nueva: '', repetir: '' }); say('pw', 'Contraseña cambiada. Las demás sesiones se cerraron.')
    } catch (err) { say('pw', err.message) } finally { setBusy('') }
  }

  const salir = async () => { await store.api('/api/acceso/salir', 'POST').catch(() => {}); location.href = '/acceso' }

  return (
    <div className="modal-bg" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="aj-title">
        <header>
          <h2 id="aj-title">Ajustes</h2>
          <button className="ghost slim" onClick={onClose} aria-label="Cerrar">Cerrar</button>
        </header>
        {msg.general && <p className="warn">{msg.general}</p>}
        {!info ? <p className="muted">Cargando…</p> : (
          <>
            <section>
              <h3>Claves</h3>
              <p className="tiny">
                {info.servidor ? 'Se guardan solo en el servidor (archivo .env) y nunca se vuelven a mostrar.' : 'En la PC se guardan en el archivo .env de la oficina, solo desde http://127.0.0.1:8000.'}
              </p>
              {CLAVES.map((k) => (
                <div className="aj-key" key={k.id}>
                  <div className="aj-row">
                    <b>{k.label}</b>
                    <span className={`pill st-${info.claves[k.id] ? 'done' : 'pending'}`}>{info.claves[k.id] ? 'Configurada' : 'Falta'}</span>
                  </div>
                  <div className="aj-row">
                    <input type="password" autoComplete="off" spellCheck={false} placeholder={info.claves[k.id] ? 'Reemplazar clave' : k.ph}
                      value={vals[k.id] || ''} onChange={(e) => setVals((v) => ({ ...v, [k.id]: e.target.value }))} disabled={!!busy} />
                    <button className="ghost slim" disabled={!!busy || !(vals[k.id] || '').trim()} onClick={() => guardar(k.id)}>Probar y guardar</button>
                  </div>
                  <small className="muted">{msg[k.id] || k.hint}</small>
                </div>
              ))}
            </section>

            {info.servidor && (
              <>
                <section>
                  <h3>Versión</h3>
                  <p className="tiny">
                    {info.version.commit ? `Versión ${info.version.commit} · ${new Date(info.version.fecha).toLocaleString('es-BO')}` : 'Versión desconocida'}
                  </p>
                  {info.actualizable && (
                    <button className="ghost" disabled={!!busy} onClick={actualizar}>{busy === 'update' ? 'Actualizando…' : 'Actualizar oficina desde GitHub'}</button>
                  )}
                  {msg.update && <p className="feedback">{msg.update}</p>}
                </section>
                <section>
                  <h3>Contraseña</h3>
                  <form onSubmit={cambiar} className="aj-pw">
                    <input type="password" placeholder="Contraseña actual" autoComplete="current-password" value={pw.actual} onChange={(e) => setPw({ ...pw, actual: e.target.value })} />
                    <input type="password" placeholder="Nueva (mínimo 10 caracteres)" autoComplete="new-password" minLength={10} value={pw.nueva} onChange={(e) => setPw({ ...pw, nueva: e.target.value })} />
                    <input type="password" placeholder="Repite la nueva" autoComplete="new-password" value={pw.repetir} onChange={(e) => setPw({ ...pw, repetir: e.target.value })} />
                    <button className="ghost" disabled={!!busy || !pw.actual || pw.nueva.length < 10}>Cambiar contraseña</button>
                  </form>
                  {msg.pw && <p className="feedback">{msg.pw}</p>}
                  <button className="ghost" onClick={salir}>Cerrar sesión</button>
                </section>
              </>
            )}
          </>
        )}
      </div>
    </div>
  )
}
