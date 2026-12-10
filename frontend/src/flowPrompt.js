// Plantillas locales para preparar prompts de Google Flow (Veo). No usa Claude ni ninguna API:
// todo se arma en el navegador a partir de tus elecciones.

export const FLOW_URL = 'https://flow.google.com/'

export const FLOW_OPTIONS = {
  camera: [
    ['push_in', 'Acercamiento lento', 'slow cinematic push-in toward the product', 'acercamiento cinematográfico lento hacia el producto'],
    ['orbit', 'Giro alrededor del producto', 'smooth 180-degree orbit around the product at eye level', 'giro suave de 180 grados alrededor del producto a la altura de los ojos'],
    ['dolly', 'Desplazamiento lateral', 'gentle lateral dolly shot from left to right', 'desplazamiento lateral suave de izquierda a derecha'],
    ['tilt_up', 'De abajo hacia arriba', 'slow tilt up revealing the product from base to top', 'paneo vertical lento que revela el producto de abajo hacia arriba'],
    ['turntable', 'Cámara fija, producto girando', 'locked-off camera while the product rotates slowly on a turntable', 'cámara fija mientras el producto gira lentamente sobre una base giratoria'],
    ['macro', 'Detalles en macro', 'macro close-up gliding across textures and details, ending on the full product', 'primer plano macro recorriendo texturas y detalles, terminando en el producto completo'],
  ],
  setting: [
    ['wood', 'Mesa de madera cálida (estilo El Parralito)', 'a warm wooden table in a cozy artisan concept store with soft purple and green accents in the blurred background', 'una mesa de madera cálida en una tienda artesanal acogedora, con detalles morados y verdes desenfocados al fondo'],
    ['studio', 'Estudio limpio', 'a clean seamless studio backdrop in soft neutral tones', 'un fondo de estudio limpio y continuo en tonos neutros suaves'],
    ['brand', 'Fondo de marca morado y dorado', 'an elegant deep purple backdrop with subtle golden highlights', 'un fondo elegante morado profundo con reflejos dorados sutiles'],
    ['nature', 'Exterior natural', 'an outdoor natural setting with greenery and soft daylight', 'un entorno natural al aire libre con vegetación y luz de día suave'],
    ['home', 'Hogar / cocina', 'a bright modern home kitchen counter, lifestyle feel', 'una encimera de cocina moderna y luminosa, estilo de vida'],
  ],
  light: [
    ['soft', 'Suave de estudio', 'soft diffused studio lighting with gentle highlights', 'iluminación de estudio suave y difusa con brillos delicados'],
    ['golden', 'Hora dorada', 'warm golden-hour sunlight with long soft shadows', 'luz cálida de hora dorada con sombras largas y suaves'],
    ['window', 'Luz natural de ventana', 'natural window light from the side', 'luz natural de ventana desde un costado'],
    ['dramatic', 'Contraste dramático', 'dramatic low-key lighting with a rim light outlining the product', 'iluminación dramática de bajo perfil con luz de contorno sobre el producto'],
  ],
  pace: [
    ['calm', 'Suave y elegante', 'calm, elegant', 'calmado y elegante'],
    ['energetic', 'Dinámico', 'energetic, dynamic', 'enérgico y dinámico'],
  ],
  audio: [
    ['silent', 'Sin música ni voces (usaré la narración de Voz)', 'no music, no dialogue, no voice-over; only very subtle ambient sound', 'sin música, sin diálogos ni voz en off; solo un sonido ambiente muy sutil'],
    ['ambient', 'Ambiente natural del lugar', 'natural ambient sound that matches the scene, no dialogue', 'sonido ambiente natural acorde a la escena, sin diálogos'],
  ],
}

const pick = (list, key, lang) => {
  const row = list.find((r) => r[0] === key) || list[0]
  return lang === 'es' ? row[3] : row[2]
}

export function buildFlowPrompt(o) {
  const lang = o.lang === 'es' ? 'es' : 'en'
  const product = (o.product || '').trim()
  const brand = (o.brand || '').trim()
  const movement = (o.movement || '').trim()
  const cam = pick(FLOW_OPTIONS.camera, o.camera, lang)
  const set = pick(FLOW_OPTIONS.setting, o.setting, lang)
  const light = pick(FLOW_OPTIONS.light, o.light, lang)
  const pace = pick(FLOW_OPTIONS.pace, o.pace, lang)
  const audio = pick(FLOW_OPTIONS.audio, o.audio, lang)
  if (lang === 'es') {
    return [
      `Video publicitario vertical 9:16 de 8 segundos, fotorrealista, ritmo ${pace}.`,
      `Sujeto: exactamente el producto de la imagen de referencia${product ? ` (${product})` : ''}${brand ? `, de la marca ${brand}` : ''}. Mantén el producto idéntico a la referencia: misma forma, proporciones, colores, materiales, etiqueta, logo y textos. No lo rediseñes ni agregues textos al empaque.`,
      `Escena: ${set}.`,
      movement ? `Acción: ${movement}.` : 'Acción: el producto es el protagonista, con movimientos sutiles del entorno (luz, partículas, vapor o reflejos).',
      `Cámara: ${cam}, movimiento estable y fluido.`,
      `Iluminación: ${light}.`,
      'Estilo: anuncio premium para redes sociales de una marca artesanal local, enfoque nítido en el producto, poca profundidad de campo, texturas naturales, aspecto cinematográfico.',
      'Composición: producto centrado y completamente visible; deja el tercio inferior limpio para subtítulos.',
      `Audio: ${audio}.`,
      `Evitar: producto deformado o derretido, logo o etiqueta cambiados, textos mal escritos, productos extra, marcas de agua, texto o subtítulos en pantalla, rostros${o.hands ? '' : ', manos'}, parpadeos.`,
    ].join('\n')
  }
  return [
    `Vertical 9:16 product commercial, 8 seconds, photorealistic, ${pace} pace.`,
    `Subject: the exact product shown in the reference image${product ? ` (${product})` : ''}${brand ? ` by the brand ${brand}` : ''}. Keep the product identical to the reference: same shape, proportions, colors, materials, label, logo and text. Do not redesign it or add any text to the packaging.`,
    `Setting: ${set}.`,
    movement ? `Action (described in Spanish by the client): ${movement}.` : 'Action: the product is the hero, with subtle environmental motion (light, particles, steam or reflections).',
    `Camera: ${cam}, stabilized and smooth.`,
    `Lighting: ${light}.`,
    'Style: high-end social media ad for a local artisan brand, crisp focus on the product, shallow depth of field, natural textures, cinematic look.',
    'Composition: product centered and fully visible; keep the lower third clean for subtitles.',
    `Audio: ${audio}.`,
    `Avoid: warped or melting product, altered logo or label, misspelled text, extra products, watermarks, on-screen text or captions, faces${o.hands ? '' : ', hands'}, flicker.`,
  ].join('\n')
}
