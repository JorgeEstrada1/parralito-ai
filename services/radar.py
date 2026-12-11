"""Radar AI: investigación diaria de tendencias, propuestas y flujo de aprobación (SQLite).

- La recolección, el filtrado y la puntuación son locales (Python). Claude es opcional,
  desactivado por defecto, máximo una llamada por investigación y con presupuesto diario.
- Nunca llama a generadores de audio, imagen o video.
- Programación diaria 08:00 America/La_Paz con bloqueo en SQLite: aunque haya varios procesos
  (uvicorn --reload o varios workers) solo uno puede tener una investigación «running».
"""
import asyncio
import json
import logging
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from urllib.parse import urlparse
from uuid import uuid4

from fastapi import HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator

from services import radar_analysis as analysis
from services import radar_sources as sources

log = logging.getLogger('radar')

try:
    from zoneinfo import ZoneInfo
    LA_PAZ = ZoneInfo('America/La_Paz')
except Exception:  # Windows sin el paquete tzdata: Bolivia es UTC-4 todo el año (sin horario de verano)
    LA_PAZ = timezone(timedelta(hours=-4), 'BOT')
try:  # la cuota de YouTube se renueva a medianoche, hora del Pacífico
    PACIFIC = ZoneInfo('America/Los_Angeles')
except Exception:
    PACIFIC = timezone(timedelta(hours=-8), 'PST')
YT_FREE_QUOTA = 10000
YT_DEFAULT_LIMIT = int(os.getenv('RADAR_YT_DAILY_UNITS', '1000'))
LOCAL_HOSTS = {'127.0.0.1', '::1', 'localhost'}
GOOGLE_KEY_RE = re.compile(r'AIza[0-9A-Za-z_-]{35}')

RUN_TIME = os.getenv('RADAR_TIME', '08:00')
TICK_SECONDS = 30
HEARTBEAT_SECONDS = 15
STALE_SECONDS = 120
MAX_ATTEMPTS = 3            # 1 programada + 2 reintentos
RETRY_MINUTES = 20
MIN_SCORE = 40              # puntuación interna mínima para proponer
MAX_PROPOSALS = 5
CLAUDE_MODEL = os.getenv('RADAR_CLAUDE_MODEL', 'claude-haiku-5-5')
# Tarifas USD por millón de tokens de Claude Haiku 5.5 (prompts ≤100K), según platform.claude.com/docs/en/about-claude/pricing (11/2026)
CLAUDE_IN = float(os.getenv('RADAR_INPUT_USD_PER_MTOK', '0.10'))
CLAUDE_OUT = float(os.getenv('RADAR_OUTPUT_USD_PER_MTOK', '0.50'))
CLAUDE_MAX_TOKENS = 1500
DEFAULT_BUDGET = '0.02'

STATE_LABEL = {'descansando': 'Descansando', 'investigando': 'Investigando', 'analizando': 'Analizando',
               'preparando': 'Preparando propuestas', 'esperando': 'Esperando aprobación',
               'terminado': 'Trabajo terminado', 'error': 'Error'}

SEED_ID = 'regalos-por-presupuesto-v1'
SEED = {
    'title': 'Regalos por presupuesto', 'origin': 'propuesta_editorial',
    'trend_verified': False, 'evidence': [], 'duration_seconds': 30,
    'brief': 'Reel con tres opciones de regalo de diferentes emprendedores de EL PARRALITO, según presupuesto.',
    'products': [], 'missing_data': ['Tres productos disponibles', 'Emprendedor de cada producto', 'Precio y moneda confirmados', 'Presupuestos y material autorizado'],
}
DRAFT = '''BORRADOR LOCAL · 30 segundos · pendiente de inventario y revisión humana
0–4 s | Gancho
Voz: ¿Buscas un regalo? Empecemos por tu presupuesto.
Pantalla: Regalos por presupuesto.
4–11 s | Opción 1
Imagen: [PRODUCTO 1 / EMPRENDEDOR 1 / MATERIAL AUTORIZADO].
Voz: Para [PRESUPUESTO 1], conoce [PRODUCTO 1].
Pantalla: [PRECIO Y MONEDA CONFIRMADOS 1].
11–18 s | Opción 2
Imagen: [PRODUCTO 2 / EMPRENDEDOR 2 / MATERIAL AUTORIZADO].
Voz: Si tu presupuesto es [PRESUPUESTO 2], mira [PRODUCTO 2].
Pantalla: [PRECIO Y MONEDA CONFIRMADOS 2].
18–25 s | Opción 3
Imagen: [PRODUCTO 3 / EMPRENDEDOR 3 / MATERIAL AUTORIZADO].
Voz: Y para [PRESUPUESTO 3], esta opción: [PRODUCTO 3].
Pantalla: [PRECIO Y MONEDA CONFIRMADOS 3].
25–30 s | Cierre
Voz: Cuéntanos tu presupuesto y te ayudamos a elegir en EL PARRALITO.
Pantalla: Consulta opciones y disponibilidad.
No publicar hasta confirmar productos, precios y permisos. No se afirma viralidad.'''


def clock() -> datetime:
    """Hora actual en UTC (las pruebas la reemplazan)."""
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f+00:00')


def lapaz(dt: datetime | None = None) -> datetime:
    return (dt or clock()).astimezone(LA_PAZ)


def slot_for(day: date) -> datetime:
    h, m = (int(x) for x in RUN_TIME.split(':'))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=LA_PAZ)


def redact(text: str) -> str:
    return re.sub(r'(key|token|api_key)=[^&\s]+', r'\1=***', str(text or ''))


# ---------------------------------------------------------------- modelos de entrada
class Review(BaseModel):
    approved: bool = False
    reviewer: str = Field(min_length=1, max_length=100)
    revision: int = Field(ge=1)


class DraftEdit(BaseModel):
    draft: str = Field(min_length=20, max_length=15000)
    revision: int = Field(ge=1)


class Discard(BaseModel):
    reviewer: str = Field(min_length=1, max_length=100)
    revision: int = Field(ge=1)
    note: str = Field(default='', max_length=300)


class RadarSettings(BaseModel):
    auto: bool | None = None
    claude_enabled: bool | None = None
    authorize_spend: bool = False      # obligatorio para activar Claude
    budget_usd: float | None = Field(default=None, ge=0, le=5)
    contact: str | None = Field(default=None, max_length=120)  # correo o web para el User-Agent de Wikimedia ('' lo borra)
    yt_daily_units: int | None = Field(default=None, ge=0, le=9000)  # límite propio de unidades de YouTube por día

    @field_validator('contact')
    @classmethod
    def valid_contact(cls, v):
        if v is None:
            return v
        v = v.strip()
        if v and not sources.valid_contact(v):
            raise ValueError('Contacto inválido: escribe un correo (nombre@dominio.com) o una web https://…')
        return v


class ManualLink(BaseModel):
    title: str = Field(min_length=3, max_length=120)
    url: str = Field(min_length=10, max_length=500)
    platform: str = Field(pattern=r'^(TikTok|Instagram|YouTube Shorts|Facebook|Otro)$')
    category: str = Field(default='general', max_length=30)
    notes: str = Field(default='', max_length=300)

    @field_validator('url')
    @classmethod
    def valid_url(cls, v):
        u = urlparse(v.strip())
        if u.scheme not in ('http', 'https') or not u.hostname or ' ' in v.strip() or u.username or u.password:
            raise ValueError('URL inválida: usa un enlace http(s) completo.')
        return v.strip()

    @field_validator('category')
    @classmethod
    def valid_category(cls, v):
        if v not in analysis.CATEGORY_LABEL:
            raise ValueError('Categoría desconocida.')
        return v


class YoutubeKey(BaseModel):
    key: str = Field(min_length=30, max_length=60)


class _NoCache:
    def get(self, url, hours):
        return None

    def put(self, url, body):
        pass


def write_env_value(path, name, value):
    """Escribe o reemplaza una sola variable en .env sin tocar las demás líneas (escritura atómica)."""
    data = path.read_bytes() if path.exists() else b''
    nl = b'\r\n' if b'\r\n' in data else b'\n'
    lines = data.split(nl) if data else []
    pattern = re.compile(rb'^\s*' + re.escape(name.encode()) + rb'\s*=')
    new_line = f'{name}={value}'.encode()
    out, placed = [], False
    for line in lines:
        if pattern.match(line):
            if not placed:
                out.append(new_line)
                placed = True
            continue  # quita duplicados de la misma variable
        out.append(line)
    if not placed:
        if out and out[-1] == b'':
            out.insert(len(out) - 1, new_line)
        else:
            out.append(new_line)
            out.append(b'')
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(nl.join(out))
    os.replace(tmp, path)


class TrendReview(BaseModel):
    review_status: str = Field(pattern=r'^(sin_revisar|revisada|descartada)$')


class ClaudeAuthorization(BaseModel):
    authorized: bool = False
    reviewer: str = Field(min_length=1, max_length=100)
    revision: int = Field(ge=1)


# ---------------------------------------------------------------- servicio
class RadarService:
    def __init__(self, app, db_factory, now, send_all, broadcast, is_paused, hooks=None):
        self.app, self.db_factory, self.now = app, db_factory, now
        self.send_all, self.broadcast, self.is_paused = send_all, broadcast, is_paused
        self.hooks = hooks or {}
        self.loop_task = None
        self.tasks = set()
        self._routes()

    # ---------- base de datos
    @contextmanager
    def db(self):
        connection = self.db_factory()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def setting(self, c, key, default):
        row = c.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
        return row['value'] if row else default

    def put_setting(self, c, key, value):
        c.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, value))

    # ---------- cuota de APIs externas
    def api_day(self, api):
        return (clock().astimezone(PACIFIC) if api == 'youtube' else lapaz()).date().isoformat()

    def api_used(self, api):
        with self.db() as c:
            row = c.execute('SELECT units, calls FROM radar_api_usage WHERE day=? AND api=?', (self.api_day(api), api)).fetchone()
        return {'units': row['units'] if row else 0, 'calls': row['calls'] if row else 0}

    def api_limit(self, api):
        with self.db() as c:
            value = self.setting(c, 'radar_yt_daily_units', str(YT_DEFAULT_LIMIT))
        return max(0, min(9000, int(value)))

    def add_api_units(self, api, units):
        with self.db() as c:
            c.execute('INSERT INTO radar_api_usage(day,api,units,calls) VALUES(?,?,?,1) ON CONFLICT(day,api) DO UPDATE SET '
                      'units=units+excluded.units, calls=calls+1', (self.api_day(api), api, units))

    def youtube_status(self):
        used = self.api_used('youtube')
        return {'configured': bool(os.getenv('YOUTUBE_API_KEY', '').strip()), 'units_today': used['units'], 'calls_today': used['calls'],
                'daily_limit': self.api_limit('youtube'), 'free_quota': YT_FREE_QUOTA, 'quota_day': self.api_day('youtube'),
                'resets': 'medianoche del Pacífico (03:00–04:00 en Bolivia)',
                'per_run_units': 1 + len(sources.YT_TOPICS) * sources.YT_SEARCH_COST + 2}

    def load_contact(self, c):
        """Contacto para Wikimedia: el del panel (SQLite) o, si no hay, RADAR_CONTACT de .env."""
        sources.CONTACT['value'] = self.setting(c, 'radar_contact', '') or os.getenv('RADAR_CONTACT', '').strip()

    def initialize(self):
        with self.db() as c:
            c.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)')
            c.execute('''CREATE TABLE IF NOT EXISTS radar_proposals (
                id TEXT PRIMARY KEY, payload TEXT NOT NULL, status TEXT NOT NULL,
                draft TEXT NOT NULL DEFAULT '', revision INTEGER NOT NULL DEFAULT 1,
                proposal_approved_by TEXT, proposal_approved_at TEXT,
                script_approved_by TEXT, script_approved_at TEXT,
                parri_job_id TEXT, tefi_job_id TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)''')
            have = {r['name'] for r in c.execute('PRAGMA table_info(radar_proposals)')}
            for col in ('run_id', 'run_date', 'rank', 'fingerprint', 'discarded_by', 'discarded_at', 'decision_note'):
                if col not in have:
                    c.execute(f'ALTER TABLE radar_proposals ADD COLUMN {col} {"INTEGER" if col == "rank" else "TEXT"}')
            c.execute('''CREATE TABLE IF NOT EXISTS radar_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT, proposal_id TEXT NOT NULL,
                event TEXT NOT NULL, revision INTEGER NOT NULL, actor TEXT NOT NULL,
                created_at TEXT NOT NULL)''')
            c.execute('''CREATE TABLE IF NOT EXISTS radar_runs (
                id TEXT PRIMARY KEY, kind TEXT NOT NULL, run_date TEXT NOT NULL, attempt INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL, stage TEXT, stage_label TEXT, step_done INTEGER DEFAULT 0, step_total INTEGER DEFAULT 0, progress INTEGER DEFAULT 0,
                started_at TEXT NOT NULL, finished_at TEXT, heartbeat_at TEXT, requested_by TEXT,
                sources_ok INTEGER DEFAULT 0, sources_failed INTEGER DEFAULT 0, sources_unavailable INTEGER DEFAULT 0,
                trends_found INTEGER DEFAULT 0, trends_new INTEGER DEFAULT 0, trends_sensitive INTEGER DEFAULT 0,
                proposals_created INTEGER DEFAULT 0, used_claude INTEGER DEFAULT 0, model TEXT,
                input_tokens INTEGER DEFAULT 0, output_tokens INTEGER DEFAULT 0, cost_usd REAL DEFAULT 0,
                error TEXT, notes TEXT)''')
            # Un solo «running» en toda la base: bloqueo entre procesos
            c.execute("CREATE UNIQUE INDEX IF NOT EXISTS radar_one_running ON radar_runs(status) WHERE status='running'")
            # Una ejecución programada por día e intento
            c.execute("CREATE UNIQUE INDEX IF NOT EXISTS radar_sched_attempt ON radar_runs(run_date, attempt) WHERE kind!='manual'")
            c.execute('''CREATE TABLE IF NOT EXISTS radar_sources (
                id TEXT PRIMARY KEY, name TEXT, platform TEXT, kind TEXT, docs_url TEXT, terms TEXT,
                last_status TEXT, last_error TEXT, last_ok_at TEXT, last_checked_at TEXT, last_items INTEGER)''')
            for s in sources.SOURCES:
                c.execute('INSERT OR IGNORE INTO radar_sources(id) VALUES(?)', (s['id'],))
                c.execute('UPDATE radar_sources SET name=?,platform=?,kind=?,docs_url=?,terms=? WHERE id=?',
                          (s['name'], s['platform'], s['kind'], s['docs'], s['terms'], s['id']))
            c.execute('''CREATE TABLE IF NOT EXISTS radar_run_sources (
                run_id TEXT NOT NULL, source_id TEXT NOT NULL, status TEXT NOT NULL, items INTEGER DEFAULT 0,
                error TEXT, checked_at TEXT, PRIMARY KEY(run_id, source_id))''')
            c.execute('CREATE TABLE IF NOT EXISTS radar_cache (key TEXT PRIMARY KEY, fetched_at TEXT NOT NULL, body TEXT NOT NULL)')
            c.execute('''CREATE TABLE IF NOT EXISTS radar_trends (
                id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, run_date TEXT NOT NULL, run_id TEXT,
                source_id TEXT NOT NULL, platform TEXT, title TEXT NOT NULL, url TEXT, published_at TEXT, fetched_at TEXT,
                region TEXT, category TEXT, description TEXT, evidence TEXT, metrics TEXT, confidence TEXT,
                score INTEGER, score_breakdown TEXT, sensitive TEXT, also_in TEXT, first_seen TEXT, seen_days INTEGER DEFAULT 1,
                review_status TEXT NOT NULL DEFAULT 'sin_revisar', notes TEXT, created_at TEXT, updated_at TEXT,
                UNIQUE(run_date, fingerprint))''')
            c.execute('CREATE INDEX IF NOT EXISTS radar_trends_fp ON radar_trends(fingerprint)')
            have = {r['name'] for r in c.execute('PRAGMA table_info(radar_trends)')}
            for col, typ in (('signal', 'TEXT'), ('verified', 'INTEGER DEFAULT 0'), ('query', 'TEXT'), ('channel', 'TEXT'),
                             ('query_category', 'TEXT'), ('language_ok', 'INTEGER'), ('commercial_hits', 'TEXT')):
                if col not in have:
                    c.execute(f'ALTER TABLE radar_trends ADD COLUMN {col} {typ}')
            # Consumo de cuota de APIs externas por día de la API (YouTube: se renueva a medianoche del Pacífico)
            c.execute('CREATE TABLE IF NOT EXISTS radar_api_usage (day TEXT NOT NULL, api TEXT NOT NULL, units INTEGER NOT NULL DEFAULT 0, '
                      'calls INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(day, api))')
            c.execute('''CREATE TABLE IF NOT EXISTS agent_tasks (
                id TEXT PRIMARY KEY, proposal_id TEXT NOT NULL, agent TEXT NOT NULL, kind TEXT NOT NULL,
                title TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL, job_id TEXT,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(proposal_id, agent, kind))''')
            c.execute('INSERT OR IGNORE INTO radar_proposals(id,payload,status,created_at,updated_at) VALUES(?,?,?,?,?)',
                      (SEED_ID, json.dumps(SEED, ensure_ascii=False), 'pending_approval', self.now(), self.now()))
            self.load_contact(c)
            # Tareas de Parri/Tefi para propuestas ya aprobadas antes de esta versión
            for row in c.execute("SELECT * FROM radar_proposals WHERE status IN ('draft_review','script_approved')").fetchall():
                self._create_tasks(c, self.decode(row), row['proposal_approved_at'] or self.now())

    # ---------- utilidades
    def decode(self, row):
        result = dict(row)
        result['payload'] = json.loads(result['payload'])
        return result

    def proposals(self):
        with self.db() as c:
            return [self.decode(r) for r in c.execute(
                "SELECT * FROM radar_proposals ORDER BY CASE status WHEN 'pending_approval' THEN 0 WHEN 'draft_review' THEN 1 ELSE 2 END, "
                "COALESCE(run_date,'') DESC, COALESCE(rank,99), created_at DESC LIMIT 60")]

    def get(self, c, proposal_id):
        row = c.execute('SELECT * FROM radar_proposals WHERE id=?', (proposal_id,)).fetchone()
        if not row:
            raise HTTPException(404, 'Propuesta no encontrada')
        return self.decode(row)

    def check(self, row, revision, status):
        if row['revision'] != revision or row['status'] != status:
            raise HTTPException(409, 'La propuesta cambió. Recarga y revisa la versión actual.')
        if self.is_paused():
            raise HTTPException(423, 'La oficina está en pausa.')

    def event(self, c, row, kind, actor):
        c.execute('INSERT INTO radar_events(proposal_id,event,revision,actor,created_at) VALUES(?,?,?,?,?)',
                  (row['id'], kind, row['revision'] + 1, actor, self.now()))

    async def notify(self, proposal_id, kind):
        with self.db() as c:
            row = self.get(c, proposal_id)
        await self.send_all({'type': 'radar', 'event': kind, 'proposal': row})
        await self.push_status()
        return row

    async def push_status(self):
        try:
            await self.send_all({'type': 'radar_status', 'radar': self.status()})
        except Exception as exc:  # el WebSocket nunca debe romper una investigación
            log.warning('No se pudo enviar el estado de Radar: %s', type(exc).__name__)

    def run_row(self, row):
        if not row:
            return None
        r = dict(row)
        r['notes'] = json.loads(r['notes']) if r.get('notes') else []
        return r

    # ---------- programación
    def _due(self, c, now_utc):
        """¿Toca una investigación programada? Devuelve (kind, run_date, attempt) o None."""
        if self.setting(c, 'radar_auto', '1') != '1':
            return None
        local = lapaz(now_utc)
        slot = slot_for(local.date())
        if local < slot:
            return None
        run_date = local.date().isoformat()
        done = c.execute("SELECT 1 FROM radar_runs WHERE run_date=? AND status IN ('done','partial') AND started_at>=?",
                         (run_date, iso(slot))).fetchone()
        if done:
            return None
        rows = c.execute("SELECT * FROM radar_runs WHERE run_date=? AND kind!='manual' ORDER BY attempt", (run_date,)).fetchall()
        if any(r['status'] == 'running' for r in rows) or len(rows) >= MAX_ATTEMPTS:
            return None
        if rows:
            last = rows[-1]
            wait = 1 if last['status'] == 'interrupted' else RETRY_MINUTES
            finished = datetime.fromisoformat(last['finished_at'] or last['started_at'])
            if now_utc < finished + timedelta(minutes=wait):
                return None
            return 'retry', run_date, len(rows) + 1
        kind = 'scheduled' if local - slot <= timedelta(minutes=15) else 'catchup'
        return kind, run_date, 1

    def next_run(self, c, now_utc):
        if self.setting(c, 'radar_auto', '1') != '1':
            return None
        local = lapaz(now_utc)
        today = slot_for(local.date())
        if local < today:
            return today
        if self._due(c, now_utc):
            return local  # pendiente: se ejecuta en el próximo ciclo (≤30 s)
        rows = c.execute("SELECT * FROM radar_runs WHERE run_date=? AND kind!='manual' ORDER BY attempt", (local.date().isoformat(),)).fetchall()
        done = c.execute("SELECT 1 FROM radar_runs WHERE run_date=? AND status IN ('done','partial') AND started_at>=?",
                         (local.date().isoformat(), iso(today))).fetchone()
        if rows and not done and len(rows) < MAX_ATTEMPTS and rows[-1]['status'] != 'running':
            last = rows[-1]
            wait = 1 if last['status'] == 'interrupted' else RETRY_MINUTES
            return datetime.fromisoformat(last['finished_at'] or last['started_at']).astimezone(LA_PAZ) + timedelta(minutes=wait)
        return slot_for(local.date() + timedelta(days=1))

    def reap(self, now_utc):
        """Marca como interrumpidas las investigaciones cuyo proceso dejó de dar señales."""
        limit = iso(now_utc - timedelta(seconds=STALE_SECONDS))
        with self.db() as c:
            n = c.execute("UPDATE radar_runs SET status='interrupted', stage=NULL, finished_at=?, "
                          "error='El servidor se detuvo o reinició durante la investigación.' "
                          "WHERE status='running' AND COALESCE(heartbeat_at, started_at) < ?", (iso(now_utc), limit)).rowcount
        return n

    def claim(self, kind, requested_by, run_date=None, attempt=1):
        now_utc = clock()
        run_id = str(uuid4())
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            if c.execute("SELECT 1 FROM radar_runs WHERE status='running'").fetchone():
                return None
            if kind != 'manual':
                due = self._due(c, now_utc)
                if not due or due[1] != run_date or due[2] != attempt:
                    return None
            else:
                run_date = lapaz(now_utc).date().isoformat()
                attempt = 1
            try:
                c.execute('INSERT INTO radar_runs(id,kind,run_date,attempt,status,stage,started_at,heartbeat_at,requested_by) '
                          'VALUES(?,?,?,?,?,?,?,?,?)',
                          (run_id, kind, run_date, attempt, 'running', 'investigando', iso(now_utc), iso(now_utc), requested_by))
            except sqlite3.IntegrityError:
                return None
        return run_id

    async def tick(self):
        """Un ciclo del programador. Devuelve el id de la investigación ejecutada (o None)."""
        now_utc = clock()
        if self.reap(now_utc):
            await self.push_status()
        if self.is_paused():
            return None
        with self.db() as c:
            due = self._due(c, now_utc)
        if not due:
            return None
        kind, run_date, attempt = due
        run_id = self.claim(kind, 'programador', run_date, attempt)
        if run_id:
            await self.execute(run_id)
        return run_id

    async def _loop(self):
        await asyncio.sleep(5)
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.error('Error en el programador de Radar: %s', redact(f'{type(exc).__name__}: {exc}'))
            await asyncio.sleep(TICK_SECONDS)

    def start(self):
        if os.getenv('RADAR_SCHEDULER', '1') == '0' or self.loop_task:
            return
        self.loop_task = asyncio.create_task(self._loop())

    async def stop(self):
        tasks = [t for t in [self.loop_task, *self.tasks] if t]
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.loop_task = None

    # ---------- investigación
    def _step(self, run_id, stage, label, done, total):
        """Avance real: pasos completados / pasos totales (sin porcentajes inventados)."""
        with self.db() as c:
            c.execute('UPDATE radar_runs SET stage=?, stage_label=?, step_done=?, step_total=?, progress=?, heartbeat_at=? WHERE id=?',
                      (stage, label, done, total, round(done * 100 / max(total, 1)), iso(clock()), run_id))

    async def _heartbeat(self, run_id):
        while True:
            await asyncio.sleep(HEARTBEAT_SECONDS)
            with self.db() as c:
                c.execute("UPDATE radar_runs SET heartbeat_at=? WHERE id=? AND status='running'", (iso(clock()), run_id))

    def _finish(self, run_id, status, **fields):
        fields = {'status': status, 'finished_at': iso(clock()), 'stage': None, **fields}
        if 'notes' in fields:
            fields['notes'] = json.dumps(fields['notes'], ensure_ascii=False)
        sets = ','.join(f'{k}=?' for k in fields)
        with self.db() as c:
            c.execute(f'UPDATE radar_runs SET {sets} WHERE id=?', (*fields.values(), run_id))

    async def execute(self, run_id):
        hb = asyncio.create_task(self._heartbeat(run_id))
        try:
            await self._pipeline(run_id)
        except asyncio.CancelledError:
            self._finish(run_id, 'interrupted', error='Investigación interrumpida porque el servidor se detuvo.')
            raise
        except Exception as exc:
            log.exception('Radar: error interno en la investigación %s', run_id)
            self._finish(run_id, 'error', error='Error interno de Radar (' + type(exc).__name__ + '). Revisa la consola del servidor.')
        finally:
            hb.cancel()
            await self.push_status()

    def start_manual(self, requested_by='oficina'):
        run_id = self.claim('manual', requested_by)
        if not run_id:
            return None
        task = asyncio.create_task(self.execute(run_id))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return run_id

    class _Cache:
        def __init__(self, svc):
            self.svc = svc

        @staticmethod
        def key(url):
            return sha256(url.encode()).hexdigest()  # la clave de la URL (p. ej. de YouTube) no se guarda

        def get(self, url, hours):
            with self.svc.db() as c:
                row = c.execute('SELECT * FROM radar_cache WHERE key=?', (self.key(url),)).fetchone()
            if row and clock() - timedelta(hours=hours) < datetime.fromisoformat(row['fetched_at']) <= clock() + timedelta(minutes=5):
                return row['body']
            return None

        def put(self, url, body):
            with self.svc.db() as c:
                c.execute('INSERT INTO radar_cache(key,fetched_at,body) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET fetched_at=excluded.fetched_at, body=excluded.body',
                          (self.key(url), iso(clock()), body))

        notes = None

        def note(self, msg):
            self.notes = (self.notes or []) + [sources.clean(msg, 300)]

        def units_left(self, api):
            return self.svc.api_limit(api) - self.svc.api_used(api)['units']

        def add_units(self, api, units):
            self.svc.add_api_units(api, units)

    async def _pipeline(self, run_id):
        cache = self._Cache(self)
        now_utc = clock()
        today = lapaz(now_utc).date()
        run_date = today.isoformat()
        notes = []
        with self.db() as c:
            self.load_contact(c)
            claude_on = self.setting(c, 'radar_claude', '0') == '1'
            budget = float(self.setting(c, 'radar_budget_usd', DEFAULT_BUDGET))
            spent = c.execute('SELECT COALESCE(SUM(cost_usd),0) FROM radar_runs WHERE run_date=?', (run_date,)).fetchone()[0]
            # Limpieza: caché vieja y datos de YouTube de más de 30 días
            c.execute('DELETE FROM radar_cache WHERE fetched_at < ?', (iso(now_utc - timedelta(days=2)),))
            c.execute("DELETE FROM radar_trends WHERE source_id LIKE 'youtube%' AND fetched_at < ?", (iso(now_utc - timedelta(days=30)),))
            old_day = (today - timedelta(days=30)).isoformat()
            for row in c.execute("SELECT id, payload FROM radar_proposals WHERE run_date < ? AND payload LIKE '%\"YouTube\"%'", (old_day,)).fetchall():
                pl = json.loads(row['payload'])
                if pl.get('metrics'):
                    pl['metrics'] = {}
                    c.execute('UPDATE radar_proposals SET payload=? WHERE id=?', (json.dumps(pl, ensure_ascii=False), row['id']))
        auto = [s for s in sources.SOURCES if s['kind'] != 'manual']
        total = len(auto) + 3 + (1 if claude_on else 0)
        done = 0
        collected, ok, failed, unavailable = [], 0, 0, 0

        for src in auto:
            self._step(run_id, 'investigando', f'Consultando {src["name"]}', done, total)
            await self.push_status()
            available, why = sources.source_available(src)
            status, items, error = 'unavailable', [], why
            if available:
                try:
                    items = await sources.CONNECTORS[src['id']](cache, today)
                    status = 'cached' if items and all(i.get('from_cache') for i in items) else 'ok'
                    error = None
                except sources.SourceError as exc:
                    status, error = 'error', redact(str(exc))
                except Exception as exc:
                    log.warning('Fuente %s: %s', src['id'], redact(f'{type(exc).__name__}: {exc}'))
                    status, error = 'error', 'Error inesperado al leer la fuente.'
            if status in ('ok', 'cached'):
                ok += 1
                for it in items:
                    it['source_name'] = src['name']
                collected += items
            elif status == 'error':
                failed += 1
                notes.append(f'{src["name"]}: {error}')
            else:
                unavailable += 1
            stamp = iso(clock())
            with self.db() as c:
                c.execute('INSERT OR REPLACE INTO radar_run_sources(run_id,source_id,status,items,error,checked_at) VALUES(?,?,?,?,?,?)',
                          (run_id, src['id'], status, len(items), error, stamp))
                c.execute('UPDATE radar_sources SET last_status=?, last_error=?, last_checked_at=?, last_items=?, '
                          'last_ok_at=CASE WHEN ? IN (\'ok\',\'cached\') THEN ? ELSE last_ok_at END WHERE id=?',
                          (status, error, stamp, len(items), status, stamp, src['id']))
            done += 1

        # Enlaces registrados manualmente (TikTok, Instagram…) en los últimos 3 días
        with self.db() as c:
            manual = c.execute("SELECT * FROM radar_trends WHERE source_id='manual' AND run_date>=? AND review_status!='descartada'",
                               ((today - timedelta(days=2)).isoformat(),)).fetchall()
        for m in manual:
            collected.append({'source_id': 'manual', 'platform': m['platform'], 'title': m['title'], 'url': m['url'],
                              'published_at': None, 'region': m['region'] or 'Sin dato', 'category': m['category'],
                              'description': m['description'] or 'Enlace registrado manualmente (Radar no lo verifica).',
                              'evidence': json.loads(m['evidence'] or '[]'), 'metrics': {}, 'text_for_rules': m['title'],
                              'source_name': 'Registro manual'})

        notes += cache.notes or []
        if not collected:
            self._finish(run_id, 'error', sources_ok=ok, sources_failed=failed, sources_unavailable=unavailable,
                         step_done=done, notes=notes or ['Ninguna fuente devolvió datos.'],
                         error='No se obtuvieron datos de ninguna fuente. No se inventan tendencias: vuelve a intentar más tarde.')
            return

        # ---- análisis local
        self._step(run_id, 'analizando', f'Analizando {len(collected)} hallazgos', done, total)
        await self.push_status()
        merged = analysis.merge_duplicates(collected)
        corroborated = analysis.corroborate(merged)
        if corroborated:
            notes.append(f'{corroborated} tendencias aparecen también en videos de YouTube (corroboradas).')
        stored, new_count, sensitive_count = [], 0, 0
        stamp = iso(clock())
        with self.db() as c:
            for it in merged:
                cat, _hits, local, sensitive = analysis.classify(it)
                prev = c.execute('SELECT COUNT(DISTINCT run_date) n, MIN(run_date) first FROM radar_trends WHERE fingerprint=? AND run_date<?',
                                 (it['fingerprint'], run_date)).fetchone()
                seen_days = (prev['n'] or 0) + 1
                first_seen = prev['first'] or run_date
                total_score, breakdown, confidence = analysis.score(it, cat, local, seen_days, now_utc)
                it.update(category=cat, local=local, sensitive=sensitive, seen_days=seen_days, first_seen=first_seen,
                          score=total_score, score_breakdown=breakdown, confidence=confidence,
                          commercial_hits=analysis.commercial_evidence(it, cat))
                it['verified'] = analysis.is_verified(it)
                it['signal'] = analysis.SIGNAL.get(it['source_id'], it['platform'])
                new_count += first_seen == run_date
                sensitive_count += bool(sensitive)
                existing = c.execute('SELECT id FROM radar_trends WHERE run_date=? AND fingerprint=?', (run_date, it['fingerprint'])).fetchone()
                it['id'] = existing['id'] if existing else str(uuid4())
                values = (run_id, it['source_id'], it['platform'], it['title'], it.get('url'), it.get('published_at'), stamp,
                          it.get('region'), cat, it.get('description'), json.dumps(it.get('evidence', []), ensure_ascii=False),
                          json.dumps(it.get('metrics', {}), ensure_ascii=False), confidence, total_score,
                          json.dumps(breakdown, ensure_ascii=False), json.dumps(sensitive, ensure_ascii=False),
                          json.dumps(it.get('also_in', []), ensure_ascii=False), first_seen, seen_days, stamp,
                          it['signal'], int(it['verified']), it.get('query'), it.get('channel'), it.get('query_category'),
                          it.get('language_ok'), json.dumps(it['commercial_hits'], ensure_ascii=False))
                if existing:
                    c.execute('UPDATE radar_trends SET run_id=?,source_id=?,platform=?,title=?,url=?,published_at=?,fetched_at=?,region=?,category=?,'
                              'description=?,evidence=?,metrics=?,confidence=?,score=?,score_breakdown=?,sensitive=?,also_in=?,first_seen=?,'
                              'seen_days=?,updated_at=?,signal=?,verified=?,query=?,channel=?,query_category=?,language_ok=?,commercial_hits=? WHERE id=?',
                              (*values, it['id']))
                else:
                    c.execute('INSERT INTO radar_trends(run_id,source_id,platform,title,url,published_at,fetched_at,region,category,description,'
                              'evidence,metrics,confidence,score,score_breakdown,sensitive,also_in,first_seen,seen_days,updated_at,signal,verified,query,channel,'
                              'query_category,language_ok,commercial_hits,id,fingerprint,run_date,created_at) '
                              'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', (*values, it['id'], it['fingerprint'], run_date, stamp))
                stored.append(it)
        done += 1

        # ---- selección local de hasta 5 propuestas (diversidad de fuentes y categorías)
        self._step(run_id, 'preparando', 'Eligiendo las mejores oportunidades', done, total)
        await self.push_status()
        # Una tendencia ya propuesta en los últimos 7 días (pendiente o aprobada) ocupa su lugar y no se repite;
        # si fue descartada, deja el lugar al siguiente hallazgo.
        picked, chosen, per_source, per_cat, skipped, generals = [], [], {}, {}, [], 0
        with self.db() as c:
            for it in sorted(stored, key=lambda x: -x['score']):
                if len(chosen) >= MAX_PROPOSALS:
                    break
                if it['sensitive'] or it['score'] < MIN_SCORE:
                    continue
                if it['category'] == 'videojuegos' or it.get('language_ok') is False:
                    continue
                if it['source_id'] not in ('calendar_bo', 'manual') and not it['commercial_hits']:
                    continue
                if per_source.get(it['source_id'], 0) >= 2 or per_cat.get(it['category'], 0) >= 2:
                    continue
                # Como máximo 1 propuesta de interés general (deportes, juegos, entretenimiento…) por investigación;
                # el resto, de categorías con relevancia comercial para la tienda.
                general = analysis.RELEVANCE.get(it['category'], 8) < 25 and it['category'] != 'fechas'
                if general and generals >= 1:
                    continue
                if any(analysis.similar(it['title'], x['title']) for x in chosen):
                    continue  # p. ej. «Black Friday» (calendario) y «black friday ofertas» (Google Trends)
                prev = c.execute('SELECT run_date, status FROM radar_proposals WHERE fingerprint=? AND run_date>=? ORDER BY run_date DESC LIMIT 1',
                                 (it['fingerprint'], (today - timedelta(days=7)).isoformat())).fetchone()
                if prev and prev['status'] == 'discarded':
                    skipped.append(f'«{it["title"]}» se descartó el {prev["run_date"]}: no se vuelve a proponer.')
                    continue
                if prev:
                    skipped.append(f'«{it["title"]}» ya está propuesta desde el {prev["run_date"]} (no se duplica).')
                else:
                    picked.append(it)
                chosen.append(it)
                generals += general
                per_source[it['source_id']] = per_source.get(it['source_id'], 0) + 1
                per_cat[it['category']] = per_cat.get(it['category'], 0) + 1
        proposals = {it['fingerprint']: analysis.local_proposal(it) for it in picked}
        done += 1

        # ---- Claude opcional: una sola llamada para redactar las propuestas elegidas
        usage = {}
        if claude_on:
            self._step(run_id, 'analizando', 'Redactando propuestas con Claude (una llamada)', done, total)
            await self.push_status()
            usage = await self._claude(picked, proposals, budget, spent, notes)
            done += 1
        elif picked:
            notes.append('Análisis con Claude desactivado: propuestas redactadas con reglas locales (costo US$ 0).')

        # ---- guardar propuestas
        self._step(run_id, 'preparando', f'Guardando {len(proposals)} propuestas', done, total)
        await self.push_status()
        created = 0
        stamp_now = self.now()
        with self.db() as c:
            for rank, it in enumerate(picked, start=1):
                pid = f'radar-{run_date}-{it["fingerprint"]}'
                cur = c.execute('INSERT OR IGNORE INTO radar_proposals(id,payload,status,created_at,updated_at,run_id,run_date,rank,fingerprint) '
                                'VALUES(?,?,?,?,?,?,?,?,?)',
                                (pid, json.dumps(proposals[it['fingerprint']], ensure_ascii=False), 'pending_approval', stamp_now, stamp_now,
                                 run_id, run_date, rank, it['fingerprint']))
                created += cur.rowcount
        done += 1
        if not picked:
            notes.append('Ningún hallazgo reunió los criterios de puntuación, idioma y relevancia comercial.')
        notes += skipped
        unavailable_names = [s['name'] for s in auto if not sources.source_available(s)[0]]
        if unavailable_names:
            notes.append('No disponibles: ' + ', '.join(unavailable_names) + '. TikTok e Instagram: solo registro manual de enlaces.')
        status = 'done' if failed == 0 else 'partial'
        self._finish(run_id, status, sources_ok=ok, sources_failed=failed, sources_unavailable=unavailable,
                     trends_found=len(stored), trends_new=new_count, trends_sensitive=sensitive_count,
                     proposals_created=created, step_done=done, step_total=total, progress=100, notes=notes, **usage)
        for pid in [f'radar-{run_date}-{it["fingerprint"]}' for it in picked]:
            with self.db() as c:
                row = c.execute('SELECT * FROM radar_proposals WHERE id=?', (pid,)).fetchone()
            if row:
                await self.send_all({'type': 'radar', 'event': 'proposal.created', 'proposal': self.decode(row)})

    async def _claude(self, picked, proposals, budget, spent, notes):
        key = (self.hooks.get('claude_key') or (lambda: ''))()
        if not picked:
            return {}
        if not key:
            notes.append('Claude activado pero falta ANTHROPIC_API_KEY: se usó solo el análisis local.')
            return {}
        content = analysis.claude_payload(picked)
        est = (len(content) / 2.5 + 600) * CLAUDE_IN / 1e6 + CLAUDE_MAX_TOKENS * CLAUDE_OUT / 1e6  # tope estimado de la llamada
        if spent + est > budget:
            notes.append(f'Presupuesto diario de Claude agotado (gastado US$ {spent:.4f} de US$ {budget:.4f}): se usó solo el análisis local.')
            return {}
        try:
            client = self.hooks['claude_client']()
            res = await client.messages.create(model=CLAUDE_MODEL, max_tokens=CLAUDE_MAX_TOKENS, system=analysis.CLAUDE_SYSTEM,
                                               messages=[{'role': 'user', 'content': content}])
        except Exception as exc:
            log.warning('Radar: Claude no respondió: %s', type(exc).__name__)
            notes.append('Claude no respondió (' + type(exc).__name__ + '): se usó solo el análisis local.')
            return {}
        u = getattr(res, 'usage', None)
        tin, tout = getattr(u, 'input_tokens', 0) or 0, getattr(u, 'output_tokens', 0) or 0
        cost = (tin * CLAUDE_IN + tout * CLAUDE_OUT) / 1e6
        text = '\n'.join(x.text for x in res.content if getattr(x, 'type', '') == 'text')
        n = analysis.apply_claude(text, proposals)
        notes.append(f'Claude ({CLAUDE_MODEL}) revisó {n} propuestas: {tin} tokens de entrada, {tout} de salida, US$ {cost:.5f}.')
        # Se registra también como trabajo de Radar para que aparezca en el costo total de la oficina
        record = self.hooks.get('record_cost')
        if record:
            await record('radar', 'Análisis de tendencias con Claude (1 llamada por lote)', CLAUDE_MODEL, tin, tout, cost,
                   f'{n} propuestas redactadas. Datos de internet tratados como no confiables.')
        return {'used_claude': 1, 'model': CLAUDE_MODEL, 'input_tokens': tin, 'output_tokens': tout, 'cost_usd': cost}

    # ---------- estado para la oficina
    def status(self):
        now_utc = clock()
        today = lapaz(now_utc).date().isoformat()
        with self.db() as c:
            running = self.run_row(c.execute("SELECT * FROM radar_runs WHERE status='running' ORDER BY started_at DESC LIMIT 1").fetchone())
            last = self.run_row(c.execute("SELECT * FROM radar_runs WHERE status!='running' ORDER BY started_at DESC LIMIT 1").fetchone())
            pending = c.execute("SELECT COUNT(*) FROM radar_proposals WHERE status='pending_approval'").fetchone()[0]
            nxt = self.next_run(c, now_utc)
            auto = self.setting(c, 'radar_auto', '1') == '1'
            claude_on = self.setting(c, 'radar_claude', '0') == '1'
            budget = float(self.setting(c, 'radar_budget_usd', DEFAULT_BUDGET))
            spent = c.execute('SELECT COALESCE(SUM(cost_usd),0) s, COALESCE(SUM(input_tokens),0) i, COALESCE(SUM(output_tokens),0) o '
                              'FROM radar_runs WHERE run_date=?', (today,)).fetchone()
            total = c.execute('SELECT COALESCE(SUM(cost_usd),0) s, COALESCE(SUM(input_tokens),0) i, COALESCE(SUM(output_tokens),0) o FROM radar_runs').fetchone()
        if running:
            state = {'investigando': 'investigando', 'analizando': 'analizando', 'preparando': 'preparando'}.get(running['stage'], 'investigando')
        elif last and last['status'] in ('error', 'interrupted'):
            state = 'error'
        elif pending:
            state = 'esperando'
        elif last and last['run_date'] == today:
            state = 'terminado'
        else:
            state = 'descansando'
        key = (self.hooks.get('claude_key') or (lambda: ''))()
        return {
            'state': state, 'state_label': STATE_LABEL[state], 'running': running, 'last_run': last,
            'pending_proposals': pending, 'auto': auto, 'time': RUN_TIME, 'timezone': 'America/La_Paz (UTC−4)',
            'next_run': iso(nxt) if nxt else None,
            'next_run_local': nxt.astimezone(LA_PAZ).strftime('%d/%m/%Y %H:%M') if nxt else None,
            'today': today, 'requires_server_on': True,
            'contact': sources.CONTACT['value'], 'contact_configured': sources.valid_contact(sources.CONTACT['value']),
            'youtube': self.youtube_status(),
            'claude': {'enabled': claude_on, 'key_configured': bool(key), 'model': CLAUDE_MODEL,
                       'pricing': {'input_usd_per_mtok': CLAUDE_IN, 'output_usd_per_mtok': CLAUDE_OUT},
                       'budget_usd': budget, 'spent_today_usd': round(spent['s'], 6),
                       'tokens_today': {'input': spent['i'], 'output': spent['o']},
                       'spent_total_usd': round(total['s'], 6), 'tokens_total': {'input': total['i'], 'output': total['o']}},
        }

    # ---------- tareas entre agentes
    def _create_tasks(self, c, p, stamp):
        pl = p['payload']
        ev = [e for e in pl.get('evidence', []) if isinstance(e, dict)]
        parri = {
            'title': pl.get('title'), 'description': pl.get('reel_idea') or pl.get('brief'),
            'reason': pl.get('reason', 'Propuesta editorial sin evidencia de tendencia.'),
            'evidence': ev, 'suggested_products': pl.get('products') or [],
            'products_note': 'Radar no conoce el inventario: Parri debe confirmar productos reales, emprendedores y precios.',
            'compatible': pl.get('compatible', ''), 'objective': pl.get('objective', 'Mostrar productos reales del inventario.'),
            'content_type': pl.get('content_type'), 'duration_seconds': pl.get('duration_seconds'),
            'copyright': pl.get('copyright'), 'trend_verified': bool(pl.get('trend_verified')),
        }
        tefi = {'title': pl.get('title'), 'hook': pl.get('hook'), 'idea': pl.get('reel_idea') or pl.get('brief'),
                'duration_seconds': pl.get('duration_seconds'), 'content_type': pl.get('content_type'),
                'instructions': 'Revisar y completar el borrador local. Escribir con Claude solo con autorización explícita.'}
        status_p = 'lista_para_produccion' if p['status'] == 'script_approved' else 'recibida'
        status_t = 'guion_aprobado' if p['status'] == 'script_approved' else 'borrador_en_revision'
        for agent, kind, payload, status, job in (('parri', 'coordinacion', parri, status_p, p.get('parri_job_id')),
                                                  ('tefi', 'guion', tefi, status_t, p.get('tefi_job_id'))):
            c.execute('INSERT OR IGNORE INTO agent_tasks(id,proposal_id,agent,kind,title,payload,status,job_id,created_at,updated_at) '
                      'VALUES(?,?,?,?,?,?,?,?,?,?)', (str(uuid4()), p['id'], agent, kind, pl.get('title', 'Propuesta'),
                                                      json.dumps(payload, ensure_ascii=False), status, job, stamp, stamp))

    def tasks_for(self, agent=None):
        q = ('SELECT t.*, p.status proposal_status, p.revision proposal_revision FROM agent_tasks t '
             'JOIN radar_proposals p ON p.id=t.proposal_id')
        args = ()
        if agent:
            q += ' WHERE t.agent=?'
            args = (agent,)
        with self.db() as c:
            rows = c.execute(q + ' ORDER BY t.created_at DESC LIMIT 50', args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d['payload'] = json.loads(d['payload'])
            out.append(d)
        return out

    # ---------- rutas
    def _routes(self):
        app = self.app
        svc = self

        app.get('/api/radar/proposals')(self.proposals)

        @app.get('/api/radar/status')
        def radar_status():
            return svc.status()

        @app.post('/api/radar/run', status_code=202)
        async def run_now():
            if svc.is_paused():
                raise HTTPException(423, 'La oficina está en pausa.')
            svc.reap(clock())
            run_id = svc.start_manual('oficina')
            if not run_id:
                raise HTTPException(409, 'Ya hay una investigación en curso. Espera a que termine.')
            await svc.push_status()
            return {'id': run_id, 'status': 'running'}

        @app.post('/api/radar/settings')
        async def radar_settings(req: RadarSettings):
            with svc.db() as c:
                if req.auto is not None:
                    svc.put_setting(c, 'radar_auto', '1' if req.auto else '0')
                if req.budget_usd is not None:
                    svc.put_setting(c, 'radar_budget_usd', f'{req.budget_usd:.4f}')
                if req.yt_daily_units is not None:
                    svc.put_setting(c, 'radar_yt_daily_units', str(req.yt_daily_units))
                if req.contact is not None:
                    svc.put_setting(c, 'radar_contact', req.contact)
                    svc.load_contact(c)
                if req.claude_enabled is not None:
                    if req.claude_enabled and not req.authorize_spend:
                        raise HTTPException(400, 'Para activar Claude debes autorizar el gasto (máximo una llamada por investigación).')
                    svc.put_setting(c, 'radar_claude', '1' if req.claude_enabled else '0')
            await svc.push_status()
            return svc.status()

        @app.post('/api/radar/youtube-key')
        async def youtube_key(req: YoutubeKey, request: Request):
            """Guarda YOUTUBE_API_KEY en .env tras probarla con 1 unidad de cuota. Solo desde la propia PC; nunca devuelve la clave."""
            host = request.client.host if request.client else ''
            # En el servidor (OFICINA_SERVIDOR=1) el acceso con contraseña ya protege esta ruta.
            if host not in LOCAL_HOSTS and os.getenv('OFICINA_SERVIDOR', '').strip().lower() not in ('1', 'true', 'si', 'sí'):
                raise HTTPException(403, 'Por seguridad, la clave solo se puede guardar desde la PC del servidor (http://127.0.0.1:8000).')
            key = req.key.strip()
            if not GOOGLE_KEY_RE.fullmatch(key):
                raise HTTPException(422, 'No parece una clave de API de Google (empieza con «AIza» y tiene 39 caracteres).')
            if svc.api_used('youtube')['units'] + 1 > svc.api_limit('youtube'):
                raise HTTPException(429, 'Límite diario propio de unidades de YouTube alcanzado: prueba mañana o súbelo en el panel.')
            svc.add_api_units('youtube', 1)
            url = sources.YT_API + 'videos?part=id&chart=mostPopular&regionCode=BO&maxResults=1'
            try:
                body, _ = await sources.fetch_text(url, _NoCache(), attempts=1, headers={'X-Goog-Api-Key': key})
                json.loads(body)['items']
            except sources.SourceError as exc:
                raise HTTPException(400, f'YouTube rechazó la clave: {exc}')
            except Exception:
                raise HTTPException(400, 'YouTube respondió algo inesperado al probar la clave.')
            env_path = svc.hooks.get('env_path')
            if not env_path:
                raise HTTPException(500, 'No se encontró la ruta de .env.')
            write_env_value(env_path, 'YOUTUBE_API_KEY', key)
            os.environ['YOUTUBE_API_KEY'] = key
            log.info('Clave de YouTube guardada en .env (no se muestra).')
            await svc.push_status()
            return {'configured': True, 'test_units': 1, 'note': 'Clave probada con YouTube (1 unidad) y guardada en .env.'}

        @app.get('/api/radar/runs')
        def runs(limit: int = Query(20, ge=1, le=100)):
            with svc.db() as c:
                rows = [svc.run_row(r) for r in c.execute('SELECT * FROM radar_runs ORDER BY started_at DESC LIMIT ?', (limit,))]
                for r in rows:
                    r['sources'] = [dict(s) for s in c.execute(
                        'SELECT rs.*, s.name FROM radar_run_sources rs LEFT JOIN radar_sources s ON s.id=rs.source_id WHERE run_id=?', (r['id'],))]
            return rows

        @app.get('/api/radar/sources')
        def radar_sources():
            with svc.db() as c:
                rows = {r['id']: dict(r) for r in c.execute('SELECT * FROM radar_sources')}
            out = []
            for s in sources.SOURCES:
                available, why = sources.source_available(s)
                out.append({**rows.get(s['id'], {}), 'id': s['id'], 'name': s['name'], 'platform': s['platform'], 'kind': s['kind'],
                            'docs_url': s['docs'], 'terms': s['terms'], 'available': available, 'availability': why})
            return out

        @app.get('/api/radar/trends')
        def trends(date_: str | None = Query(None, alias='date', pattern=r'^\d{4}-\d{2}-\d{2}$'),
                   platform: str | None = Query(None, max_length=40), category: str | None = Query(None, max_length=30),
                   verified: bool = False, historial: bool = False):
            with svc.db() as c:
                dates = [r['run_date'] for r in c.execute('SELECT DISTINCT run_date FROM radar_trends ORDER BY run_date DESC LIMIT 30')]
                day = date_ or (dates[0] if dates else None)
                q = '''WITH latest AS (
                    SELECT rs.source_id, rs.run_id,
                           ROW_NUMBER() OVER (PARTITION BY rs.source_id ORDER BY r.finished_at DESC, r.rowid DESC) AS n
                    FROM radar_run_sources rs JOIN radar_runs r ON r.id=rs.run_id
                    WHERE r.run_date=? AND r.status IN ('done','partial') AND rs.status IN ('ok','cached')
                ), marked AS (
                    SELECT t.*, (t.source_id='manual' OR l.run_id IS t.run_id) AS current_run
                    FROM radar_trends t LEFT JOIN latest l ON l.n=1 AND l.source_id=
                        CASE WHEN t.source_id='youtube_search' THEN 'youtube_bo' ELSE t.source_id END
                    WHERE t.run_date=?
                ) SELECT * FROM marked WHERE 1=1'''
                args = [day, day]
                if not historial:
                    q += ' AND current_run=1'
                if platform:
                    q += ' AND platform=?'
                    args.append(platform)
                if category:
                    q += ' AND category=?'
                    args.append(category)
                if verified:
                    q += ' AND verified=1' 
                rows = c.execute(q + ' ORDER BY score DESC LIMIT 200', args).fetchall() if day else []
            items = []
            for r in rows:
                d = dict(r)
                for k in ('evidence', 'metrics', 'score_breakdown', 'sensitive', 'also_in'):
                    d[k] = json.loads(d[k]) if d.get(k) else ([] if k in ('evidence', 'sensitive', 'also_in') else {})
                d['is_new'] = d['first_seen'] == d['run_date']
                d['verified'] = bool(d.get('verified'))
                d['current_run'] = bool(d['current_run'])
                d['commercial_hits'] = json.loads(d['commercial_hits']) if d['commercial_hits'] is not None else None
                items.append(d)
            return {'date': day, 'dates': dates, 'items': items,
                    'categories': analysis.CATEGORY_LABEL,
                    'note': 'Por defecto se muestra la última investigación exitosa de cada fuente en la fecha seleccionada. '
                            'Métricas: datos reales informados por cada fuente al consultar (lo marcado «calculado» lo deriva Radar). '
                            'Puntuación: estimación interna (no mide viralidad). «Tendencia verificada» = aparece en 2 fuentes o 2 días en una lista oficial.'}

        @app.post('/api/radar/trends/{trend_id}/review')
        def review_trend(trend_id: str, req: TrendReview):
            with svc.db() as c:
                n = c.execute('UPDATE radar_trends SET review_status=?, updated_at=? WHERE id=?', (req.review_status, iso(clock()), trend_id)).rowcount
            if not n:
                raise HTTPException(404, 'Hallazgo no encontrado')
            return {'id': trend_id, 'review_status': req.review_status}

        @app.post('/api/radar/manual', status_code=201)
        def manual(req: ManualLink):
            day = lapaz().date().isoformat()
            title = sources.clean(req.title, 120)
            fp = analysis.fingerprint(title)
            stamp = iso(clock())
            with svc.db() as c:
                if c.execute('SELECT 1 FROM radar_trends WHERE run_date=? AND fingerprint=?', (day, fp)).fetchone():
                    raise HTTPException(409, 'Ya registraste hoy un hallazgo con ese título.')
                tid = str(uuid4())
                c.execute('INSERT INTO radar_trends(id,fingerprint,run_date,source_id,platform,title,url,fetched_at,region,category,description,'
                          'evidence,metrics,confidence,score,score_breakdown,sensitive,also_in,first_seen,seen_days,notes,created_at,updated_at) '
                          'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                          (tid, fp, day, 'manual', req.platform, title, req.url, stamp, 'Sin dato', req.category,
                           sources.clean(req.notes, 300) or 'Enlace registrado manualmente (Radar no lo verifica).',
                           json.dumps([{'label': f'Enlace registrado por el usuario ({req.platform})', 'url': req.url}], ensure_ascii=False),
                           '{}', 'baja', None, '{}', '[]', '[]', day, 1, 'registro manual', stamp, stamp))
            return {'id': tid, 'note': 'Guardado. Se tendrá en cuenta en la próxima investigación (no se abre ni se descarga el enlace).'}

        @app.get('/api/radar/tasks')
        def tasks(agent: str | None = Query(None, pattern=r'^(parri|tefi|mia|voz|nico)$')):
            return svc.tasks_for(agent)

        @app.get('/api/radar/proposals/{proposal_id}/events')
        def events(proposal_id: str):
            with svc.db() as c:
                svc.get(c, proposal_id)
                return [dict(r) for r in c.execute('SELECT * FROM radar_events WHERE proposal_id=? ORDER BY id', (proposal_id,))]

        @app.post('/api/radar/proposals/{proposal_id}/approve-send')
        async def approve_send(proposal_id: str, req: Review):
            if not req.approved or not req.reviewer.strip():
                raise HTTPException(400, 'Se requiere aprobación humana y nombre del revisor.')
            with svc.db() as c:
                c.execute('BEGIN IMMEDIATE')
                row = svc.get(c, proposal_id)
                svc.check(row, req.revision, 'pending_approval')
                job_id, stamp = str(uuid4()), svc.now()
                pl = row['payload']
                draft = DRAFT if row['id'] == SEED_ID else analysis.draft_for(pl)
                summary = (f'Tarea registrada localmente (sin IA, US$ 0): {pl["title"]}\n'
                           f'Objetivo: {pl.get("objective", "Mostrar productos reales del inventario.")}\n'
                           f'Idea: {pl.get("reel_idea") or pl.get("brief")}\n'
                           f'Evidencia: {"; ".join(e.get("label", "") for e in pl.get("evidence", [])[:3]) or "sin evidencia de tendencia (propuesta editorial)"}\n'
                           'Productos sugeridos: por confirmar con el inventario real (Radar no inventa productos ni precios).\n'
                           'Siguiente paso: Tefi revisa el borrador local del guion.')
                c.execute('INSERT INTO jobs(id,agent,task,status,result,created_at,updated_at,cost_usd) VALUES(?,?,?,?,?,?,?,?)',
                          (job_id, 'parri', pl['title'], 'done', summary, stamp, stamp, 0))
                c.execute('UPDATE radar_proposals SET status=?,draft=?,parri_job_id=?,proposal_approved_by=?,proposal_approved_at=?,revision=revision+1,updated_at=? WHERE id=?',
                          ('draft_review', draft, job_id, req.reviewer.strip(), stamp, stamp, proposal_id))
                svc.event(c, row, 'proposal.sent', req.reviewer.strip())
                svc._create_tasks(c, {**row, 'status': 'draft_review', 'parri_job_id': job_id}, stamp)
            await svc.broadcast(job_id, 'done')
            return await svc.notify(proposal_id, 'proposal.sent')

        @app.post('/api/radar/proposals/{proposal_id}/discard')
        async def discard(proposal_id: str, req: Discard):
            with svc.db() as c:
                c.execute('BEGIN IMMEDIATE')
                row = svc.get(c, proposal_id)
                svc.check(row, req.revision, 'pending_approval')
                c.execute('UPDATE radar_proposals SET status=?,discarded_by=?,discarded_at=?,decision_note=?,revision=revision+1,updated_at=? WHERE id=?',
                          ('discarded', req.reviewer.strip(), svc.now(), req.note.strip(), svc.now(), proposal_id))
                svc.event(c, row, 'proposal.discarded', req.reviewer.strip())
            return await svc.notify(proposal_id, 'proposal.discarded')

        @app.post('/api/radar/proposals/{proposal_id}/draft')
        async def edit_draft(proposal_id: str, req: DraftEdit):
            with svc.db() as c:
                c.execute('BEGIN IMMEDIATE')
                row = svc.get(c, proposal_id)
                svc.check(row, req.revision, 'draft_review')
                c.execute('UPDATE radar_proposals SET draft=?,revision=revision+1,updated_at=? WHERE id=?', (req.draft, svc.now(), proposal_id))
                svc.event(c, row, 'draft.updated', 'editor_local')
            return await svc.notify(proposal_id, 'draft.updated')

        @app.post('/api/radar/proposals/{proposal_id}/approve-script')
        async def approve_script(proposal_id: str, req: Review):
            if not req.approved or not req.reviewer.strip():
                raise HTTPException(400, 'Se requiere aprobación humana y nombre del revisor.')
            with svc.db() as c:
                c.execute('BEGIN IMMEDIATE')
                row = svc.get(c, proposal_id)
                svc.check(row, req.revision, 'draft_review')
                if '[' in row['draft'] or ']' in row['draft']:
                    raise HTTPException(422, 'Completa los campos entre corchetes con datos confirmados antes de aprobar.')
                job_id, stamp = str(uuid4()), svc.now()
                c.execute('INSERT INTO jobs(id,agent,task,status,result,created_at,updated_at,cost_usd,source_job_id) VALUES(?,?,?,?,?,?,?,?,?)',
                          (job_id, 'tefi', row['payload']['title'] + ' · guion aprobado localmente', 'done', row['draft'], stamp, stamp, 0, row['parri_job_id']))
                c.execute('UPDATE radar_proposals SET status=?,tefi_job_id=?,script_approved_by=?,script_approved_at=?,revision=revision+1,updated_at=? WHERE id=?',
                          ('script_approved', job_id, req.reviewer.strip(), stamp, stamp, proposal_id))
                svc.event(c, row, 'script.approved', req.reviewer.strip())
                c.execute("UPDATE agent_tasks SET status='guion_aprobado', job_id=?, updated_at=? WHERE proposal_id=? AND agent='tefi'", (job_id, stamp, proposal_id))
                c.execute("UPDATE agent_tasks SET status='lista_para_produccion', updated_at=? WHERE proposal_id=? AND agent='parri'", (stamp, proposal_id))
                # Integración futura: quedan preparadas, sin ejecutar nada ni gastar créditos
                for agent, kind, status, note in (
                        ('voz', 'locucion', 'requiere_autorizacion', 'Voz puede usar este guion como fuente con la palabra de activación (consume créditos de Voznelya y una llamada a Claude).'),
                        ('mia', 'portada', 'en_espera', 'Mía aún no tiene herramientas de diseño conectadas.')):
                    c.execute('INSERT OR IGNORE INTO agent_tasks(id,proposal_id,agent,kind,title,payload,status,job_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
                              (str(uuid4()), proposal_id, agent, kind, row['payload']['title'], json.dumps({'note': note, 'script_job_id': job_id}, ensure_ascii=False),
                               status, None, stamp, stamp))
            await svc.broadcast(job_id, 'done')
            return await svc.notify(proposal_id, 'script.approved')

        @app.post('/api/radar/proposals/{proposal_id}/tefi-claude', status_code=202)
        async def tefi_claude(proposal_id: str, req: ClaudeAuthorization):
            """Pide a Tefi (Claude) un guion basado en la propuesta. Solo con autorización explícita: tiene costo."""
            if not req.authorized:
                raise HTTPException(400, 'Debes autorizar la llamada a Claude (tiene costo).')
            enqueue = svc.hooks.get('enqueue_claude_job')
            if not enqueue or not (svc.hooks.get('claude_key') or (lambda: ''))():
                raise HTTPException(503, 'Configura ANTHROPIC_API_KEY en .env')
            with svc.db() as c:
                c.execute('BEGIN IMMEDIATE')
                row = svc.get(c, proposal_id)
                svc.check(row, req.revision, 'draft_review')
                task = c.execute("SELECT * FROM agent_tasks WHERE proposal_id=? AND agent='tefi' AND kind='guion'", (proposal_id,)).fetchone()
                if task and task['job_id']:
                    active = c.execute("SELECT status FROM jobs WHERE id=?", (task['job_id'],)).fetchone()
                    if active and active['status'] in ('queued', 'working'):
                        raise HTTPException(409, 'Tefi ya está escribiendo este guion.')
                pl = row['payload']
                prompt = ('Escribe un guion de reel vertical para EL PARRALITO (Tarija, Bolivia) basado en esta propuesta aprobada. '
                          'Usa marcadores entre corchetes para productos, emprendedores y precios: no los inventes. No afirmes que algo es viral.\n'
                          f'Título: {pl.get("title")}\nIdea: {pl.get("reel_idea") or pl.get("brief")}\nGancho sugerido: {pl.get("hook", "")}\n'
                          f'Duración: {pl.get("duration_seconds", 30)} s\nTipo: {pl.get("content_type", "producto")}\n'
                          f'Riesgos de derechos: {" ".join((pl.get("copyright") or {}).get("notas", []))}')
                svc.event(c, row, 'tefi.claude_authorized', req.reviewer.strip())
                c.execute('UPDATE radar_proposals SET revision=revision+1, updated_at=? WHERE id=?', (svc.now(), proposal_id))
            job_id = await enqueue('tefi', prompt, row.get('parri_job_id'))
            with svc.db() as c:
                c.execute("UPDATE agent_tasks SET job_id=?, status='escribiendo_con_claude', updated_at=? WHERE proposal_id=? AND agent='tefi' AND kind='guion'",
                          (job_id, svc.now(), proposal_id))
            await svc.notify(proposal_id, 'tefi.claude_authorized')
            return {'job_id': job_id}


def install(app, db_factory, now, send_all, broadcast, is_paused, hooks=None):
    return RadarService(app, db_factory, now, send_all, broadcast, is_paused, hooks)
