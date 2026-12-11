import asyncio, json, os, sqlite3
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from contextlib import asynccontextmanager
from anthropic import AsyncAnthropic
from dotenv import load_dotenv
from typing import Literal
from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

ROOT=Path(__file__).parent
load_dotenv(ROOT/'.env')
DB=ROOT/'office.db'
OFFICE_DIST=ROOT/'frontend'/'dist'
MEDIA_AUDIO=ROOT/'media'/'audio'  # audios de Voz (para que Nico los use después)
MEDIA_VIDEO=ROOT/'media'/'video'  # reels renderizados por Nico
MEDIA_UPLOADS=ROOT/'media'/'uploads'  # fotos, clips y música subidos para Nico
MEDIA_WORK=ROOT/'media'/'work'  # temporales de render (se limpian solos)

from services.voice import DEFAULT_BASE_URL, VoznelyaClient, VoznelyaError, get_voice_provider, voice_status  # noqa: E402  (Voznelya)
import importlib.util  # noqa: E402
try:
 from services import video  # noqa: E402  (editor local de Nico con FFmpeg)
 VIDEO_ERROR=None
except ImportError as exc:  # p. ej. falta Pillow: Nico se desactiva pero el resto sigue funcionando
 video,VIDEO_ERROR=None,str(exc)
HAS_MULTIPART=any(importlib.util.find_spec(m) for m in ('python_multipart','multipart'))
DEPS_MSG='Faltan dependencias de Nico. Ejecuta: pip install -r requirements.txt y reinicia el servidor.'

# id -> (nombre, rol). `executor` indica qué servicio real ejecuta sus tareas.
AGENTS={'parri':('Parri','Coordinación'),'luna':('Luna','Recepción'),'tefi':('Tefi AI','Guiones'),'nico':('Nico','Edición'),'voz':('Voz','Locución'),'mia':('Mía','Diseño'),'radar':('Radar AI','Propuestas y tendencias')}
EXECUTORS={'parri':'claude','luna':'claude','tefi':'claude','nico':'ffmpeg','voz':'voznelya','mia':None,'radar':'local'}
PROMPTS={
'parri':'Eres Parri, coordinador de EL PARRALITO, tienda colaborativa de emprendedores en Tarija, Bolivia. Organiza tareas en pasos concretos. No inventes precios, disponibilidad ni datos de marcas.',
'luna':'Eres Luna, asistente de EL PARRALITO en Tarija, Bolivia. Responde en español. No inventes horarios, existencias, precios ni políticas; si falta información, pide confirmación.',
'tefi':'Eres Tefi AI, guionista de reels de EL PARRALITO. Escribe en español con gancho, escenas, voz en off, texto en pantalla y llamada a la acción. No inventes características de productos.'}
# Voz solo genera audio si el mensaje empieza con la palabra de activación
WAKE_WORD=os.getenv('VOZ_WAKE_WORD','p1p1').strip() or 'p1p1'
NARRATION_PROMPT=('Eres el asistente de locución de EL PARRALITO. Recibes un guion de reel. Devuelve ÚNICAMENTE el texto que se debe leer en voz alta '
 '(voz en off / narración), copiado literalmente del guion y en el mismo orden. No incluyas títulos, indicaciones de escena, texto en pantalla, '
 'emojis, comillas ni formato markdown. No agregues, resumas ni inventes palabras. Si el guion no tiene una parte identificable para leer en voz alta, '
 'responde exactamente: SIN_VOZ_EN_OFF')
VOZ_STATUS={'pending':'en cola','processing':'generando audio','completed':'completado','failed':'falló'}
MAX_TTS_CHARS=10000  # límite de eleven_multilingual_v2 según /v1/models de Voznelya
# Tarifas en USD por millón de tokens. Revisa que coincidan con el modelo que usas.
PRICE_IN=float(os.getenv('ANTHROPIC_INPUT_USD_PER_MTOK','3'))
PRICE_OUT=float(os.getenv('ANTHROPIC_OUTPUT_USD_PER_MTOK','15'))
clients=set()
workers=set()
NEW_COLUMNS={'model':'TEXT','input_tokens':'INTEGER','output_tokens':'INTEGER','cost_usd':'REAL','started_at':'TEXT','finished_at':'TEXT',
 'stage':'TEXT','progress':'INTEGER','provider_task_id':'TEXT','voice_id':'TEXT','audio_path':'TEXT','credits_used':'REAL','characters_used':'INTEGER',
 'source_job_id':'TEXT','narration_text':'TEXT','transcript_path':'TEXT',
 'video_path':'TEXT','poster_path':'TEXT','spec':'TEXT','output_duration':'REAL','render_seconds':'REAL','subtitle_method':'TEXT'}

def db():
 c=sqlite3.connect(DB,timeout=15)
 c.row_factory=sqlite3.Row
 return c

def now():return datetime.now(timezone.utc).isoformat()

def init_db():
 with db() as c:
  c.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, agent TEXT, task TEXT, status TEXT, result TEXT, created_at TEXT, updated_at TEXT)')
  have={r['name'] for r in c.execute('PRAGMA table_info(jobs)')}
  for col,typ in NEW_COLUMNS.items():
   if col not in have:c.execute(f'ALTER TABLE jobs ADD COLUMN {col} {typ}')
  c.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)')
  c.execute('CREATE TABLE IF NOT EXISTS assets (id TEXT PRIMARY KEY, kind TEXT, original_name TEXT, path TEXT, thumb_path TEXT, size INTEGER, width INTEGER, height INTEGER, duration REAL, authorized INTEGER DEFAULT 0, source TEXT, created_at TEXT)')
  # Prompts preparados para Google Flow y el clip MP4 que importaste de vuelta
  c.execute('CREATE TABLE IF NOT EXISTS flow_prompts (id TEXT PRIMARY KEY, created_at TEXT, updated_at TEXT, product_asset_id TEXT, movement TEXT, options TEXT, prompt TEXT, lang TEXT, clip_asset_id TEXT, status TEXT)')
  c.execute("UPDATE jobs SET status='error',result='El servidor se reinició durante el procesamiento.'||CASE WHEN provider_task_id IS NOT NULL THEN ' Tarea de Voznelya: '||provider_task_id||' (puede haberse completado; revisa tu historial en Voznelya).' ELSE '' END,updated_at=?,finished_at=?,stage=NULL WHERE status IN ('queued','working')",(now(),now()))
 for d in (MEDIA_AUDIO,MEDIA_VIDEO,MEDIA_UPLOADS,MEDIA_WORK):d.mkdir(parents=True,exist_ok=True)

def get_setting(key,default=''):
 with db() as c:row=c.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
 return row['value'] if row else default

def set_setting(key,value):
 with db() as c:c.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,value))

def is_paused():return get_setting('paused','0')=='1'

@asynccontextmanager
async def lifespan(app):
 init_db()
 init_radar()
 guiones.initialize()  # guiones para grabar (Tefi → tus clips → Voz → Nico)
 radar.start()  # investigación diaria 08:00 America/La_Paz (requiere el servidor encendido)
 yield
 await radar.stop()
 if video:video.kill_all()
 for task in list(workers):task.cancel()
 if workers:await asyncio.gather(*workers,return_exceptions=True)

app=FastAPI(title='EL PARRALITO AI Pixel Office',lifespan=lifespan)
app.add_middleware(CORSMiddleware,allow_origins=['http://localhost:8000','http://127.0.0.1:8000','http://localhost:5173','http://127.0.0.1:5173'],allow_methods=['GET','POST','PUT'],allow_headers=['*'])
from services.acceso import install as install_acceso  # noqa: E402
# En el servidor (OFICINA_SERVIDOR=1) todo exige contraseña; en la PC la oficina sigue igual que siempre.
acceso=install_acceso(app,ROOT/'acceso.json')

class TaskRequest(BaseModel):
 agent:str
 task:str=Field(min_length=3,max_length=10000)
 source_job_id:str|None=Field(default=None,max_length=64)   # Voz: guion de Tefi a locutar
 voice_id:str|None=Field(default=None,max_length=64)        # Voz: voz de Voznelya

 @field_validator('voice_id')
 @classmethod
 def safe_voice(cls,v):
  if v and not v.replace('_','').replace('-','').isalnum():raise ValueError('voice_id inválido')
  return v or None

class PauseRequest(BaseModel):
 paused:bool

@app.get('/')
def home():
 # Oficina pixel art (React + Phaser) si está compilada; si no, la interfaz clásica.
 if (OFFICE_DIST/'index.html').exists():return FileResponse(OFFICE_DIST/'index.html')
 return FileResponse(ROOT/'index.html')

@app.get('/clasico')
def classic():return FileResponse(ROOT/'index.html')

def agent_info(k):
 name,role=AGENTS[k]
 return {'id':k,'name':name,'role':role,'enabled':k in PROMPTS or EXECUTORS.get(k) in ('voznelya','ffmpeg','local'),'executor':EXECUTORS.get(k)}

@app.get('/api/agents')
def agents():return [agent_info(k) for k in AGENTS]

@app.get('/api/jobs')
def jobs():
 with db() as c:return [dict(r) for r in c.execute('SELECT * FROM jobs ORDER BY created_at DESC LIMIT 100')]

@app.get('/api/jobs/{job_id}')
def job(job_id:str):
 row=fetch_job(job_id)
 if row is None:raise HTTPException(404,'Trabajo no encontrado')
 return row

@app.get('/api/agents/{agent_id}/jobs')
def agent_jobs(agent_id:str):
 if agent_id not in AGENTS:raise HTTPException(404,'Agente no encontrado')
 with db() as c:return [dict(r) for r in c.execute('SELECT * FROM jobs WHERE agent=? ORDER BY created_at DESC LIMIT 50',(agent_id,))]

def compute_stats():
 with db() as c:
  r=c.execute("""SELECT COUNT(*) total,
   SUM(status IN ('queued','working')) active, SUM(status='done') done, SUM(status='error') errors,
   COALESCE(SUM(input_tokens),0) input_tokens, COALESCE(SUM(output_tokens),0) output_tokens,
   COALESCE(SUM(cost_usd),0) cost_usd, COALESCE(SUM(credits_used),0) voz_credits FROM jobs""").fetchone()
  today=datetime.now(timezone.utc).date().isoformat()
  t=c.execute("SELECT COALESCE(SUM(cost_usd),0) FROM jobs WHERE created_at>=?",(today,)).fetchone()[0]
 s={k:(r[k] or 0) for k in r.keys()}
 s['cost_today_usd']=t
 s['pricing']={'input_usd_per_mtok':PRICE_IN,'output_usd_per_mtok':PRICE_OUT}
 return s

@app.get('/api/stats')
def stats():return compute_stats()

def settings_payload():return {'paused':is_paused(),'voice':voice_status()}

@app.get('/api/settings')
def settings():return settings_payload()

@app.post('/api/settings/pause')
async def set_pause(req:PauseRequest):
 set_setting('paused','1' if req.paused else '0')
 await send_all({'type':'settings','settings':settings_payload()})
 return settings_payload()

def fetch_job(job_id):
 with db() as c:row=c.execute('SELECT * FROM jobs WHERE id=?',(job_id,)).fetchone()
 return dict(row) if row else None

async def send_all(payload):
 text=json.dumps(payload)
 dead=[]
 for ws in list(clients):
  try:await ws.send_text(text)
  except Exception:dead.append(ws)
 for ws in dead:clients.discard(ws)

async def broadcast(job_id=None,event='refresh'):
 # La interfaz clásica refresca con cualquier mensaje; la oficina usa el evento y el trabajo.
 payload={'type':'job','event':event,'job':fetch_job(job_id) if job_id else None,'stats':compute_stats()}
 await send_all(payload)

def update(job_id,status,result='',**extra):
 fields={'status':status,'result':result,'updated_at':now(),**extra}
 sets=','.join(f'{k}=?' for k in fields)
 with db() as c:c.execute(f'UPDATE jobs SET {sets} WHERE id=?',(*fields.values(),job_id))

async def execute(job_id,agent,task):
 update(job_id,'working',started_at=now())
 await broadcast(job_id,'started')
 event='error'
 try:
  model=os.getenv('ANTHROPIC_MODEL','claude-sonnet-4-5')
  client=AsyncAnthropic(api_key=os.environ['ANTHROPIC_API_KEY'],timeout=90.0,max_retries=1)
  response=await client.messages.create(model=model,max_tokens=1300,system=PROMPTS[agent],messages=[{'role':'user','content':task}])
  result='\n'.join(x.text for x in response.content if x.type=='text')
  usage=getattr(response,'usage',None)
  tin=getattr(usage,'input_tokens',0) or 0
  tout=getattr(usage,'output_tokens',0) or 0
  cost=(tin*PRICE_IN+tout*PRICE_OUT)/1_000_000
  update(job_id,'done',result or 'El modelo no devolvió texto.',model=model,input_tokens=tin,output_tokens=tout,cost_usd=cost,finished_at=now())
  event='done'
 except asyncio.CancelledError:
  update(job_id,'error','El trabajo fue interrumpido.',finished_at=now())
  raise
 except Exception as exc:
  print(f'Error en tarea {job_id}: {type(exc).__name__}: {exc}')
  update(job_id,'error','No se pudo completar la solicitud. Comprueba la clave, el modelo, los créditos y los registros del servidor.',finished_at=now())
 finally:await broadcast(job_id,event)

def claude_key():
 key=os.getenv('ANTHROPIC_API_KEY','')
 return '' if key=='pon_tu_clave_aqui' else key

def parse_wake(text):
 """Devuelve la instrucción si el texto empieza con la palabra de activación; si no, None."""
 t=text.lstrip()
 if not t.lower().startswith(WAKE_WORD.lower()):return None
 rest=t[len(WAKE_WORD):]
 if rest and not (rest[0].isspace() or rest[0] in ':,.-'):return None
 return rest.lstrip(' \t\n:,.-')

def start_worker(coro):
 task=asyncio.create_task(coro)
 workers.add(task)
 task.add_done_callback(workers.discard)

@app.post('/api/jobs',status_code=202)
async def create_job(req:TaskRequest):
 if req.agent not in AGENTS:raise HTTPException(400,'Agente desconocido.')
 if req.agent=='voz':return await create_voz_job(req)
 if req.agent=='nico':raise HTTPException(400,'Nico trabaja desde su editor: usa POST /api/nico/reels.')
 if req.agent not in PROMPTS:raise HTTPException(400,'Este agente aún no tiene herramientas ejecutables.')
 if is_paused():raise HTTPException(423,'La oficina está en pausa: no se aceptan trabajos nuevos.')
 if not claude_key():raise HTTPException(503,'Configura ANTHROPIC_API_KEY en .env')
 job_id=await enqueue_claude_job(req.agent,req.task)
 return {'id':job_id,'status':'queued'}

async def enqueue_claude_job(agent,task,source_job_id=None):
 """Crea y lanza un trabajo de Claude (Parri, Luna o Tefi). Lo usan /api/jobs y Radar (solo con autorización)."""
 job_id=str(uuid4())
 with db() as c:c.execute('INSERT INTO jobs (id,agent,task,status,result,created_at,updated_at,source_job_id) VALUES (?,?,?,?,?,?,?,?)',(job_id,agent,task,'queued','',now(),now(),source_job_id))
 await broadcast(job_id,'queued')
 start_worker(execute(job_id,agent,task))
 return job_id

async def record_cost(agent,task,model,tin,tout,cost,result):
 """Registra una llamada a Claude hecha por otro servicio (Radar) para que sume al costo de la oficina."""
 job_id=str(uuid4())
 with db() as c:c.execute('INSERT INTO jobs (id,agent,task,status,result,created_at,updated_at,model,input_tokens,output_tokens,cost_usd,started_at,finished_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
  (job_id,agent,task,'done',result,now(),now(),model,tin,tout,cost,now(),now()))
 await broadcast(job_id,'done')

# ---------------- Voz (Voznelya) ----------------
async def create_voz_job(req:TaskRequest):
 instruction=parse_wake(req.task)
 if instruction is None:
  raise HTTPException(400,f'Voz está disponible, pero solo genera audio cuando el mensaje empieza con la palabra de activación «{WAKE_WORD}».')
 if is_paused():raise HTTPException(423,'La oficina está en pausa: no se aceptan trabajos nuevos.')
 if get_voice_provider() is None:raise HTTPException(503,'Configura VOZNELYA_API_KEY en .env')
 source=None
 if req.source_job_id:
  source=fetch_job(req.source_job_id)
  if not source or source['agent']!='tefi' or source['status']!='done' or not source['result']:
   raise HTTPException(400,'El guion elegido no existe o no es un guion terminado de Tefi AI.')
  if not claude_key():raise HTTPException(503,'Para extraer la voz en off del guion se necesita ANTHROPIC_API_KEY en .env')
 elif not instruction:
  raise HTTPException(400,f'Escribe el texto a locutar después de «{WAKE_WORD}» o elige un guion de Tefi AI.')
 elif len(instruction)>MAX_TTS_CHARS:
  raise HTTPException(400,f'El texto supera {MAX_TTS_CHARS} caracteres.')
 job_id=str(uuid4())
 voice_id=req.voice_id or get_voice_provider().voice_id
 with db() as c:c.execute('INSERT INTO jobs (id,agent,task,status,result,created_at,updated_at,source_job_id,voice_id,stage) VALUES (?,?,?,?,?,?,?,?,?,?)',
  (job_id,'voz',req.task,'queued','',now(),now(),req.source_job_id,voice_id,'en cola'))
 await broadcast(job_id,'queued')
 start_worker(execute_voz(job_id,instruction,source,voice_id))
 return {'id':job_id,'status':'queued'}

async def extract_narration(script,instruction):
 """Usa Claude para quedarse solo con la voz en off del guion de Tefi (sin inventar texto)."""
 model=os.getenv('ANTHROPIC_MODEL','claude-sonnet-4-5')
 client=AsyncAnthropic(api_key=os.environ['ANTHROPIC_API_KEY'],timeout=90.0,max_retries=1)
 content=f'GUION:\n{script}'
 if instruction:content+=f'\n\nIndicación del usuario (úsala solo para elegir qué partes leer; no inventes texto): {instruction}'
 response=await client.messages.create(model=model,max_tokens=2000,system=NARRATION_PROMPT,messages=[{'role':'user','content':content}])
 text='\n'.join(x.text for x in response.content if x.type=='text').strip()
 usage=getattr(response,'usage',None)
 tin=getattr(usage,'input_tokens',0) or 0
 tout=getattr(usage,'output_tokens',0) or 0
 return text,model,tin,tout,(tin*PRICE_IN+tout*PRICE_OUT)/1_000_000

async def execute_voz(job_id,instruction,source,voice_id):
 client=get_voice_provider()
 event='error'
 try:
  narration=instruction
  if source:
   update(job_id,'working',started_at=now(),stage='extrayendo la voz en off del guion con Claude')
   await broadcast(job_id,'started')
   narration,model,tin,tout,cost=await extract_narration(source['result'],instruction)
   update(job_id,'working',model=model,input_tokens=tin,output_tokens=tout,cost_usd=cost,stage='enviando a Voznelya')
   if not narration or 'SIN_VOZ_EN_OFF' in narration:
    raise VoznelyaError(f'El guion no tiene una voz en off identificable. Escribe el texto a locutar después de «{WAKE_WORD}».')
   update(job_id,'working',narration_text=narration,stage='enviando a Voznelya')
   if len(narration)>MAX_TTS_CHARS:raise VoznelyaError(f'La voz en off supera {MAX_TTS_CHARS} caracteres.')
   await broadcast(job_id,'progress')
  else:
   update(job_id,'working',started_at=now(),narration_text=narration,stage='enviando a Voznelya')
   await broadcast(job_id,'started')
  created=await client.create_tts(narration,voice_id)
  task_id=created['id']
  update(job_id,'working',provider_task_id=task_id,progress=0,stage='generando audio en Voznelya')
  await broadcast(job_id,'progress')
  last={'status':None,'progress':None}
  async def on_update(data):
   st,pr=data.get('status'),data.get('progress')
   if st!=last['status'] or pr!=last['progress']:
    last.update(status=st,progress=pr)
    update(job_id,'working',progress=pr if isinstance(pr,(int,float)) else None,stage=f'Voznelya: {VOZ_STATUS.get(st,st)}')
    await broadcast(job_id,'progress')
  data=await client.wait(task_id,on_update)
  if data.get('status')=='failed':
   raise VoznelyaError('Voznelya no pudo generar el audio: '+str(data.get('error') or data.get('detail_error') or 'sin detalle'))
  url=(data.get('result') or {}).get('audio_url')
  if not url:raise VoznelyaError('Voznelya terminó sin devolver audio_url.')
  update(job_id,'working',stage='descargando el audio',progress=100)
  await broadcast(job_id,'progress')
  dest=MEDIA_AUDIO/f'{job_id}.mp3'
  await client.download(url,dest)
  transcript=None
  srt_url=(data.get('result') or {}).get('srt_url')
  if srt_url:
   try:
    await client.download(srt_url,MEDIA_AUDIO/f'{job_id}.srt')
    transcript=f'media/audio/{job_id}.srt'
   except VoznelyaError as exc:print(f'SRT no descargado para {job_id}: {exc}')
  update(job_id,'done',narration,audio_path=f'media/audio/{job_id}.mp3',transcript_path=transcript,credits_used=data.get('credits_deducted'),
   characters_used=data.get('characters_used'),stage=None,finished_at=now())
  event='done'
 except asyncio.CancelledError:
  update(job_id,'error','El trabajo fue interrumpido.',stage=None,finished_at=now())
  raise
 except VoznelyaError as exc:
  update(job_id,'error',str(exc),stage=None,finished_at=now())
 except Exception as exc:
  print(f'Error en tarea de Voz {job_id}: {type(exc).__name__}: {exc}')
  update(job_id,'error','No se pudo completar la locución. Revisa VOZNELYA_API_KEY, tus créditos y los registros del servidor.',stage=None,finished_at=now())
 finally:await broadcast(job_id,event)

def audio_file(job_id):
 row=fetch_job(job_id)
 if not row or not row.get('audio_path'):raise HTTPException(404,'Este trabajo no tiene audio.')
 path=(ROOT/row['audio_path']).resolve()
 if MEDIA_AUDIO.resolve() not in path.parents or not path.exists():raise HTTPException(404,'El archivo de audio no está disponible.')
 return row,path

@app.get('/api/jobs/{job_id}/audio')
def job_audio(job_id:str,download:bool=False):
 row,path=audio_file(job_id)
 if download:
  stamp=(row['created_at'] or '')[:10]
  return FileResponse(path,media_type='audio/mpeg',filename=f'voz_parralito_{stamp}_{job_id[:8]}.mp3')
 return FileResponse(path,media_type='audio/mpeg')

@app.get('/api/media/audio')
def media_audio():
 """Audios terminados de Voz, listos para que Nico los use en la edición."""
 with db() as c:
  rows=c.execute("SELECT id,created_at,narration_text,source_job_id,voice_id,characters_used,credits_used,audio_path FROM jobs WHERE agent='voz' AND status='done' AND audio_path IS NOT NULL ORDER BY created_at DESC").fetchall()
 return [{**dict(r),'audio_url':f"/api/jobs/{r['id']}/audio",'download_url':f"/api/jobs/{r['id']}/audio?download=true"} for r in rows]

_voices_cache={'at':0.0,'data':None}

@app.get('/api/voz/voices')
async def voz_voices(search:str|None=None):
 client=get_voice_provider()
 if client is None:raise HTTPException(503,'Configura VOZNELYA_API_KEY en .env')
 loop=asyncio.get_running_loop()
 if not search and _voices_cache['data'] and loop.time()-_voices_cache['at']<600:return _voices_cache['data']
 try:voices=await client.default_voices(search=search)
 except VoznelyaError as exc:raise HTTPException(502,str(exc))
 keep=('voice_id','name','gender','age','accent','use_case','preview_url')
 data=[{k:v.get(k) for k in keep} for v in voices]
 if not search:_voices_cache.update(at=loop.time(),data=data)
 return data

@app.get('/api/voz/credits')
async def voz_credits():
 client=get_voice_provider()
 if client is None:raise HTTPException(503,'Configura VOZNELYA_API_KEY en .env')
 try:me=await client.me()
 except VoznelyaError as exc:raise HTTPException(502,str(exc))
 return {'credit_balance':me.get('credit_balance')}


# ---------------- Nico (editor local con FFmpeg) ----------------
RENDER_LOCK=asyncio.Lock()  # un render a la vez para no saturar la PC
UPLOAD_CHUNK=1024*1024

def rel(p):return str(Path(p).resolve().relative_to(ROOT.resolve())).replace('\\','/') if p else None

def media_file(relpath,base):
 if not relpath:raise HTTPException(404,'Archivo no disponible.')
 path=(ROOT/relpath).resolve()
 if base.resolve() not in path.parents or not path.exists():raise HTTPException(404,'Archivo no disponible.')
 return path

def asset_row(aid):
 with db() as c:row=c.execute('SELECT * FROM assets WHERE id=?',(aid,)).fetchone()
 return dict(row) if row else None

def asset_public(r):
 return {k:r.get(k) for k in ('id','kind','original_name','size','width','height','duration','authorized','created_at','source')}|{
  'file_url':f"/api/nico/assets/{r['id']}/file",'thumb_url':f"/api/nico/assets/{r['id']}/thumb" if r.get('thumb_path') else None}

def need_video():
 if video is None:raise HTTPException(503,DEPS_MSG)

@app.get('/api/nico/status')
def nico_status():
 if video is None:return {'ok':False,'source':'no disponible','error':DEPS_MSG}
 return video.ffmpeg_info()

@app.get('/api/nico/assets')
def nico_assets():
 with db() as c:rows=c.execute('SELECT * FROM assets ORDER BY created_at DESC LIMIT 300').fetchall()
 return [asset_public(dict(r)) for r in rows]

@app.get('/api/nico/assets/{aid}/file')
def nico_asset_file(aid:str):
 r=asset_row(aid)
 if not r:raise HTTPException(404,'Archivo no encontrado.')
 return FileResponse(media_file(r['path'],MEDIA_UPLOADS))

@app.get('/api/nico/assets/{aid}/thumb')
def nico_asset_thumb(aid:str):
 r=asset_row(aid)
 if not r:raise HTTPException(404,'Archivo no encontrado.')
 return FileResponse(media_file(r['thumb_path'],MEDIA_UPLOADS),media_type='image/jpeg')

async def nico_upload(files:list[UploadFile]=File(...),authorized:bool=Form(False)):
 """Fotos, clips o música. La música solo se acepta si confirmas que tienes derechos de uso."""
 need_video()
 if len(files)>30:raise HTTPException(400,'Sube como máximo 30 archivos a la vez.')
 saved,errors=[],[]
 for up in files:
  name=Path(up.filename or 'archivo').name[:120]
  kind=video.kind_for(name)
  if not kind:
   errors.append({'file':name,'error':'Formato no permitido. Usa JPG, PNG, WEBP, MP4, MOV, WEBM, MP3, M4A, WAV u OGG.'});continue
  if kind=='audio' and not authorized:
   errors.append({'file':name,'error':'Confirma que tienes derechos o licencia para usar esta música.'});continue
  try:saved.append(await store_upload(up,name,kind,'upload'))
  except video.RenderError as exc:errors.append({'file':name,'error':str(exc)})
  except Exception as exc:
   print(f'Error al subir {name}: {type(exc).__name__}: {exc}')
   errors.append({'file':name,'error':'No se pudo procesar el archivo.'})
  finally:await up.close()
 return {'saved':saved,'errors':errors}

async def store_upload(up,name,kind,source):
 """Copia por partes con límite de tamaño, valida el contenido real y registra el archivo en SQLite."""
 tmp=MEDIA_WORK/f'up_{uuid4().hex}{Path(name).suffix.lower()}'
 limit=video.LIMITS[kind]['bytes']
 try:
  size=0
  with open(tmp,'wb') as fh:
   while chunk:=await up.read(UPLOAD_CHUNK):
    size+=len(chunk)
    if size>limit:raise video.RenderError(f'Archivo demasiado grande (máx. {limit//1024**2} MB).')
    fh.write(chunk)
  info=await asyncio.to_thread(video.ingest,tmp,kind,MEDIA_UPLOADS,MEDIA_UPLOADS/'thumbs')
  row={'id':info['id'],'kind':kind,'original_name':name,'path':rel(info['path']),'thumb_path':rel(info['thumb']),'size':size,
   'width':info['width'],'height':info['height'],'duration':info['duration'],'authorized':1 if kind=='audio' else 0,'source':source,'created_at':now()}
  with db() as c:c.execute(f"INSERT INTO assets ({','.join(row)}) VALUES ({','.join('?'*len(row))})",tuple(row.values()))
  return asset_public(row)
 finally:tmp.unlink(missing_ok=True)

if HAS_MULTIPART:app.post('/api/nico/uploads')(nico_upload)
else:
 @app.post('/api/nico/uploads')
 async def nico_upload_unavailable():raise HTTPException(503,DEPS_MSG)

# ---------------- Nico: "Generar con IA gratis" (Google Flow, manual) ----------------
# Nico no llama a Flow ni lo automatiza: prepara el prompt con plantillas locales (0 tokens),
# tú generas en Flow con tu cuenta y luego importas aquí el MP4 descargado.
FLOW_URL='https://flow.google.com/'

class FlowPromptIn(BaseModel):
 product_asset_id:str|None=Field(default=None,max_length=64)
 movement:str=Field('',max_length=1000)
 options:dict=Field(default_factory=dict)
 prompt:str=Field(min_length=10,max_length=5000)
 lang:Literal['en','es']='en'

def flow_public(r):
 prod=asset_row(r['product_asset_id']) if r.get('product_asset_id') else None
 clip=asset_row(r['clip_asset_id']) if r.get('clip_asset_id') else None
 return {**{k:r[k] for k in ('id','created_at','updated_at','movement','prompt','lang','status','product_asset_id','clip_asset_id')},
  'options':json.loads(r['options'] or '{}'),'product':asset_public(prod) if prod else None,'clip':asset_public(clip) if clip else None}

def check_flow_body(body):
 opts=json.dumps(body.options,ensure_ascii=False)
 if len(opts)>2000:raise HTTPException(400,'Opciones demasiado largas.')
 if body.product_asset_id:
  a=asset_row(body.product_asset_id)
  if not a or a['kind']!='image':raise HTTPException(400,'La foto del producto no es válida.')
 return opts

@app.post('/api/nico/flow/prompts',status_code=201)
def flow_prompt_create(body:FlowPromptIn):
 opts=check_flow_body(body)
 pid=uuid4().hex
 with db() as c:c.execute('INSERT INTO flow_prompts (id,created_at,updated_at,product_asset_id,movement,options,prompt,lang,status) VALUES (?,?,?,?,?,?,?,?,?)',
  (pid,now(),now(),body.product_asset_id,body.movement,opts,body.prompt,body.lang,'prompt listo'))
 return flow_get(pid)

@app.put('/api/nico/flow/prompts/{pid}')
def flow_prompt_update(pid:str,body:FlowPromptIn):
 opts=check_flow_body(body)
 with db() as c:
  n=c.execute('UPDATE flow_prompts SET updated_at=?,product_asset_id=?,movement=?,options=?,prompt=?,lang=? WHERE id=?',
   (now(),body.product_asset_id,body.movement,opts,body.prompt,body.lang,pid)).rowcount
 if not n:raise HTTPException(404,'Prompt no encontrado.')
 return flow_get(pid)

@app.get('/api/nico/flow/prompts')
def flow_prompts():
 with db() as c:rows=[dict(r) for r in c.execute('SELECT * FROM flow_prompts ORDER BY created_at DESC LIMIT 50')]
 return [flow_public(r) for r in rows]

def flow_get(pid):
 with db() as c:row=c.execute('SELECT * FROM flow_prompts WHERE id=?',(pid,)).fetchone()
 if not row:raise HTTPException(404,'Prompt no encontrado.')
 return flow_public(dict(row))

async def flow_import(file:UploadFile=File(...),prompt_id:str|None=Form(None)):
 """Importa el MP4 que descargaste de Google Flow (se valida como cualquier clip)."""
 need_video()
 name=Path(file.filename or 'flow.mp4').name[:120]
 try:
  if video.kind_for(name)!='video':raise HTTPException(400,'Importa el video descargado de Flow (MP4, MOV o WEBM).')
  if prompt_id:flow_get(prompt_id)
  try:asset=await store_upload(file,name,'video','google_flow')
  except video.RenderError as exc:raise HTTPException(400,str(exc))
 finally:await file.close()
 if prompt_id:
  with db() as c:c.execute("UPDATE flow_prompts SET clip_asset_id=?,status='clip importado',updated_at=? WHERE id=?",(asset['id'],now(),prompt_id))
 return {'asset':asset,'prompt':flow_get(prompt_id) if prompt_id else None}

if HAS_MULTIPART:app.post('/api/nico/flow/import')(flow_import)
else:
 @app.post('/api/nico/flow/import')
 async def flow_import_unavailable():raise HTTPException(503,DEPS_MSG)

def narration_info(job):
 path=media_file(job['audio_path'],MEDIA_AUDIO)
 dur=video.probe(path).get('duration')
 srt=None
 if job.get('transcript_path'):
  try:srt=media_file(job['transcript_path'],MEDIA_AUDIO)
  except HTTPException:srt=None
 return {'path':path,'duration':dur,'text':job.get('narration_text') or job.get('result') or '','srt':srt}

@app.get('/api/nico/narrations')
async def nico_narrations():
 """Narraciones terminadas de Voz que Nico puede usar."""
 need_video()
 with db() as c:rows=[dict(r) for r in c.execute("SELECT * FROM jobs WHERE agent='voz' AND status='done' AND audio_path IS NOT NULL ORDER BY created_at DESC LIMIT 50")]
 out=[]
 for r in rows:
  try:info=await asyncio.to_thread(narration_info,r)
  except Exception:continue
  out.append({'id':r['id'],'created_at':r['created_at'],'text':info['text'],'duration':info['duration'],'has_srt':info['srt'] is not None,
   'audio_url':f"/api/jobs/{r['id']}/audio",'source_job_id':r.get('source_job_id')})
 return out

class SceneSpec(BaseModel):
 asset_id:str=Field(max_length=64)
 move:Literal['auto','zoom_in','zoom_out','pan_left','pan_right','pan_up','pan_down','none']='auto'
 fit:Literal['auto','cover','contain']='auto'
 start:float=Field(0,ge=0,le=3600)

class ReelRequest(BaseModel):
 title:str=Field('',max_length=120)
 duration:Literal[15,30,60]
 aspect:Literal['9:16']='9:16'
 transition:Literal['fade','dissolve','slideleft','slideup','smoothleft','circleopen','none']='fade'
 scenes:list[SceneSpec]=Field(min_length=1,max_length=20)
 narration_job_id:str|None=Field(default=None,max_length=64)
 subtitles:bool=True
 music_asset_id:str|None=Field(default=None,max_length=64)
 music_volume:float=Field(0.25,ge=0,le=1)
 script_job_id:str|None=Field(default=None,max_length=64)

@app.post('/api/nico/reels',status_code=202)
async def nico_reel(req:ReelRequest):
 need_video()
 if is_paused():raise HTTPException(423,'La oficina está en pausa: no se aceptan trabajos nuevos.')
 info=await asyncio.to_thread(video.ffmpeg_info)
 if not info['ok']:raise HTTPException(503,'FFmpeg no está disponible. Ejecuta: pip install -r requirements.txt')
 try:length,_=video.plan(req.duration,len(req.scenes),req.transition)
 except video.RenderError as exc:raise HTTPException(400,str(exc))
 for sc in req.scenes:
  a=asset_row(sc.asset_id)
  if not a or a['kind'] not in ('image','video'):raise HTTPException(400,'Una de las escenas no es una foto o un clip válido.')
 if req.music_asset_id:
  m=asset_row(req.music_asset_id)
  if not m or m['kind']!='audio' or not m['authorized']:raise HTTPException(400,'La música elegida no existe o no tiene derechos confirmados.')
 if req.narration_job_id:
  nj=fetch_job(req.narration_job_id)
  if not nj or nj['agent']!='voz' or nj['status']!='done' or not nj.get('audio_path'):raise HTTPException(400,'La narración elegida no es un audio terminado de Voz.')
  ninfo=await asyncio.to_thread(narration_info,nj)
  if (ninfo['duration'] or 0)>req.duration-0.2:
   raise HTTPException(400,f"La narración dura {ninfo['duration']:.1f} s y no entra en {req.duration} s. Elige una duración mayor u otra narración.")
 if req.script_job_id:
  sj=fetch_job(req.script_job_id)
  if not sj or sj['agent']!='tefi' or sj['status']!='done':raise HTTPException(400,'El guion elegido no es un guion terminado de Tefi AI.')
 job_id=str(uuid4())
 title=req.title.strip() or f'Reel de {req.duration} s · {len(req.scenes)} escenas'
 flow_clips=[]
 with db() as c:
  for sc in req.scenes:
   r=c.execute("SELECT f.id FROM flow_prompts f JOIN assets a ON a.id=f.clip_asset_id WHERE a.id=? AND a.source='google_flow'",(sc.asset_id,)).fetchone()
   if r:flow_clips.append({'asset_id':sc.asset_id,'flow_prompt_id':r['id']})
 spec=req.model_dump()|{'scene_seconds':round(length,2),'resolution':f'{video.W}x{video.H}','fps':video.FPS,'flow_clips':flow_clips}
 with db() as c:c.execute('INSERT INTO jobs (id,agent,task,status,result,created_at,updated_at,source_job_id,spec,stage,cost_usd) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
  (job_id,'nico',title,'queued','',now(),now(),req.narration_job_id or req.script_job_id,json.dumps(spec,ensure_ascii=False),'esperando turno de render',0.0))
 await broadcast(job_id,'queued')
 start_worker(execute_nico(job_id,spec))
 return {'id':job_id,'status':'queued','scene_seconds':round(length,2)}

async def execute_nico(job_id,spec):
 loop=asyncio.get_running_loop()
 event='error'
 try:
  async with RENDER_LOCK:
   update(job_id,'working',started_at=now(),stage='preparando materiales',progress=0)
   await broadcast(job_id,'started')
   assets={}
   for sc in spec['scenes']:
    a=asset_row(sc['asset_id'])
    if not a:raise video.RenderError('Falta un archivo de las escenas.')
    assets[a['id']]={**a,'path':media_file(a['path'],MEDIA_UPLOADS)}
   narration=None
   if spec.get('narration_job_id'):narration=await asyncio.to_thread(narration_info,fetch_job(spec['narration_job_id']))
   music=None
   if spec.get('music_asset_id'):
    m=asset_row(spec['music_asset_id']);music={'path':media_file(m['path'],MEDIA_UPLOADS)}
   last={'pct':-1,'stage':None}
   def on_progress(stage,frac):
    pct=int(frac*100)
    if pct==last['pct'] and stage==last['stage']:return
    last.update(pct=pct,stage=stage)
    update(job_id,'working',progress=pct,stage=stage)
    asyncio.run_coroutine_threadsafe(broadcast(job_id,'progress'),loop)
   res=await asyncio.to_thread(video.render_reel,spec,assets,narration,music,MEDIA_VIDEO,MEDIA_WORK,job_id,on_progress)
  summary=(f"Reel de {spec['duration']} s · {len(spec['scenes'])} escenas de {res['scene_seconds']} s · "
   f"{'subtítulos: '+res['subtitle_method'] if res['subtitle_method'] else 'sin subtítulos'} · render local en {res['render_seconds']} s · costo de API: US$ 0")
  update(job_id,'done',summary,video_path=rel(res['video']),poster_path=rel(res['poster']),output_duration=res['duration'],
   render_seconds=res['render_seconds'],subtitle_method=res['subtitle_method'],stage=None,progress=100,finished_at=now())
  event='done'
 except asyncio.CancelledError:
  update(job_id,'error','El render fue interrumpido.',stage=None,finished_at=now())
  raise
 except video.RenderError as exc:
  update(job_id,'error',str(exc),stage=None,finished_at=now())
 except Exception as exc:
  print(f'Error en render {job_id}: {type(exc).__name__}: {exc}')
  update(job_id,'error','No se pudo renderizar el reel. Revisa los registros del servidor.',stage=None,finished_at=now())
 finally:await broadcast(job_id,event)

@app.get('/api/jobs/{job_id}/video')
def job_video(job_id:str,download:bool=False):
 row=fetch_job(job_id)
 if not row or not row.get('video_path'):raise HTTPException(404,'Este trabajo no tiene video.')
 path=media_file(row['video_path'],MEDIA_VIDEO)
 if download:return FileResponse(path,media_type='video/mp4',filename=f"reel_parralito_{(row['created_at'] or '')[:10]}_{job_id[:8]}.mp4")
 return FileResponse(path,media_type='video/mp4')

@app.get('/api/jobs/{job_id}/poster')
def job_poster(job_id:str):
 row=fetch_job(job_id)
 if not row or not row.get('poster_path'):raise HTTPException(404,'Sin miniatura.')
 return FileResponse(media_file(row['poster_path'],MEDIA_VIDEO),media_type='image/jpeg')

@app.websocket('/ws')
async def websocket(ws:WebSocket):
 await ws.accept()
 clients.add(ws)
 try:
  await ws.send_text(json.dumps({'type':'snapshot','proposals':radar_proposals(),'radar':radar.status(),'agents':agents(),'jobs':jobs(),'stats':compute_stats(),'settings':settings_payload()}))
  while True:await ws.receive_text()
 except WebSocketDisconnect:pass
 finally:clients.discard(ws)

from services.radar import install as install_radar
# Radar AI: tendencias (fuentes gratuitas), propuestas y aprobación. Claude solo si el usuario lo activa.
radar = install_radar(app, db, now, send_all, broadcast, is_paused, hooks={
 'claude_key':lambda:claude_key(),
 'claude_client':lambda:AsyncAnthropic(api_key=claude_key(),timeout=60.0,max_retries=0),
 'enqueue_claude_job':lambda agent,task,source=None:enqueue_claude_job(agent,task,source),
 'record_cost':lambda *a:record_cost(*a),
 'env_path':ROOT/'.env'})  # solo para guardar YOUTUBE_API_KEY desde el panel (en la propia PC)
init_radar, radar_proposals = radar.initialize, radar.proposals

from services.guiones import install as install_guiones
# Guiones para grabar: Tefi escribe (Claude, costo real), tú subes un clip por toma, Voz narra (con p1p1) y Nico edita.
def track_worker(task):
 workers.add(task)
 task.add_done_callback(workers.discard)

guiones = install_guiones(app, db, now, send_all, broadcast, is_paused, hooks={
 'contexto_path':ROOT/'contexto_parralito.md',
 'claude_key':lambda:claude_key(),
 'claude_client':lambda:AsyncAnthropic(api_key=claude_key(),timeout=120.0,max_retries=1),
 'model':lambda:os.getenv('ANTHROPIC_MODEL','claude-sonnet-4-5'),
 'prices':lambda:(PRICE_IN,PRICE_OUT),
 'update_job':lambda *a,**k:update(*a,**k),
 'start_worker':lambda coro:start_worker(coro),
 'track':track_worker,
 'fetch_job':lambda job_id:fetch_job(job_id),
 'asset_row':lambda aid:asset_row(aid),
 'asset_public':lambda r:asset_public(r),
 'wake_word':lambda:WAKE_WORD,
 'create_voz':lambda text,voice_id:create_voz_job(TaskRequest(agent='voz',task=f'{WAKE_WORD} {text}',voice_id=voice_id)),
 'create_reel':lambda spec:nico_reel(ReelRequest(**spec))})

from services.ajustes import install as install_ajustes
import anthropic  # noqa: E402
async def test_anthropic_key(key):
 # Lista de modelos: comprueba la clave sin gastar tokens.
 try:await AsyncAnthropic(api_key=key,timeout=20.0,max_retries=0).models.list(limit=1)
 except anthropic.AuthenticationError as exc:raise PermissionError from exc
 return {}
async def test_voznelya_key(key):
 # Consulta de la cuenta: comprueba la clave sin gastar créditos.
 try:me=await VoznelyaClient(api_key=key,base_url=os.getenv('VOZNELYA_BASE_URL',DEFAULT_BASE_URL).rstrip('/'),timeout=20.0).me()
 except VoznelyaError as exc:
  if any(c in str(exc) for c in (' 401',' 403')):raise PermissionError from exc
  raise
 return {'creditos':me.get('credit_balance')}
def busy_jobs():
 with db() as c:n=c.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('queued','working')").fetchone()[0]
 return n+(1 if radar.status().get('running') else 0)
ajustes=install_ajustes(app,hooks={'root':lambda:ROOT,'env_path':lambda:ROOT/'.env','db_path':lambda:DB,'test_anthropic':lambda k:test_anthropic_key(k),'test_voznelya':lambda k:test_voznelya_key(k),'busy':lambda:busy_jobs()})

# Recursos compilados de la oficina (JS/CSS, sprites). Va al final para no tapar las rutas de la API.
if OFFICE_DIST.exists():app.mount('/',StaticFiles(directory=OFFICE_DIST),name='office')
