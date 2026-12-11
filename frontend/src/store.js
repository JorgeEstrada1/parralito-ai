// Cliente de tiempo real: REST + WebSocket del backend FastAPI.
// Todo lo que ve la oficina sale de aquí: no hay estados simulados.
import { useSyncExternalStore } from 'react'
import { AGENTS } from './config.js'

class Emitter {
  constructor() { this.handlers = {} }
  on(type, fn) { (this.handlers[type] ||= new Set()).add(fn); return () => this.handlers[type].delete(fn) }
  emit(type, data) { this.handlers[type]?.forEach((fn) => fn(data)) }
}

// Bus compartido entre React y Phaser
export const bus = new Emitter()

const ACTIVE = ['queued', 'working']

export function deriveAgentStates(jobs, agents) {
  const out = {}
  for (const a of AGENTS) {
    const info = agents.find((x) => x.id === a.id)
    const mine = jobs.filter((j) => j.agent === a.id)
    const working = mine.filter((j) => j.status === 'working')
    const queued = mine.filter((j) => j.status === 'queued')
    const active = [...working, ...queued]
    const status = working.length ? 'working' : queued.length ? 'queued' : 'idle'
    out[a.id] = {
      status,
      enabled: info ? info.enabled : false,
      job: active.length ? active[active.length - 1] : null, // el más antiguo en curso
      activeCount: active.length,
      last: mine[0] || null,
    }
  }
  return out
}

// Mismo orden que el backend: pendientes primero, luego por día (más reciente) y ranking de Radar
const ORDER = { pending_approval: 0, draft_review: 1 }
export const sortProposals = (list) => [...list].sort((a, b) =>
  (ORDER[a.status] ?? 2) - (ORDER[b.status] ?? 2) || (b.run_date || '').localeCompare(a.run_date || '') ||
  (a.rank ?? 99) - (b.rank ?? 99) || (b.created_at || '').localeCompare(a.created_at || ''))

class OfficeStore {
  state = {
    proposals: [],
    radar: null,       // estado real de Radar (programación, investigación en curso, costos)
    radarTasks: [],    // tareas persistentes de Parri y Tefi creadas al aprobar propuestas
    connected: false,
    agents: [],
    jobs: [],
    stats: null,
    settings: { paused: false, voice: null },
    vozCredits: null,
    agentStates: deriveAgentStates([], []),
  }
  listeners = new Set()

  subscribe = (fn) => { this.listeners.add(fn); return () => this.listeners.delete(fn) }
  getSnapshot = () => this.state

  set(patch) {
    const next = { ...this.state, ...patch }
    if (patch.jobs || patch.agents) next.agentStates = deriveAgentStates(next.jobs, next.agents)
    this.state = next
    this.listeners.forEach((fn) => fn())
    if (patch.jobs || patch.agents) bus.emit('states', next.agentStates)
    if (patch.settings) bus.emit('settings', next.settings)
    if (patch.radar) bus.emit('radar-status', next.radar)
  }

  connect() {
    const scheme = location.protocol === 'https:' ? 'wss' : 'ws'
    const ws = new WebSocket(`${scheme}://${location.host}/ws`)
    this.ws = ws
    ws.onopen = () => this.set({ connected: true })
    ws.onmessage = (e) => this.onMessage(JSON.parse(e.data))
    ws.onclose = () => {
      this.set({ connected: false })
      // En el servidor, una sesión vencida cierra el WebSocket: vuelve a la página de acceso.
      fetch('/api/acceso/estado').then((r) => r.json()).then((st) => { if (st.servidor && !st.sesion) location.href = '/acceso' }).catch(() => {})
      setTimeout(() => this.connect(), 2500)
    }
    ws.onerror = () => ws.close()
  }

  onMessage(msg) {
    if (msg.type === 'snapshot') {
      this.set({ proposals: msg.proposals || [], agents: msg.agents, jobs: msg.jobs, stats: msg.stats, settings: msg.settings, ...(msg.radar ? { radar: msg.radar } : {}) })
      this.refreshVozCredits()
      this.loadRadarTasks()
      return
    }
    if (msg.type === 'radar') {
      this.set({ proposals: sortProposals([msg.proposal, ...this.state.proposals.filter(p => p.id !== msg.proposal.id)]) })
      if (msg.event !== 'proposal.created') this.loadRadarTasks()
      bus.emit('radar-proposal', msg)
      return
    }
    if (msg.type === 'radar_status') { this.set({ radar: msg.radar }); return }
    if (msg.type === 'guion') { bus.emit('guion', msg.guion); return }
    if (msg.type === 'settings') { this.set({ settings: msg.settings }); return }
    if (msg.type === 'job' && msg.job) {
      const jobs = [msg.job, ...this.state.jobs.filter((j) => j.id !== msg.job.id)]
        .sort((a, b) => (a.created_at < b.created_at ? 1 : -1)).slice(0, 200)
      // Primero el evento (celebrar / error) y después los estados derivados
      bus.emit('job-event', { event: msg.event, job: msg.job })
      this.set({ jobs, stats: msg.stats ?? this.state.stats })
      if (msg.job.agent === 'voz' && (msg.event === 'done' || msg.event === 'error')) this.refreshVozCredits()
    }
  }

  async loadRadar() {
    const res = await fetch('/api/radar/proposals')
    if (!res.ok) throw new Error('No se pudo cargar Radar')
    this.set({ proposals: await res.json() })
  }

  async radarAction(id, action, payload) {
    const res = await fetch(`/api/radar/proposals/${encodeURIComponent(id)}/${action}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
    })
    const data = await res.json()
    if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Revisa los datos de la propuesta')
    if (data && data.payload) this.onMessage({ type: 'radar', proposal: data })
    else this.loadRadarTasks()
    return data
  }

  // ---------- Radar AI
  async api(path, method = 'GET', body) {
    const res = await fetch(path, method === 'GET' ? undefined : {
      method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}),
    })
    const data = await res.json().catch(() => ({}))
    if (!res.ok) {
      const d = data.detail
      throw new Error(typeof d === 'string' ? d : Array.isArray(d) ? d.map((x) => x.msg?.replace('Value error, ', '')).join(' · ') : 'No se pudo completar la acción')
    }
    return data
  }

  async loadRadarTasks() {
    try { this.set({ radarTasks: await this.api('/api/radar/tasks') }) } catch { /* el panel muestra lo que haya */ }
  }

  radarRun() { return this.api('/api/radar/run', 'POST') }
  async radarSettings(patch) { const st = await this.api('/api/radar/settings', 'POST', patch); this.set({ radar: st }); return st }
  radarTrends(params = {}) {
    const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v)).toString()
    return this.api('/api/radar/trends' + (q ? `?${q}` : ''))
  }
  radarRuns() { return this.api('/api/radar/runs?limit=15') }
  radarSources() { return this.api('/api/radar/sources') }
  radarManual(link) { return this.api('/api/radar/manual', 'POST', link) }
  radarReviewTrend(id, review_status) { return this.api(`/api/radar/trends/${encodeURIComponent(id)}/review`, 'POST', { review_status }) }

  async createJob(agent, task, extra = {}) {
    const res = await fetch('/api/jobs', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ agent, task, ...extra }),
    })
    const data = await res.json().catch(() => ({}))
    if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'No se pudo crear el trabajo')
    return data
  }

  async setPaused(paused) {
    const res = await fetch('/api/settings/pause', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ paused }),
    })
    if (!res.ok) throw new Error('No se pudo cambiar la pausa')
    this.set({ settings: await res.json() })
  }

  // Saldo real de créditos de Voznelya (lo consulta el backend con la clave del .env)
  async refreshVozCredits() {
    try {
      const res = await fetch('/api/voz/credits')
      this.set({ vozCredits: res.ok ? (await res.json()).credit_balance : null })
    } catch { this.set({ vozCredits: null }) }
  }

  async vozVoices() {
    const res = await fetch('/api/voz/voices')
    if (!res.ok) throw new Error('No se pudieron cargar las voces')
    return res.json()
  }

  async agentJobs(agentId) {
    const res = await fetch(`/api/agents/${agentId}/jobs`)
    if (!res.ok) throw new Error('No se pudo cargar el historial')
    return res.json()
  }
}

export const store = new OfficeStore()
export const useOffice = () => useSyncExternalStore(store.subscribe, store.getSnapshot)
