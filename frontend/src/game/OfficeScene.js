import Phaser from 'phaser'
import { AGENTS, FRAME, FRAME_SIZE, RADAR_STATE } from '../config.js'
import { bus } from '../store.js'
import { Agent } from './Agent.js'
import { RadarBot } from './RadarBot.js'
import { COLS, ROWS, TILE_H, TILE_W, key, toScreen } from './iso.js'


// Puestos de trabajo: casilla donde se sienta cada agente (el escritorio queda a su derecha)
const STATIONS = {
  parri: { i: 5, j: 1 },
  luna: { i: 2, j: 4 },
  tefi: { i: 2, j: 7 },
  nico: { i: 5, j: 5 },
  voz: { i: 5, j: 8 },
  mia: { i: 8, j: 2 },
  radar: { i: 10, j: 1 }, // consola de Radar junto a la pared derecha (antena en la pared)
}
// Sillones de descanso
const SEATS = [{ i: 9, j: 6 }, { i: 11, j: 6 }, { i: 9, j: 8 }, { i: 11, j: 8 }]
// Lugares a los que pasean cuando no tienen tareas
const POIS = [
  { i: 1, j: 1 }, { i: 1, j: 2 }, { i: 3, j: 0 }, { i: 7, j: 0 }, { i: 0, j: 5 }, { i: 0, j: 9 },
  { i: 4, j: 3 }, { i: 7, j: 4 }, { i: 7, j: 7 }, { i: 3, j: 9 }, { i: 8, j: 9 }, { i: 10, j: 4 },
]
const WALL_H = 140
const COLORS = {
  floorA: 0xdba564, floorB: 0xc98c4c, floorLine: 0xb07a40,
  wallL: 0x2f2452, wallR: 0x3c2d66, trim: 0x6a4fa3, base: 0x7a4a2a,
  window: 0xffe9a8, frame: 0x8c5a33, rug: 0x7b4fb0, rugEdge: 0xf4c34d,
}

export class OfficeScene extends Phaser.Scene {
  constructor() { super('office') }

  preload() {
    for (const a of AGENTS) {
      this.load.spritesheet(a.id, `${import.meta.env.BASE_URL}sprites/${a.id}.png`, { frameWidth: FRAME_SIZE, frameHeight: FRAME_SIZE })
    }
    for (const p of ['desk', 'chair', 'lamp', 'plant', 'bookshelf', 'whiteboard', 'grape_sign', 'armchair']) {
      this.load.image(p, `${import.meta.env.BASE_URL}sprites/props/${p}.png`)
    }
  }

  create() {
    this.paused = false
    this.blocked = new Set()
    this.drawRoom()
    this.placeDecor()
    this.createStations()
    this.createRadarAntenna()
    this.createSeats()
    this.createAnims()

    this.agents = {}
    AGENTS.forEach((cfg, n) => {
      const start = POIS[(n * 3) % POIS.length]
      this.agents[cfg.id] = cfg.id === 'radar'
        ? new RadarBot(this, cfg, this.stations[cfg.id], STATIONS.radar, this.radarAntenna)
        : new Agent(this, cfg, this.stations[cfg.id], start)
    })

    this.selected = null
    this.firstStates = true
    const offs = [
      bus.on('states', (s) => this.applyStates(s)),
      bus.on('job-event', ({ event, job }) => this.agents[job.agent]?.onJobEvent(event, job)),
      bus.on('settings', (s) => { this.paused = !!s.paused; Object.values(this.agents).forEach((a) => a.refreshIdleBubble()) }),
      bus.on('select', (id) => this.highlight(id)),
      bus.on('say', ({ agent, text, ms }) => this.agents[agent]?.say(text, ms || 3500)),
      bus.on('radar-status', (st) => { this.agents.radar?.setRadar(st, { initial: !this.radarSeen }); this.radarSeen = true }),
    ]
    this.events.once('destroy', () => offs.forEach((off) => off()))
    bus.emit('scene-ready')
  }

  update(_t, dt) {
    const now = this.time.now
    for (const a of Object.values(this.agents)) {
      a.update(dt)
      a.tick(now)
    }
  }

  applyStates(states) {
    for (const [id, st] of Object.entries(states)) this.agents[id]?.setBackend(st, { initial: this.firstStates })
    this.firstStates = false
  }

  selectAgent(id) {
    bus.emit('select', id)
    this.agents[id]?.greet()
  }

  highlight(id) {
    this.selected = id
    for (const a of Object.values(this.agents)) a.setSelected(a.id === id)
  }

  freeSeat() {
    const free = this.seats.filter((s) => !s.occupant)
    return free.length ? free[Math.floor(Math.random() * free.length)] : null
  }

  randomPoi(id) {
    return POIS[Math.floor(Math.random() * POIS.length)]
  }

  // ---------- escenario ----------
  drawRoom() {
    const g = this.add.graphics().setDepth(-1000)
    const T = { x: toScreen(0, 0).x, y: toScreen(0, 0).y - TILE_H / 2 }
    const L = { x: T.x - (ROWS * TILE_W) / 2, y: T.y + (ROWS * TILE_H) / 2 }
    const R = { x: T.x + (COLS * TILE_W) / 2, y: T.y + (COLS * TILE_H) / 2 }

    // Paredes
    g.fillStyle(COLORS.wallL, 1).fillPoints([T, L, { x: L.x, y: L.y - WALL_H }, { x: T.x, y: T.y - WALL_H }], true)
    g.fillStyle(COLORS.wallR, 1).fillPoints([T, R, { x: R.x, y: R.y - WALL_H }, { x: T.x, y: T.y - WALL_H }], true)
    // Ladrillos sutiles en la pared derecha
    g.lineStyle(1, 0x46366f, 0.6)
    for (let k = 1; k < 7; k++) {
      const h = (WALL_H / 7) * k
      g.lineBetween(T.x, T.y - h, R.x, R.y - h)
    }
    g.lineStyle(1, 0x3a2e60, 0.6)
    for (let k = 1; k < 7; k++) {
      const h = (WALL_H / 7) * k
      g.lineBetween(T.x, T.y - h, L.x, L.y - h)
    }
    // Remate superior y zócalo
    g.lineStyle(6, COLORS.trim, 1)
    g.lineBetween(L.x, L.y - WALL_H, T.x, T.y - WALL_H)
    g.lineBetween(T.x, T.y - WALL_H, R.x, R.y - WALL_H)
    g.lineStyle(5, COLORS.base, 1)
    g.lineBetween(L.x, L.y - 2, T.x, T.y - 2)
    g.lineBetween(T.x, T.y - 2, R.x, R.y - 2)

    // Ventanas en la pared izquierda + haz de luz
    const light = this.add.graphics().setDepth(-900).setBlendMode(Phaser.BlendModes.ADD)
    for (const [t1, t2] of [[0.12, 0.3], [0.48, 0.66]]) {
      const P = (t) => ({ x: T.x + (L.x - T.x) * t, y: T.y + (L.y - T.y) * t })
      const a = P(t1), b = P(t2)
      const win = [
        { x: a.x, y: a.y - 112 }, { x: b.x, y: b.y - 112 }, { x: b.x, y: b.y - 42 }, { x: a.x, y: a.y - 42 },
      ]
      g.fillStyle(COLORS.frame, 1).fillPoints(win.map((p, i) => ({ x: p.x + (i < 2 ? 0 : 0), y: p.y + (i < 2 ? -4 : 4) })), true)
      g.fillStyle(COLORS.window, 1).fillPoints(win, true)
      g.lineStyle(3, COLORS.frame, 1)
      const mid = (p, q) => ({ x: (p.x + q.x) / 2, y: (p.y + q.y) / 2 })
      g.lineBetween(mid(win[0], win[1]).x, mid(win[0], win[1]).y, mid(win[3], win[2]).x, mid(win[3], win[2]).y)
      g.lineBetween(mid(win[0], win[3]).x, mid(win[0], win[3]).y, mid(win[1], win[2]).x, mid(win[1], win[2]).y)
      // persiana
      g.lineStyle(1, 0xd9b77a, 0.8)
      for (let k = 1; k < 4; k++) g.lineBetween(win[0].x, win[0].y + 7 * k, win[1].x, win[1].y + 7 * k)
      const reach = { x: 5 * (TILE_W / 2), y: 5 * (TILE_H / 2) }
      light.fillStyle(0xffd27a, 0.13)
      light.fillPoints([win[3], win[2], { x: b.x + reach.x, y: b.y + reach.y }, { x: a.x + reach.x, y: a.y + reach.y }], true)
    }

    // Suelo en damero
    const floor = this.add.graphics().setDepth(-950)
    for (let i = 0; i < COLS; i++) {
      for (let j = 0; j < ROWS; j++) {
        const c = toScreen(i, j)
        const pts = [
          { x: c.x, y: c.y - TILE_H / 2 }, { x: c.x + TILE_W / 2, y: c.y },
          { x: c.x, y: c.y + TILE_H / 2 }, { x: c.x - TILE_W / 2, y: c.y },
        ]
        floor.fillStyle((i + j) % 2 ? COLORS.floorA : COLORS.floorB, 1).fillPoints(pts, true)
        floor.lineStyle(1, COLORS.floorLine, 0.35).strokePoints(pts, true)
      }
    }
    // Borde frontal del suelo (grosor)
    const B = { x: L.x + (COLS * TILE_W) / 2, y: L.y + (COLS * TILE_H) / 2 }
    floor.fillStyle(0x8a5a30, 1).fillPoints([L, B, { x: B.x, y: B.y + 12 }, { x: L.x, y: L.y + 12 }], true)
    floor.fillStyle(0x6e4626, 1).fillPoints([B, R, { x: R.x, y: R.y + 12 }, { x: B.x, y: B.y + 12 }], true)

    // Alfombra de la zona de descanso
    const rug = (i0, j0, i1, j1) => {
      const a = toScreen(i0 - 0.5, j0 - 0.5), b = toScreen(i1 + 0.5, j0 - 0.5)
      const c = toScreen(i1 + 0.5, j1 + 0.5), d = toScreen(i0 - 0.5, j1 + 0.5)
      const pts = [a, b, c, d].map((p) => ({ x: p.x, y: p.y - TILE_H / 2 }))
      floor.fillStyle(COLORS.rugEdge, 1).fillPoints(pts, true)
      const inset = pts.map((p) => ({ x: p.x + (B.x - p.x) * 0 , y: p.y }))
      floor.fillStyle(COLORS.rug, 1).fillPoints(shrink(inset, 6), true)
    }
    rug(9, 5, 11, 9)
  }

  placeDecor() {
    const at = (img, i, j, dx = 0, dy = 0, scale = 1) => {
      const p = toScreen(i, j)
      const o = this.add.image(p.x + dx, p.y + dy, img).setOrigin(0.5, 1).setScale(scale)
      o.setDepth(p.y + dy)
      this.blocked.add(key({ i, j }))
      return o
    }
    at('bookshelf', 0, 3, 0, -6)
    at('bookshelf', 0, 4, 0, -6)
    at('plant', 0, 0, 2, -4, 0.9)
    at('plant', 0, 9, 0, 0, 0.9)
    at('bookshelf', 3, 0, 0, -6)
    at('plant', 11, 0, 0, -4, 0.9)
    at('lamp', 11, 3, 0, 0, 0.9)
    at('lamp', 3, 3, 0, 0, 0.75)
    // Pizarra colgada en la pared derecha (no bloquea el paso)
    const wb = toScreen(8, 0)
    this.add.image(wb.x + 4, wb.y - 46, 'whiteboard').setOrigin(0.5, 1).setDepth(-500)
    // Letrero neón de uva en la pared izquierda
    const gs = toScreen(0, 6.6)
    const sign = this.add.image(gs.x - 8, gs.y - 60, 'grape_sign').setOrigin(0.5, 1).setDepth(-500)
    this.tweens.add({ targets: sign, alpha: 0.82, duration: 1400, yoyo: true, repeat: -1 })
    // Título pintado en la pared
    const tp = toScreen(5.1, 0)
    this.add.text(tp.x + 14, tp.y - 122, 'EL PARRALITO AI', {
      fontFamily: '"Press Start 2P", monospace', fontSize: '9px', color: '#f4c34d',
    }).setOrigin(0.5).setRotation(Math.atan2(TILE_H, TILE_W)).setDepth(-500)
  }

  createStations() {
    this.stations = {}
    for (const [id, seat] of Object.entries(STATIONS)) {
      const p = toScreen(seat.i, seat.j)
      const anchor = { x: p.x, y: p.y + 4 }
      const desk = this.add.image(anchor.x + 20, anchor.y + 1, 'desk').setOrigin(0.5, 1).setScale(0.5).setDepth(anchor.y)
      const chair = this.add.image(anchor.x - 16, anchor.y - 2, 'chair').setOrigin(0.5, 1).setScale(0.48).setDepth(anchor.y - 1)
      this.stations[id] = { seat, anchor, desk, chair }
      this.blocked.add(key({ i: seat.i + 1, j: seat.j }))
      this.blocked.add(key({ i: seat.i, j: seat.j - 1 }))
    }
  }

  // Antena parabólica de Radar en la pared derecha. Gira solo mientras hay una investigación
  // real en curso y su luz muestra el estado que informa el backend (no indica progreso).
  createRadarAntenna() {
    const base = toScreen(9.75, 0)
    const x = base.x, y = base.y - 96
    const g = this.add.graphics().setDepth(-480)
    g.fillStyle(0x1b1430, 1).fillRect(x - 4, y + 2, 8, 34)          // soporte en la pared
    g.fillStyle(0x6a4fa3, 1).fillRect(x - 2, y + 4, 4, 30)
    g.fillStyle(0x1b1430, 1).fillRoundedRect(x - 13, y + 32, 26, 9, 2)
    g.fillStyle(0x2f2452, 1).fillRoundedRect(x - 11, y + 34, 22, 5, 1)
    const dish = this.add.container(x, y).setDepth(-470)
    const d = this.add.graphics()
    d.fillStyle(0x1b1430, 1).fillEllipse(0, 0, 42, 20)
    d.fillStyle(0xf4c34d, 1).fillEllipse(0, 0, 38, 16)
    d.fillStyle(0xbe8426, 1).fillEllipse(1, 2, 24, 8)
    d.lineStyle(2, 0x1b1430, 1).lineBetween(0, 0, 0, -16)
    d.fillStyle(0xfff7df, 1).fillCircle(0, -17, 3.5)
    dish.add(d)
    const lamp = this.add.circle(x + 18, y + 36, 5, 0x9a8fb8).setStrokeStyle(2, 0x1b1430).setDepth(-460)
    let spin = null
    this.radarAntenna = {
      set: (state) => {
        lamp.setFillStyle(Phaser.Display.Color.HexStringToColor(RADAR_STATE[state]?.color || '#9a8fb8').color)
        const running = ['investigando', 'analizando', 'preparando'].includes(state)
        if (running && !spin) spin = this.tweens.add({ targets: dish, scaleX: -1, duration: 700, yoyo: true, repeat: -1, ease: 'Sine.easeInOut' })
        if (!running && spin) { spin.stop(); spin = null; dish.setScale(1) }
      },
    }
  }

  createSeats() {
    this.seats = SEATS.map((tile) => {
      const p = toScreen(tile.i, tile.j)
      const chairImg = this.add.image(p.x, p.y + 6, 'armchair').setOrigin(0.5, 1).setDepth(p.y)
      return { tile, x: p.x, y: p.y, chairImg, occupant: null }
    })
  }

  createAnims() {
    for (const a of AGENTS) {
      for (const dir of ['down', 'left', 'right', 'up']) {
        const base = FRAME[`walk_${dir}_0`]
        this.anims.create({
          key: `${a.id}-walk-${dir}`,
          frames: [0, 1, 2, 1].map((n) => ({ key: a.id, frame: base + n })),
          frameRate: 7,
          repeat: -1,
        })
      }
    }
  }
}

function shrink(pts, px) {
  const cx = pts.reduce((s, p) => s + p.x, 0) / pts.length
  const cy = pts.reduce((s, p) => s + p.y, 0) / pts.length
  return pts.map((p) => {
    const dx = p.x - cx, dy = p.y - cy
    const d = Math.hypot(dx, dy)
    return { x: p.x - (dx / d) * px * 2, y: p.y - (dy / d) * px }
  })
}
