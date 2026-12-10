// Geometría isométrica 2:1 y búsqueda de caminos sobre la cuadrícula de la oficina.
export const TILE_W = 64
export const TILE_H = 32
export const COLS = 12 // eje i (hacia abajo-derecha)
export const ROWS = 10 // eje j (hacia abajo-izquierda)
export const OX = 470
export const OY = 175

export const toScreen = (i, j) => ({
  x: OX + ((i - j) * TILE_W) / 2,
  y: OY + ((i + j) * TILE_H) / 2 + TILE_H / 2,
})

export const toTile = (x, y) => {
  const a = (x - OX) / (TILE_W / 2)
  const b = (y - OY - TILE_H / 2) / (TILE_H / 2)
  return { i: Math.round((a + b) / 2), j: Math.round((b - a) / 2) }
}

export const key = (t) => `${t.i},${t.j}`
export const inside = (t) => t.i >= 0 && t.j >= 0 && t.i < COLS && t.j < ROWS

// BFS en 4 direcciones. `blocked` es un Set de claves "i,j". El destino se permite aunque esté bloqueado.
export function findPath(start, goal, blocked) {
  const s = { i: Math.min(COLS - 1, Math.max(0, start.i)), j: Math.min(ROWS - 1, Math.max(0, start.j)) }
  const gk = key(goal)
  const prev = new Map([[key(s), null]])
  const queue = [s]
  const dirs = [[1, 0], [-1, 0], [0, 1], [0, -1]]
  while (queue.length) {
    const cur = queue.shift()
    if (key(cur) === gk) break
    for (const [di, dj] of dirs) {
      const n = { i: cur.i + di, j: cur.j + dj }
      const k = key(n)
      if (!inside(n) || prev.has(k)) continue
      if (blocked.has(k) && k !== gk) continue
      prev.set(k, cur)
      queue.push(n)
    }
  }
  if (!prev.has(gk)) return null
  const path = []
  for (let t = goal; t; t = prev.get(key(t))) path.unshift(t)
  return path
}
