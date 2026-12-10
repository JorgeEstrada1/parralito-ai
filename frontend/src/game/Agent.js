import Phaser from 'phaser'
import { FRAME } from '../config.js'
import { findPath, toScreen, toTile } from './iso.js'

const SPEED = 92 // px por segundo
const BUBBLE_FONT = { fontFamily: 'VT323, monospace', fontSize: '15px', color: '#2b1840', wordWrap: { width: 150 } }

const truncate = (s, n) => (s && s.length > n ? s.slice(0, n - 1) + '…' : s || '')

// Un personaje de la oficina. Su comportamiento se decide así:
//   - backend 'queued' / 'working'  -> ir al escritorio, sentarse, pensar / escribir
//   - evento 'done' en vivo          -> celebrar y luego descansar
//   - evento 'error' en vivo         -> aviso de error y luego levantarse
//   - sin trabajo                    -> descansar en un sillón o pasear (no muestra trabajo falso)
export class Agent {
  constructor(scene, cfg, station, startTile) {
    this.scene = scene
    this.cfg = cfg
    this.id = cfg.id
    this.station = station
    this.backend = { status: 'idle', job: null, enabled: false }
    this.mode = 'idle' // idle | walking | desk | resting | celebrate | error
    this.path = null
    this.onArrive = null
    this.nextIdleAt = scene.time.now + 800 + Math.random() * 2500
    this.seat = null
    this.timers = []

    const p = toScreen(startTile.i, startTile.j)
    this.shadow = scene.add.ellipse(p.x, p.y, 30, 10, 0x1a0f24, 0.28)
    this.ring = scene.add.ellipse(p.x, p.y, 44, 16).setStrokeStyle(2, 0xffe066, 1).setVisible(false)
    this.sprite = scene.add.sprite(p.x, p.y, cfg.id, FRAME.walk_down_1).setOrigin(0.5, 1)
    this.sprite.setInteractive({
      hitArea: new Phaser.Geom.Rectangle(26, 18, 44, 78),
      hitAreaCallback: Phaser.Geom.Rectangle.Contains,
      useHandCursor: true,
    })
    this.sprite.on('pointerdown', () => scene.selectAgent(this.id))
    this.label = scene.add
      .text(p.x, p.y + 4, cfg.name, {
        fontFamily: 'VT323, monospace', fontSize: '14px', color: '#fff7df',
        backgroundColor: cfg.color + 'cc', padding: { x: 4, y: 0 },
      })
      .setOrigin(0.5, 0)
    this.bubble = scene.add.container(0, 0).setDepth(9000).setVisible(false)
    this.bubbleBg = scene.add.graphics()
    this.bubbleText = scene.add.text(0, 0, '', BUBBLE_FONT)
    this.bubble.add([this.bubbleBg, this.bubbleText])
    this.bubbleUntil = 0
    this.syncAttached()
  }

  // ---------- estado del backend ----------
  setBackend(next, { initial = false } = {}) {
    const prev = this.backend
    this.backend = next
    const active = next.status === 'queued' || next.status === 'working'
    if (active) {
      if (this.mode === 'desk') this.applyDeskPose()
      else if (!(this.mode === 'walking' && this.goingToDesk)) this.goToDesk()
      return
    }
    // Sin trabajo activo
    if (this.mode === 'desk' || (this.mode === 'walking' && this.goingToDesk)) {
      if (initial || prev.status === 'idle') this.leaveDesk()
      else this.delay(400, () => { if (this.mode === 'desk' && !this.isActive()) this.leaveDesk() })
    }
    this.refreshIdleBubble()
  }

  isActive() { return this.backend.status === 'queued' || this.backend.status === 'working' }

  onJobEvent(event) {
    if (event === 'done') {
      if (this.backend.activeCount > 1) { this.say('¡Uno listo! Sigo con el siguiente.', 2500); return }
      this.celebrate()
    } else if (event === 'error') {
      this.showError()
    }
  }

  // ---------- acciones ----------
  goToDesk() {
    this.releaseSeat()
    this.goingToDesk = true
    this.say(this.backend.status === 'working' ? 'Voy a mi escritorio: Claude ya está trabajando.' : 'Voy a mi escritorio…', 0)
    this.walkTo(this.station.seat, () => {
      this.goingToDesk = false
      this.sitAtDesk()
    })
  }

  sitAtDesk() {
    this.mode = 'desk'
    this.placeAt(this.station.anchor.x - 10, this.station.anchor.y)
    this.station.chair.setVisible(false)
    this.setPose('sit')
    this.delay(380, () => { if (this.mode === 'desk') this.applyDeskPose() })
  }

  applyDeskPose() {
    if (this.mode !== 'desk') return
    const { status, job } = this.backend
    if (status === 'working') {
      this.setPose('work')
      this.placeAt(this.station.anchor.x + 2, this.station.anchor.y)
      this.station.desk.setVisible(false)
      this.startTyping()
      this.say(this.workingText(job), 0)
    } else if (status === 'queued') {
      this.stopTyping()
      this.station.desk.setVisible(true)
      this.placeAt(this.station.anchor.x - 10, this.station.anchor.y)
      this.setPose('think')
      this.say(this.cfg.queued, 0)
    }
  }

  // Texto del globo mientras trabaja: etapa y progreso reales cuando el backend los informa (Voznelya)
  workingText(job) {
    const pct = Number.isFinite(job?.progress) ? ` · ${job.progress}%` : ''
    const head = job?.stage ? `${job.stage}${pct}` : this.cfg.working
    const what = job?.narration_text || job?.task
    return `${head}\n“${truncate(what, 44)}”`
  }

  leaveDesk(after) {
    this.stopTyping()
    this.station.desk.setVisible(true)
    this.station.chair.setVisible(true)
    this.setPose('sit') // levantarse
    this.mode = 'idle'
    this.placeAt(this.station.anchor.x - 10, this.station.anchor.y)
    this.delay(300, () => {
      const p = toScreen(this.station.seat.i, this.station.seat.j)
      this.placeAt(p.x, p.y + 6)
      this.setPose('walk_down_1')
      this.hideBubble()
      this.nextIdleAt = this.scene.time.now + 600
      after?.()
    })
  }

  celebrate() {
    this.stopTyping()
    this.station.desk.setVisible(true)
    this.station.chair.setVisible(true)
    this.path = null
    this.mode = 'celebrate'
    const p = toScreen(this.station.seat.i, this.station.seat.j)
    this.placeAt(p.x, p.y + 6)
    this.setPose('celebrate')
    this.scene.tweens.add({ targets: this.sprite, y: this.sprite.y - 6, duration: 180, yoyo: true, repeat: 3 })
    this.say('¡Listo! El resultado está en el panel.', 2800)
    this.delay(2900, () => {
      if (this.mode !== 'celebrate') return
      this.mode = 'idle'
      this.setPose('walk_down_1')
      this.preferRest = true
      this.nextIdleAt = this.scene.time.now + 300
    })
  }

  showError() {
    this.stopTyping()
    this.path = null
    this.mode = 'error'
    this.station.desk.setVisible(true)
    this.station.chair.setVisible(false)
    this.placeAt(this.station.anchor.x - 10, this.station.anchor.y)
    this.setPose('error')
    this.say('Hubo un error con esta tarea. Revisa el panel.', 4000)
    this.delay(4200, () => { if (this.mode === 'error') { this.mode = 'desk'; this.leaveDesk() } })
  }

  // ---------- comportamiento libre (sin tareas) ----------
  tick(now) {
    if (now > this.bubbleUntil && this.bubbleUntil > 0) this.hideBubble()
    if (this.mode !== 'idle' || now < this.nextIdleAt || this.isActive()) return
    const seat = this.scene.freeSeat()
    if (seat && (this.preferRest || Math.random() < 0.55)) {
      this.preferRest = false
      seat.occupant = this.id
      this.seat = seat
      this.walkTo(seat.tile, () => this.rest())
    } else {
      const poi = this.scene.randomPoi(this.id)
      this.walkTo(poi, () => {
        this.mode = 'idle'
        this.setPose('walk_down_1')
        this.nextIdleAt = this.scene.time.now + 3500 + Math.random() * 5000
      })
    }
  }

  rest() {
    this.mode = 'resting'
    this.seat.chairImg.setVisible(false)
    this.placeAt(this.seat.x, this.seat.y + 8)
    this.setPose('rest')
    this.refreshIdleBubble()
    this.delay(12000 + Math.random() * 14000, () => {
      if (this.mode !== 'resting') return
      this.releaseSeat()
      this.mode = 'idle'
      this.setPose('walk_down_1')
      this.nextIdleAt = this.scene.time.now + 500
    })
  }

  releaseSeat() {
    if (!this.seat) return
    this.seat.chairImg.setVisible(true)
    this.seat.occupant = null
    const p = toScreen(this.seat.tile.i, this.seat.tile.j)
    this.placeAt(p.x, p.y)
    this.seat = null
  }

  refreshIdleBubble() {
    if (this.isActive()) return
    if (this.id === 'parri' && this.scene.paused) this.say('Asignaciones en pausa', 0)
    else if (this.bubbleUntil === 0) this.hideBubble()
  }

  greet() {
    if (this.isActive() || this.mode === 'celebrate' || this.mode === 'error') return
    const text = !this.backend.enabled ? `Hola, soy ${this.cfg.name}. ${this.cfg.greet || ''}`
      : this.cfg.hint ? `Hola, soy ${this.cfg.name}. ${this.cfg.hint}` : `Hola, soy ${this.cfg.name}. ¡Asígname una tarea!`
    this.say(text, 3000)
  }

  // ---------- movimiento ----------
  walkTo(tile, onArrive) {
    const start = toTile(this.sprite.x, this.sprite.y)
    const path = findPath(start, tile, this.scene.blocked)
    this.mode = 'walking'
    this.onArrive = onArrive
    this.path = path ? path.slice(1).map((t) => toScreen(t.i, t.j)) : [toScreen(tile.i, tile.j)]
    if (!this.path.length) this.arrive()
  }

  arrive() {
    this.path = null
    this.sprite.anims.stop()
    const cb = this.onArrive
    this.onArrive = null
    cb?.()
  }

  update(dt) {
    if (this.path && this.path.length) {
      const target = this.path[0]
      const dx = target.x - this.sprite.x
      const dy = target.y - this.sprite.y
      const dist = Math.hypot(dx, dy)
      const step = (SPEED * dt) / 1000
      const dir = dy < -0.1 ? 'up' : dx > 0 ? 'right' : dx < 0 ? 'left' : 'down'
      const anim = `${this.id}-walk-${dir}`
      if (this.sprite.anims.currentAnim?.key !== anim || !this.sprite.anims.isPlaying) this.sprite.play(anim)
      if (dist <= step) {
        this.placeAt(target.x, target.y)
        this.path.shift()
        if (!this.path.length) this.arrive()
      } else {
        this.placeAt(this.sprite.x + (dx / dist) * step, this.sprite.y + (dy / dist) * step)
      }
    }
    this.syncAttached()
  }

  // ---------- utilidades visuales ----------
  setPose(name) {
    this.sprite.anims.stop()
    this.sprite.setFrame(FRAME[name])
  }

  placeAt(x, y) {
    this.sprite.setPosition(x, y)
    this.syncAttached()
  }

  syncAttached() {
    const { x, y } = this.sprite
    this.sprite.setDepth(y + (this.mode === 'desk' || this.mode === 'error' ? 2 : 0))
    this.shadow.setPosition(x, y - 2).setDepth(y - 1)
    this.ring.setPosition(x, y - 2).setDepth(y - 1)
    this.label.setPosition(x, y + 3).setDepth(8000)
    if (this.bubble.visible) this.bubble.setPosition(Math.round(x - this.bubbleW / 2), Math.round(y - 104 - this.bubbleH))
  }

  say(text, ms) {
    if (!text) return this.hideBubble()
    this.bubbleText.setText(text)
    const w = Math.min(166, this.bubbleText.width + 14)
    const h = this.bubbleText.height + 8
    this.bubbleW = w
    this.bubbleH = h
    this.bubbleText.setPosition(7, 3)
    const g = this.bubbleBg
    g.clear()
    g.fillStyle(0x2b1840, 1).fillRoundedRect(-2, -2, w + 4, h + 4, 7)
    g.fillStyle(0xfff7df, 1).fillRoundedRect(0, 0, w, h, 6)
    g.fillStyle(Phaser.Display.Color.HexStringToColor(this.cfg.color).color, 1).fillRect(0, h - 3, w, 3)
    g.fillStyle(0x2b1840, 1).fillTriangle(w / 2 - 7, h + 1, w / 2 + 7, h + 1, w / 2, h + 10)
    g.fillStyle(0xfff7df, 1).fillTriangle(w / 2 - 5, h - 1, w / 2 + 5, h - 1, w / 2, h + 7)
    this.bubble.setVisible(true)
    this.bubbleUntil = ms ? this.scene.time.now + ms : 0
    this.syncAttached()
  }

  hideBubble() {
    this.bubble.setVisible(false)
    this.bubbleUntil = 0
  }

  setSelected(on) { this.ring.setVisible(on) }

  startTyping() {
    if (this.typing) return
    this.typing = this.scene.tweens.add({ targets: this.sprite, scaleY: 0.985, duration: 130, yoyo: true, repeat: -1 })
  }

  stopTyping() {
    this.typing?.stop()
    this.typing = null
    this.sprite.setScale(1)
  }

  delay(ms, fn) { this.scene.time.delayedCall(ms, fn) }
}
