import { useEffect, useState } from 'react'
import RadarPanel from './components/RadarPanel.jsx'
import PhaserGame from './PhaserGame.jsx'
import AgentPanel from './components/AgentPanel.jsx'
import Ajustes from './components/Ajustes.jsx'
import { AGENTS, RADAR_STATE, STATUS_LABEL } from './config.js'
import { bus, store, useOffice } from './store.js'

const usd = (n) => `US$ ${(n || 0).toFixed(n >= 1 ? 2 : 4)}`

export default function App() {
  const s = useOffice()
  const [selected, setSelected] = useState('tefi')
  const [pauseBusy, setPauseBusy] = useState(false)
  const [ajustes, setAjustes] = useState(false)

  useEffect(() => bus.on('select', (id) => setSelected(id)), [])
  useEffect(() => { bus.emit('select', selected) }, [selected])
  useEffect(() => bus.on('scene-ready', () => bus.emit('select', selected)), [selected])

  const st = s.stats || {}
  const togglePause = async () => {
    setPauseBusy(true)
    try { await store.setPaused(!s.settings.paused) } finally { setPauseBusy(false) }
  }

  return (
    <div className="app">
      <header className="top">
        <div className="brand">
          <img src="/sprites/props/grape_sign.png" alt="" />
          <div>
            <h1>EL PARRALITO AI</h1>
            <small>Oficina de agentes · Talento que da frutos</small>
          </div>
        </div>
        <div className="metrics">
          <Metric label="Trabajando" value={st.active ?? 0} tone="green" />
          <Metric label="Terminados" value={st.done ?? 0} />
          <Metric label="Errores" value={st.errors ?? 0} tone={st.errors ? 'red' : ''} />
          <Metric label="Gasto hoy" value={usd(st.cost_today_usd)} title="Calculado con los tokens reales que devuelve Claude y las tarifas de .env" />
          <Metric label="Gasto total" value={usd(st.cost_usd)} title={`${(st.input_tokens || 0).toLocaleString()} tokens de entrada · ${(st.output_tokens || 0).toLocaleString()} de salida`} />
          <Metric label="Créditos Voznelya" value={s.vozCredits ?? '—'} title={`Saldo real consultado a Voznelya. Usados por Voz en esta oficina: ${st.voz_credits || 0}`} />
        </div>
        <div className="controls">
          <span className={`conn ${s.connected ? 'on' : ''}`}>{s.connected ? 'En vivo' : 'Reconectando…'}</span>
          <button className={`pause ${s.settings.paused ? 'is-paused' : ''}`} onClick={togglePause} disabled={pauseBusy || !s.connected}>
            {s.settings.paused ? 'Reanudar asignaciones' : 'Pausar asignaciones'}
          </button>
          <button className="pause" onClick={() => setAjustes(true)}>Ajustes</button>
        </div>
      </header>

      {ajustes && <Ajustes onClose={() => setAjustes(false)} />}
      {s.settings.paused && <div className="banner">Oficina en pausa: los trabajos en curso terminan, pero no se aceptan nuevos.</div>}

      <main className={`layout ${['nico', 'tefi'].includes(selected) ? 'wide' : ''}`}>
        <section className="stage">
          <div className="frame"><PhaserGame /></div>
          <div className="roster">
            {AGENTS.map((a) => {
              const as = s.agentStates[a.id]
              if (a.id === 'radar') {
                const rs = RADAR_STATE[s.radar?.state] || RADAR_STATE.descansando
                const busy = ['investigando', 'analizando', 'preparando'].includes(s.radar?.state)
                return (
                  <button key={a.id} className={`chip ${selected === a.id ? 'sel' : ''} st-${busy ? 'working' : 'idle'}`} onClick={() => setSelected(a.id)} style={{ '--c': a.color }}>
                    <img src="/portraits/radar.png" alt="" />
                    <span className="who"><b>{a.name}</b><small>{rs.label}{s.radar?.pending_proposals ? ` (${s.radar.pending_proposals})` : ''}</small></span>
                  </button>
                )
              }
              const status = !as.enabled ? 'pending' : as.status
              return (
                <button key={a.id} className={`chip ${selected === a.id ? 'sel' : ''} st-${status}`} onClick={() => setSelected(a.id)} style={{ '--c': a.color }}>
                  <img src={`/portraits/${a.id}.png`} alt="" />
                  <span className="who"><b>{a.name}</b><small>{STATUS_LABEL[status]}{as.activeCount > 1 ? ` (${as.activeCount})` : ''}</small></span>
                </button>
              )
            })}
          </div>
          <p className="hint">Haz clic en un personaje para ver su tarea, historial y resultados. <a href="/clasico">Interfaz clásica</a></p>
        </section>
        {selected === 'radar' ? <RadarPanel office={s} /> : <AgentPanel agentId={selected} office={s} />}
      </main>
    </div>
  )
}

function Metric({ label, value, tone = '', title }) {
  return (
    <div className={`metric ${tone}`} title={title}>
      <small>{label}</small>
      <b>{value}</b>
    </div>
  )
}
