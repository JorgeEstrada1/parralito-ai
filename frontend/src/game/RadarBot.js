import { RADAR_STATE } from '../config.js'
import { Agent } from './Agent.js'

const RUNNING = ['investigando', 'analizando', 'preparando']
// Lugares cercanos a su consola por los que patrulla cuando descansa
const PATROL = [{ i: 9, j: 1 }, { i: 10, j: 3 }, { i: 8, j: 0 }, { i: 9, j: 4 }]

// Radar AI: robot flotante. A diferencia del resto, su estado no sale de la cola de trabajos
// sino del estado real de la investigación que envía el backend ('radar_status').
//   investigando / preparando -> en su consola, escribiendo (globo con el paso real: «paso 2 de 7»)
//   analizando                -> en su consola, pensando
//   esperando aprobación      -> junto a la consola con el globo «…» del sprite
//   error                     -> junto a la consola con el aviso «!»
//   terminado / descansando   -> celebra al terminar en vivo y luego descansa o patrulla
export class RadarBot extends Agent {
  constructor(scene, cfg, station, startTile, antenna) {
    super(scene, cfg, station, startTile)
    this.antenna = antenna
    this.radar = null
    station.chair.setVisible(false) // flota: no usa silla
  }

  // La cola de trabajos no mueve a Radar (sus trabajos son solo registros de costo)
  setBackend(next) { this.backend = next }
  onJobEvent() {}
  isActive() { return RUNNING.includes(this.radar?.state) }
  state() { return this.radar?.state || 'descansando' }

  setRadar(st, { initial = false } = {}) {
    const prev = this.radar?.state
    this.radar = st
    const state = st.state
    this.antenna?.set(state)
    if (RUNNING.includes(state)) {
      if (this.mode === 'desk') this.applyDeskPose()
      else if (!(this.mode === 'walking' && this.goingToDesk)) this.goToDesk()
      return
    }
    const wasWorking = this.mode === 'desk' || (this.mode === 'walking' && this.goingToDesk)
    if (wasWorking) {
      this.goingToDesk = false
      this.path = null
      this.stopTyping()
      if (!initial && RUNNING.includes(prev)) return state === 'error' ? this.showError() : this.celebrate()
      this.mode = 'idle'
    }
    if (prev !== state && ['waiting', 'resting', 'idle'].includes(this.mode)) {
      this.mode = 'idle'
      this.nextIdleAt = this.scene.time.now + 200
    }
    if (!initial && prev && prev !== state) {
      if (state === 'error') this.say(this.errorText(), 5000)
      if (state === 'esperando') this.say(`${st.pending_proposals} propuesta${st.pending_proposals === 1 ? '' : 's'} esperando tu aprobación`, 5000)
    }
  }

  errorText() {
    const e = this.radar?.last_run?.error || 'La última investigación falló.'
    return e.length > 70 ? e.slice(0, 69) + '…' : e
  }

  goToDesk() {
    this.goingToDesk = true
    this.say('¡A investigar!', 0)
    this.walkTo(this.station.seat, () => {
      this.goingToDesk = false
      this.sitAtDesk()
    })
  }

  sitAtDesk() {
    this.mode = 'desk'
    this.placeAt(this.station.anchor.x - 8, this.station.anchor.y)
    this.setPose('sit')
    this.delay(300, () => this.applyDeskPose())
  }

  applyDeskPose() {
    if (this.mode !== 'desk' || !this.isActive()) return
    const st = this.radar
    this.placeAt(this.station.anchor.x - 8, this.station.anchor.y)
    if (st.state === 'analizando') {
      this.stopTyping()
      this.setPose('think')
    } else {
      this.setPose('work')
      this.startTyping()
    }
    const r = st.running || {}
    const step = Number.isFinite(r.step_total) && r.step_total ? `\npaso ${r.step_done} de ${r.step_total}` : ''
    this.say(`${r.stage_label || RADAR_STATE[st.state].label}${step}`, 0)
  }

  celebrate() {
    super.celebrate()
    this.station.chair.setVisible(false)
    this.say(this.radar?.pending_proposals ? '¡Listo! Propuestas en el panel de Radar.' : '¡Investigación terminada!', 3000)
  }

  showError() {
    super.showError()
    this.say(this.errorText(), 5000)
  }

  leaveDesk(after) {
    super.leaveDesk(after)
    this.station.chair.setVisible(false)
  }

  tick(now) {
    if (now > this.bubbleUntil && this.bubbleUntil > 0) this.hideBubble()
    if (this.mode !== 'idle' || now < this.nextIdleAt || this.isActive()) return
    const state = this.state()
    if (state === 'esperando' || state === 'error') {
      this.walkTo(this.station.seat, () => {
        this.mode = 'waiting'
        this.placeAt(this.station.anchor.x - 8, this.station.anchor.y)
        this.setPose(state === 'error' ? 'error' : 'talk')
      })
      return
    }
    if (Math.random() < 0.6) {
      this.walkTo(this.station.seat, () => this.rest())
    } else {
      const poi = PATROL[Math.floor(Math.random() * PATROL.length)]
      this.walkTo(poi, () => {
        this.mode = 'idle'
        this.setPose('walk_down_1')
        this.nextIdleAt = this.scene.time.now + 3000 + Math.random() * 4000
      })
    }
  }

  rest() {
    this.mode = 'resting'
    this.placeAt(this.station.anchor.x - 8, this.station.anchor.y)
    this.setPose('rest')
    this.delay(14000 + Math.random() * 12000, () => {
      if (this.mode !== 'resting') return
      this.mode = 'idle'
      this.setPose('walk_down_1')
      this.nextIdleAt = this.scene.time.now + 500
    })
  }

  refreshIdleBubble() {}

  greet() {
    if (this.isActive()) return
    const st = this.radar
    const label = RADAR_STATE[this.state()].label
    const next = st?.auto && st?.next_run_local ? ` Próxima investigación: ${st.next_run_local}.` : st && !st.auto ? ' Investigación automática desactivada.' : ''
    this.say(`Radar AI · ${label}.${next}`, 3500)
  }
}
