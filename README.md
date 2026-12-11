# EL PARRALITO AI — Etapa 4: Oficina pixel art con Radar automático

Oficina isométrica interactiva (React + Phaser 3) donde siete agentes caminan, se sientan, escriben, celebran y descansan según el **estado real** de sus tareas en el backend FastAPI (Claude API + SQLite + WebSockets).

- **Parri, Luna y Tefi AI** ejecutan tareas reales con Claude.
- **Voz** genera locuciones reales con **Voznelya**, solo cuando el mensaje empieza con la palabra de activación `p1p1`.
- **Nico** edita reels verticales 1080×1920 con tus fotos, clips, narraciones de Voz y música, renderizando en tu PC con FFmpeg (sin costo de API).
- **Guiones para grabar**: Tefi escribe qué grabar (narración + lista de tomas), tú subes un clip por toma y un botón hace la voz con Voz y el reel con Nico (ver «Guiones para grabar»).
- **Mía** se mueve por la oficina, pero aún no acepta tareas.
- **Radar AI** investiga tendencias reales cada día a las 08:00 (hora de Bolivia) y propone hasta 5 ideas de reels para aprobar (ver «Radar AI» más abajo).
- La interfaz anterior sigue disponible en **http://127.0.0.1:8000/clasico**.

## Ejecutar (Windows, PowerShell)

No necesitas Node para usar la oficina: `frontend/dist` ya viene compilado.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

`requirements.txt` incluye `python-multipart` (subidas), `Pillow` (fotos y subtítulos) e `imageio-ffmpeg` (FFmpeg empaquetado). Si ya tienes FFmpeg en el PATH, Nico usa ese; si no, usa el de `imageio-ffmpeg`. Puedes forzar uno con `FFMPEG_PATH=` en `.env`.

Crea un archivo `.env` (no `.env.example`) con tus claves privadas:

```
ANTHROPIC_API_KEY=tu_clave
ANTHROPIC_MODEL=claude-sonnet-4-5
# Tarifas para calcular el gasto (USD por millón de tokens). Ajústalas a tu modelo.
ANTHROPIC_INPUT_USD_PER_MTOK=3
ANTHROPIC_OUTPUT_USD_PER_MTOK=15
# Voz (Voznelya). Copia tu clave desde https://voznelya.site/docs ("Clave de API")
VOZNELYA_API_KEY=tu_clave
# Opcionales (estos son los valores por defecto)
VOZNELYA_VOICE_ID=TX3LPaxmHKxFdv7VOQHJ
VOZNELYA_MODEL=eleven_multilingual_v2
VOZNELYA_LANGUAGE=es
VOZ_WAKE_WORD=p1p1
# Radar AI (opcionales)
YOUTUBE_API_KEY=            # gratuita (Google Cloud → YouTube Data API v3). Sin ella, YouTube aparece «no disponible»
RADAR_CONTACT=              # correo o web de contacto que exige Wikimedia (también se puede escribir en el panel)
RADAR_TIME=08:00            # hora diaria (America/La_Paz)
RADAR_YT_DAILY_UNITS=1000   # límite propio de unidades de YouTube por día (cuota gratuita: 10.000)
RADAR_CLAUDE_MODEL=claude-haiku-5-5
RADAR_INPUT_USD_PER_MTOK=0.10
RADAR_OUTPUT_USD_PER_MTOK=0.50
```

```powershell
uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

Abre **http://127.0.0.1:8000**.

## Servidor 24/7 en Oracle Cloud (sin tu PC)

La oficina puede vivir en un servidor gratuito de Oracle Cloud (Always Free: 2 núcleos ARM, 12 GB de RAM, 200 GB) y abrirse desde cualquier lugar con HTTPS.

1. Crea la instancia: Ubuntu 24.04, forma `VM.Standard.A1.Flex` (2 OCPU, 12 GB), IP pública. En la red (Security List) abre la entrada TCP 80 y 443.
2. En «Script de cloud-init» pega `deploy/oracle-cloud-init.sh` cambiando `__CODIGO__` por un código de instalación (12 caracteres o más).
3. En unos minutos queda en `https://<ip-con-guiones>.sslip.io` (también se guarda en `DIRECCION.txt` del servidor).
4. La primera vez, la página de acceso pide el código de instalación y tu contraseña nueva (mínimo 10 caracteres). Desde ahí todo exige sesión: páginas, API, WebSocket y medios.
5. En **Ajustes** pones las claves (Claude, Voznelya, YouTube). Se prueban sin gastar (YouTube usa 1 unidad gratuita), se guardan solo en el `.env` del servidor y nunca se vuelven a mostrar.
6. **Actualizar oficina desde GitHub** (en Ajustes) hace copia de la base, `git pull`, instala dependencias si cambiaron y reinicia el servicio. No corre si hay trabajos en curso.

En el servidor: servicio `parralito` (systemd), Caddy con HTTPS automático, copia diaria de `office.db` en `respaldos_db/` (las 10 últimas). En la PC nada cambia: sin `OFICINA_SERVIDOR=1` la oficina sigue abierta en tu Wi-Fi como antes.

Oracle puede recuperar instancias Always Free que pasen 7 días casi sin uso de CPU, red y memoria; pasar la cuenta a «Pay As You Go» lo evita y sigue sin costo mientras uses solo recursos Always Free.

## Guiones para grabar (Tefi → tus clips → Voz → Nico)

1. Clic en **Tefi** → «Guiones para grabar». Elige una idea (Navidad, Amigo secreto…) o escribe la tuya, cuántos guiones (1 a 7) y la duración (15, 30 o 60 s) → **Escribir guiones con Tefi**.
   Es **una sola llamada a Claude por lote**; el costo real (tokens × tarifas de `.env`) queda en el historial de Tefi y en «Gasto hoy».
2. Tefi usa solo los datos de `contexto_parralito.md` (dirección, horario, envoltura por 2 Bs, marcas y productos). Edítalo desde «Datos de la tienda que usa Tefi» cuando cambien las marcas.
3. Abre un guion: tiene la **voz en off** (editable, con el límite de palabras para la duración) y las **tomas** en orden. Graba cada toma en vertical, sin hablar, unos segundos más de lo que indica.
4. En cada toma pulsa **Subir** (desde la PC o desde el celular en la misma Wi-Fi, con la dirección que muestra `iniciar_oficina.bat`). Se aceptan clips y fotos.
5. Con todas las tomas, escribe `p1p1` y pulsa **Producir reel**: Voz locuta la narración (créditos de Voznelya) y, al terminar, Nico arma el reel 9:16 con subtítulos (FFmpeg, US$ 0). El avance es el real de Voznelya y de FFmpeg.
6. Si cambias una toma o la duración, **Producir de nuevo** reutiliza el mismo audio sin gastar créditos ni pedir `p1p1`. Si cambias la narración, Voz la vuelve a locutar.
7. El reel queda con **Descargar MP4** y el **texto para publicar** (termina en pregunta) con botón para copiarlo.

Rutas: `GET /api/guiones`, `POST /api/guiones/escribir`, `GET|PUT /api/guiones/contexto`, `PUT /api/guiones/{id}`, `PUT /api/guiones/{id}/tomas/{n}`, `POST /api/guiones/{id}/producir`.
Si el servidor se reinicia durante una producción, el guion queda en error con aviso; producir de nuevo no repite el gasto de Voz si el audio ya estaba hecho.

## Voz con Voznelya

- Voz siempre está disponible, pero **no gasta créditos** si el mensaje no empieza con `p1p1`: el servidor lo rechaza y Voz lo avisa en un globo.
- `p1p1 Hola, bienvenidos a El Parralito…` → locuta ese texto tal cual.
- Guion de Tefi → en el resultado de Tefi pulsa **Enviar este guion a Voz** (o elígelo en «Texto a locutar»), escribe `p1p1` y envía. Claude extrae solo la voz en off del guion, sin inventar texto, y Voznelya la convierte en audio.
- Mientras Voznelya trabaja, Voz se sienta y escribe; el globo y el panel muestran la etapa y el porcentaje **que informa Voznelya**.
- Al terminar, Voz celebra y el panel muestra el reproductor, **Descargar MP3**, los créditos gastados y el texto locutado. Si falla, muestra el error de Voznelya.
- Los audios se guardan en `media/audio/<id>.mp3` y quedan en el historial. `GET /api/media/audio` los lista para que Nico los use después.
- La barra superior muestra tu saldo real de créditos de Voznelya.

La herramienta «voznelya» conectada a Claude Desktop es un servidor MCP local: sirve para Claude, no para tu backend. Por eso FastAPI llama directamente a la API REST documentada (`api.voznelya.site`, cabecera `xi-api-key`) desde `services/voice.py`. La clave nunca llega al navegador.

## Nico: editor de reels

1. Haz clic en Nico → pestaña **Reel con fotos**.
2. Arrastra fotos (JPG, PNG, WEBP, máx. 25 MB) y clips (MP4, MOV, WEBM, máx. 500 MB y 10 min). Se validan por contenido real, no solo por la extensión.
3. Ordena las escenas (↑ ↓ ✕) y elige movimiento (zoom, paneo, auto) y encuadre (llenar o ajustar con fondo desenfocado). Para clips puedes elegir el segundo de inicio.
4. Elige duración (15, 30 o 60 s) y transición. El formato es vertical 9:16, 1080×1920, 30 fps.
5. Narración: elige un audio terminado de Voz. Los subtítulos usan el **SRT de Voznelya** (marcas de tiempo reales) cuando existe; en audios antiguos sin SRT, el texto se **alinea con las pausas reales del audio** detectadas por FFmpeg.
6. Música opcional: súbela marcando que tienes derechos o licencia. La voz baja la música automáticamente (ducking) y el volumen es ajustable.
7. **Generar reel**: Nico camina a su escritorio, edita y muestra el avance real de FFmpeg; al terminar celebra y el panel muestra el reproductor y **Descargar MP4**.

Atajos: en un guion de Tefi → **Enviar guion a Nico** (queda como referencia); en una narración de Voz → **Enviar narración a Nico**.

Archivos: subidas en `media/uploads/`, videos y miniaturas en `media/video/`. Cada proyecto guarda en SQLite su configuración (`spec`), duración real, tiempo de render, método de subtítulos y costo (US$ 0). Los renders se hacen de uno en uno para no saturar la PC.

Seguridad: FFmpeg se ejecuta sin shell, solo con opciones de listas cerradas y rutas generadas por el servidor; ningún texto del usuario entra en los filtros (los subtítulos se dibujan como imágenes).

### Generar con IA gratis (Google Flow, manual)

No usa APIs de pago, no gasta tokens de Claude y no automatiza Flow:

1. Nico → pestaña **Generar con IA gratis**.
2. Sube o elige la foto del producto, describe el movimiento y elige cámara, escenario, luz, ritmo, audio e idioma.
3. El prompt se arma al instante con plantillas locales (`frontend/src/flowPrompt.js`); puedes editarlo.
4. **Copiar prompt** y **Abrir Google Flow** (https://flow.google.com/). El prompt queda guardado en SQLite (`flow_prompts`).
5. En Flow, con tu cuenta, genera el video a partir de la foto y descarga el MP4.
6. **Importar MP4 de Flow**: se valida, se previsualiza, queda vinculado al prompt y se añade solo como escena del reel actual (con la etiqueta «IA · Flow»).
7. En **Reel con fotos** combínalo con otros clips, narración de Voz, subtítulos y música, y genera el reel. El spec del reel registra qué clips vienen de Flow.

El uso de Flow depende de tu cuenta de Google y de los créditos que Google te asigne.

## Radar AI: tendencias automáticas (Etapa 4)

Haz clic en **Radar AI** (el robot con antena junto a la pared derecha) para abrir su panel.

**Qué hace cada investigación** (manual con **Investigar ahora** o automática a las 08:00):

1. Consulta fuentes gratuitas y oficiales, con tiempo límite de 15 s, 2 MB máximo, 2 intentos y caché de 3 h en SQLite:
   | Fuente | Estado | Notas |
   |---|---|---|
   | Google Trends «Trending now» Bolivia (RSS oficial) | Funciona | Búsquedas aproximadas (p. ej. «2000+») y noticias relacionadas. |
   | Wikipedia en español: más leídos del día | Requiere un contacto | Visitas reales del día anterior; interés hispanohablante, no solo Bolivia. La política de Wikimedia exige un correo o web en el User-Agent (sin él responde 403): escríbelo en el panel de Radar → «Fuentes verificables» o en `RADAR_CONTACT`. Solo se envía a Wikimedia. |
   | YouTube Data API v3 | Requiere `YOUTUBE_API_KEY` gratuita | Lista oficial de populares en Bolivia (1 unidad) + 7 búsquedas temáticas de videos cortos (regalos, emprendimientos, moda, accesorios, belleza, gastronomía, hecho a mano; 100 unidades cada una) + estadísticas (1 unidad por 50 videos) ≈ 702 de las 10.000 unidades diarias gratuitas. Resultados guardados 20 h (repetir el mismo día no gasta), límite propio diario configurable (`RADAR_YT_DAILY_UNITS`, 1000 por defecto) y datos de YouTube borrados a los 30 días. La clave se pega en el panel de Radar → «Fuentes verificables» (solo desde la propia PC): se prueba con 1 unidad y se guarda en `.env` sin tocar las demás líneas. |
   | Calendario local de fechas especiales | Funciona | Fechas comerciales y feriados de Bolivia y Tarija: son oportunidades, no tendencias. |
   | TikTok Creative Center / Instagram | No disponible | Sin acceso automático autorizado: registra enlaces a mano en el panel (Radar no los abre). |
2. Distingue el tipo de señal: tendencia de búsqueda (Google), popular en YouTube Bolivia (lista oficial), resultado de búsqueda temática (no es tendencia por sí solo)… Solo marca **«tendencia verificada»** lo que aparece en 2 fuentes independientes (p. ej. una tendencia de Google que también está en títulos de videos de YouTube) o se repite 2 días en una lista oficial.
3. Une duplicados (también entre fuentes), clasifica por categoría, marca temas sensibles (política, muertes, combustible, crisis…) y no los propone.
4. Calcula una **puntuación interna 0–100 explicable**: relevancia comercial (35) + actualidad (25) + facilidad de producción (20) + evidencia (20). Es una estimación de Radar: **no mide viralidad**.
5. Compara con días anteriores («nuevo hoy» / «visto N días») y no repite propuestas de los últimos 7 días.
6. Elige hasta 5 propuestas (puntuación ≥ 40, máximo 2 por fuente y por categoría) con gancho de 3 s, idea, duración, tipo, dificultad, riesgos de derechos y categorías compatibles. **Nunca inventa productos, precios ni marcas**: quedan como «por confirmar con el inventario».

**Programación**: una investigación diaria a las 08:00 America/La_Paz, con bloqueo en SQLite (no se duplica con `--reload` ni con varios procesos), una sola recuperación si el servidor estaba apagado a esa hora, y hasta 2 reintentos (cada 20 min) si fallan todas las fuentes. Se puede activar o desactivar desde el panel. **Solo funciona si la PC y el servidor están encendidos.**

**Costos**: la investigación básica no usa IA (US$ 0). El análisis con Claude está **desactivado** por defecto; si lo activas (con autorización explícita) hace como máximo una llamada por investigación para redactar las propuestas ya elegidas, registra tokens y costo reales y se detiene al agotar el presupuesto diario configurable. Radar nunca llama a Voznelya, Veo, Kling, Higgsfield ni otros generadores.

**Aprobación**: al aprobar una propuesta se guarda quién y cuándo, Parri recibe una tarea persistente (objetivo, descripción, evidencia, productos por confirmar) y Tefi recibe un borrador local del guion con campos entre corchetes. El guion se revisa y aprueba en el panel de Tefi; «Escribir con Claude» solo se ejecuta si lo autorizas. Enviar a Voz o Nico sigue siendo una acción aparte (Voz necesita `p1p1`).

Pruebas automáticas (sin internet ni gastos): `python -m unittest tests.test_radar tests.test_radar_auto`.
Sprite de Radar: `python tools/make_radar_sprite.py` lo vuelve a generar.

## Qué hace la oficina

| Evento real del backend | Animación |
|---|---|
| Trabajo creado (`queued`) | El agente deja lo que hace, camina a su escritorio, se sienta y piensa |
| Claude procesando (`working`) | Escribe en la computadora; globo con la tarea |
| Claude terminó (`done`) | Celebra; el resultado aparece en el panel; luego va a descansar |
| Falló (`error`) | Aviso visual de error; el mensaje queda en el historial |
| Sin tareas | Descansa en los sillones o pasea (no muestra trabajo) |

Panel lateral: tarea actual, asignar tarea, historial por agente, resultado con tokens, costo y duración, botón copiar. Barra superior: trabajando/terminados/errores, gasto de hoy y total, y **Pausar asignaciones** (los trabajos en curso terminan; los nuevos reciben 423).

No hay porcentajes de progreso: la API de Claude no los informa para este flujo.

## Cambios en el backend (compatibles con la Etapa 2)

- Se conservan todos los endpoints anteriores.
- Nuevos: `GET /api/agents/{id}/jobs`, `GET /api/stats`, `GET /api/settings`, `POST /api/settings/pause`, `GET /clasico`.
- Flow: `POST /api/nico/flow/prompts`, `PUT /api/nico/flow/prompts/{id}`, `GET /api/nico/flow/prompts`, `POST /api/nico/flow/import`.
- Nico: `GET /api/nico/status`, `POST /api/nico/uploads`, `GET /api/nico/assets`, `GET /api/nico/narrations`, `POST /api/nico/reels`, `GET /api/jobs/{id}/video` (`?download=true`), `GET /api/jobs/{id}/poster`.
- Voz: `POST /api/jobs` con `agent: "voz"` (y opcionales `source_job_id`, `voice_id`), `GET /api/jobs/{id}/audio` (`?download=true` para descargar), `GET /api/media/audio`, `GET /api/voz/voices`, `GET /api/voz/credits`.
- La tabla `jobs` se amplía automáticamente (modelo, tokens, costo, inicio, fin) sin borrar datos. Nueva tabla `settings`.
- El WebSocket envía `snapshot` al conectar y `job` con el evento (`queued`, `started`, `done`, `error`).
- `services/video.py`: motor de edición local de Nico (validación de archivos, Ken Burns, transiciones, subtítulos, mezcla de audio, progreso real).
- Voz pide a Voznelya el SRT (`export_transcript`) y lo guarda junto al MP3; se desactiva con `VOZNELYA_EXPORT_TRANSCRIPT=0`.
- `services/voice.py`: cliente de Voznelya (crear locución, consultar estado, descargar MP3, voces y créditos). Reemplaza la integración directa con ElevenLabs.

## Modificar la oficina (requiere Node 18+)

```powershell
cd frontend
npm install
npm run dev      # http://localhost:5173 (usa el backend en :8000)
npm run build    # regenera frontend/dist
```

Archivos clave: `frontend/src/game/OfficeScene.js` (escenario, escritorios, sillones), `frontend/src/game/Agent.js` (comportamiento), `frontend/src/config.js` (personajes y textos).

## Sprites

`frontend/public/sprites/<agente>.png`: spritesheet de 19 frames de 96×96 con fondo transparente, en este orden:
caminar abajo ×3, izquierda ×3, derecha ×3, arriba ×3, sentarse, trabajar, hablar, pensar, celebrar, error, descansar.

Se generaron desde la hoja de referencia con `python tools/extract_sprites.py hoja.png salida/`.

## Seguridad y limitaciones

- No publiques este servidor en Internet: no tiene autenticación ni límites por usuario.
- Las claves solo van en `.env`, que está en `.gitignore`. Nunca en el navegador ni en `.env.example`.
- Si el servidor se reinicia, las tareas incompletas se marcan como error.
- El gasto se calcula con los tokens reales de cada respuesta y las tarifas de `.env`; compáralo con tu consola de Anthropic.
