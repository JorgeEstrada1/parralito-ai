// Equipo de EL PARRALITO AI. Los textos de actividad solo se muestran cuando el
// backend informa un estado real (queued / working) para ese agente.
export const AGENTS = [
  { id: 'parri', name: 'Parri', role: 'Director de operaciones', color: '#b57cf0',
    queued: 'Revisando la tarea…', working: 'Planificando con Claude…' },
  { id: 'luna', name: 'Luna', role: 'Recepcionista', color: '#f07ac4',
    queued: 'Leyendo la consulta…', working: 'Redactando respuesta…' },
  { id: 'tefi', name: 'Tefi AI', role: 'Guionista creativa', color: '#f4c34d',
    queued: 'Pensando el gancho…', working: 'Escribiendo guion…' },
  { id: 'nico', name: 'Nico', role: 'Editor de videos', color: '#ef5b5b',
    queued: 'Revisando material…', working: 'Editando reel…',
    hint: 'Pásame fotos, clips y una narración de Voz: armo el reel.' },
  { id: 'voz', name: 'Voz', role: 'Locutor IA', color: '#62adf0',
    queued: 'Preparando la locución…', working: 'Grabando con Voznelya…',
    hint: 'Escribe la palabra de activación y lo que quieres que locute.' },
  { id: 'mia', name: 'Mía', role: 'Diseñadora', color: '#a96be0',
    queued: 'Buscando referencias…', working: 'Diseñando portada…', pending: 'Su integración de diseño llega en la Etapa 3.', greet: 'Mis herramientas de diseño llegan en la Etapa 3.' },
  // Radar no usa la cola de trabajos: su estado real llega por WebSocket ('radar_status')
  { id: 'radar', name: 'Radar AI', role: 'Investigador de tendencias', color: '#3fc1a5',
    queued: 'Preparando la investigación…', working: 'Investigando tendencias…',
    hint: 'Investigo tendencias reales cada día a las 08:00. Tócame para ver el panel.' },
]

// Estados visibles de Radar (los calcula el backend)
export const RADAR_STATE = {
  descansando: { label: 'Descansando', color: '#9a8fb8' },
  investigando: { label: 'Investigando', color: '#62adf0' },
  analizando: { label: 'Analizando', color: '#b57cf0' },
  preparando: { label: 'Preparando propuestas', color: '#f4c34d' },
  esperando: { label: 'Esperando aprobación', color: '#f07ac4' },
  terminado: { label: 'Trabajo terminado', color: '#5fd38d' },
  error: { label: 'Error', color: '#ef5b5b' },
}

export const AGENT_BY_ID = Object.fromEntries(AGENTS.map((a) => [a.id, a]))

// Orden de frames en cada spritesheet (tools/extract_sprites.py)
export const FRAMES = [
  'walk_down_0', 'walk_down_1', 'walk_down_2',
  'walk_left_0', 'walk_left_1', 'walk_left_2',
  'walk_right_0', 'walk_right_1', 'walk_right_2',
  'walk_up_0', 'walk_up_1', 'walk_up_2',
  'sit', 'work', 'talk', 'think', 'celebrate', 'error', 'rest',
]
export const FRAME = Object.fromEntries(FRAMES.map((f, i) => [f, i]))
export const FRAME_SIZE = 96

export const STATUS_LABEL = {
  idle: 'Disponible', queued: 'En cola', working: 'Trabajando', done: 'Terminado', error: 'Error', pending: 'Próximamente',
}
