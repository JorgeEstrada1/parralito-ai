"""Acceso con contraseña para cuando la oficina vive en un servidor (OFICINA_SERVIDOR=1).

En la PC (sin OFICINA_SERVIDOR) no cambia nada: la oficina sigue abierta en tu Wi-Fi como siempre.
En el servidor:
- La primera vez pide el código de instalación (OFICINA_CODIGO_INICIAL en .env) y una contraseña nueva.
- La contraseña se guarda como hash scrypt en acceso.json (nunca en texto plano).
- La sesión es una cookie firmada (HttpOnly, SameSite=Lax, Secure con HTTPS) que vale 30 días.
- Todo (páginas, API, WebSocket y medios) exige sesión, salvo la página de acceso.
- Límite de intentos fallidos por IP y global para frenar a quien pruebe contraseñas.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

COOKIE = 'parralito_sesion'
SESSION_DAYS = 30
MIN_PASSWORD = 10
FAILS_PER_IP = 5          # intentos fallidos por IP …
FAILS_WINDOW = 15 * 60    # … cada 15 minutos
FAILS_GLOBAL = 30         # y en total por hora, para frenar intentos repartidos entre muchas IP
PUBLIC_PATHS = {'/acceso', '/api/acceso/estado', '/api/acceso/entrar', '/api/acceso/crear', '/favicon.ico'}


def server_mode() -> bool:
    return os.getenv('OFICINA_SERVIDOR', '').strip().lower() in ('1', 'true', 'si', 'sí')


def _hash(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32).hex()


class EntrarIn(BaseModel):
    clave: str = Field(min_length=1, max_length=200)


class CrearIn(BaseModel):
    codigo: str = Field(min_length=1, max_length=200)
    clave: str = Field(min_length=MIN_PASSWORD, max_length=200)


class CambiarIn(BaseModel):
    actual: str = Field(min_length=1, max_length=200)
    nueva: str = Field(min_length=MIN_PASSWORD, max_length=200)


class Acceso:
    def __init__(self, state_path: Path):
        self.path = Path(state_path)
        self.fails: dict[str, deque] = defaultdict(deque)
        self.global_fails: deque = deque()

    # ---------- estado guardado
    def state(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding='utf-8'))
        except (FileNotFoundError, ValueError):
            return {}

    def _save(self, st: dict):
        tmp = self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps(st), encoding='utf-8')
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.path)

    def configured(self) -> bool:
        return bool(self.state().get('hash'))

    def set_password(self, password: str):
        st = self.state()
        salt = secrets.token_bytes(16)
        st.update(hash=_hash(password, salt), salt=salt.hex(), version=int(st.get('version', 0)) + 1,
                  secret=st.get('secret') or secrets.token_hex(32))
        self._save(st)

    def check_password(self, password: str) -> bool:
        st = self.state()
        if not st.get('hash'):
            return False
        return hmac.compare_digest(_hash(password, bytes.fromhex(st['salt'])), st['hash'])

    # ---------- sesión firmada
    def make_token(self) -> str:
        st = self.state()
        body = base64.urlsafe_b64encode(json.dumps({'v': st['version'], 'exp': int(time.time()) + SESSION_DAYS * 86400}).encode()).decode()
        sig = hmac.new(bytes.fromhex(st['secret']), body.encode(), hashlib.sha256).hexdigest()
        return f'{body}.{sig}'

    def valid_token(self, token: str | None) -> bool:
        if not token or '.' not in token:
            return False
        st = self.state()
        if not st.get('secret') or not st.get('hash'):
            return False
        body, sig = token.rsplit('.', 1)
        good = hmac.new(bytes.fromhex(st['secret']), body.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, good):
            return False
        try:
            data = json.loads(base64.urlsafe_b64decode(body.encode()))
        except ValueError:
            return False
        return data.get('v') == st.get('version') and int(data.get('exp', 0)) > time.time()

    # ---------- límite de intentos
    def _prune(self, q: deque, window: float):
        cutoff = time.time() - window
        while q and q[0] < cutoff:
            q.popleft()

    def blocked(self, ip: str) -> bool:
        q = self.fails[ip]
        self._prune(q, FAILS_WINDOW)
        self._prune(self.global_fails, 3600)
        return len(q) >= FAILS_PER_IP or len(self.global_fails) >= FAILS_GLOBAL

    def fail(self, ip: str):
        now = time.time()
        self.fails[ip].append(now)
        self.global_fails.append(now)


def _cookie_from_scope(scope) -> str | None:
    for k, v in scope.get('headers') or []:
        if k == b'cookie':
            for part in v.decode('latin-1').split(';'):
                name, _, value = part.strip().partition('=')
                if name == COOKIE:
                    return value
    return None


def _is_https(request: Request) -> bool:
    return request.url.scheme == 'https' or request.headers.get('x-forwarded-proto', '') == 'https'


class AccesoMiddleware:
    """Middleware ASGI: exige sesión en HTTP y WebSocket cuando la oficina está en modo servidor."""

    def __init__(self, app, acceso: Acceso):
        self.app, self.acceso = app, acceso

    async def __call__(self, scope, receive, send):
        if scope['type'] not in ('http', 'websocket') or not server_mode():
            return await self.app(scope, receive, send)
        path = scope.get('path', '')
        if path in PUBLIC_PATHS or self.acceso.valid_token(_cookie_from_scope(scope)):
            return await self.app(scope, receive, send)
        if scope['type'] == 'websocket':
            await receive()  # websocket.connect
            await send({'type': 'websocket.close', 'code': 4401})
            return
        if path.startswith('/api/') or path == '/ws':
            resp = JSONResponse({'detail': 'Inicia sesión en la oficina.'}, status_code=401)
        else:
            resp = HTMLResponse('', status_code=303, headers={'Location': '/acceso'})
        await resp(scope, receive, send)


def install(app, state_path: Path):
    acceso = Acceso(state_path)
    app.add_middleware(AccesoMiddleware, acceso=acceso)

    def client_ip(request: Request) -> str:
        return request.client.host if request.client else 'desconocida'

    def login_response(request: Request, payload: dict):
        resp = JSONResponse(payload)
        resp.set_cookie(COOKIE, acceso.make_token(), max_age=SESSION_DAYS * 86400, httponly=True, samesite='lax',
                        secure=_is_https(request), path='/')
        return resp

    @app.get('/acceso', include_in_schema=False)
    def acceso_page():
        return HTMLResponse(LOGIN_HTML)

    @app.get('/api/acceso/estado')
    def acceso_estado(request: Request):
        return {'servidor': server_mode(), 'configurado': acceso.configured(),
                'sesion': acceso.valid_token(request.cookies.get(COOKIE)) if server_mode() else True}

    @app.post('/api/acceso/crear')
    def acceso_crear(body: CrearIn, request: Request):
        if not server_mode():
            raise HTTPException(404, 'Solo en el servidor.')
        if acceso.configured():
            raise HTTPException(409, 'La contraseña ya está creada. Inicia sesión.')
        ip = client_ip(request)
        if acceso.blocked(ip):
            raise HTTPException(429, 'Demasiados intentos. Espera 15 minutos.')
        code = os.getenv('OFICINA_CODIGO_INICIAL', '').strip()
        if len(code) < 12 or not hmac.compare_digest(body.codigo.strip(), code):
            acceso.fail(ip)
            raise HTTPException(403, 'El código de instalación no es correcto.')
        acceso.set_password(body.clave)
        return login_response(request, {'ok': True})

    @app.post('/api/acceso/entrar')
    def acceso_entrar(body: EntrarIn, request: Request):
        if not server_mode():
            return {'ok': True}
        ip = client_ip(request)
        if acceso.blocked(ip):
            raise HTTPException(429, 'Demasiados intentos. Espera 15 minutos.')
        if not acceso.check_password(body.clave):
            acceso.fail(ip)
            raise HTTPException(403, 'Contraseña incorrecta.')
        return login_response(request, {'ok': True})

    @app.post('/api/acceso/salir')
    def acceso_salir():
        resp = JSONResponse({'ok': True})
        resp.delete_cookie(COOKIE, path='/')
        return resp

    @app.post('/api/acceso/cambiar')
    def acceso_cambiar(body: CambiarIn, request: Request):
        if not server_mode():
            raise HTTPException(404, 'Solo en el servidor.')
        ip = client_ip(request)
        if acceso.blocked(ip):
            raise HTTPException(429, 'Demasiados intentos. Espera 15 minutos.')
        if not acceso.check_password(body.actual):
            acceso.fail(ip)
            raise HTTPException(403, 'La contraseña actual no es correcta.')
        acceso.set_password(body.nueva)  # cierra las demás sesiones
        return login_response(request, {'ok': True})

    return acceso


LOGIN_HTML = """<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>EL PARRALITO AI · Acceso</title>
<style>
:root{--bg:#120c1f;--panel:#1d1430;--line:#3a2a5c;--ink:#f3eaff;--muted:#a898c4;--lila:#c9a7ff;--ciruela:#7b3f8c;--crema:#fff7df}
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;background:var(--bg);color:var(--ink);font:16px/1.4 system-ui,sans-serif;padding:16px}
main{width:100%;max-width:380px;background:var(--panel);border:2px solid var(--line);border-radius:12px;padding:24px}
h1{margin:0 0 4px;font-size:20px;letter-spacing:1px}p{margin:0 0 16px;color:var(--muted);font-size:14px}
label{display:block;margin:12px 0 4px;font-size:13px;color:var(--muted)}
input{width:100%;padding:12px;border-radius:8px;border:2px solid var(--line);background:var(--bg);color:var(--ink);font-size:16px}
input:focus{outline:none;border-color:var(--lila)}
button{width:100%;margin-top:18px;padding:12px;border:0;border-radius:8px;background:var(--lila);color:#1a1229;font-weight:700;font-size:16px;cursor:pointer}
button:disabled{opacity:.6}.err{color:#ff9b9b;min-height:20px;margin-top:12px;font-size:14px}.hidden{display:none}
</style></head><body><main>
<h1>EL PARRALITO AI</h1><p id="sub">Oficina de agentes · Talento que da frutos</p>
<form id="f" class="hidden">
 <div id="setup" class="hidden">
  <label for="codigo">Código de instalación</label><input id="codigo" autocomplete="one-time-code">
 </div>
 <label for="clave" id="lclave">Contraseña</label><input id="clave" type="password" autocomplete="current-password">
 <div id="setup2" class="hidden"><label for="clave2">Repite la contraseña</label><input id="clave2" type="password" autocomplete="new-password"></div>
 <button id="b">Entrar</button><div class="err" id="e" role="alert"></div>
</form></main>
<script>
const $=id=>document.getElementById(id);let setup=false;
fetch('/api/acceso/estado').then(r=>r.json()).then(s=>{
 if(!s.servidor||s.sesion){location.href='/';return}
 setup=!s.configurado;$('f').classList.remove('hidden');
 if(setup){$('setup').classList.remove('hidden');$('setup2').classList.remove('hidden');$('lclave').textContent='Crea tu contraseña (mínimo 10 caracteres)';
  $('clave').autocomplete='new-password';$('b').textContent='Crear contraseña y entrar';$('sub').textContent='Primera vez: usa el código de instalación del servidor.';$('codigo').focus()}
 else $('clave').focus()});
$('f').onsubmit=async e=>{e.preventDefault();$('e').textContent='';
 if(setup&&$('clave').value!==$('clave2').value){$('e').textContent='Las contraseñas no coinciden.';return}
 $('b').disabled=true;
 try{const r=await fetch(setup?'/api/acceso/crear':'/api/acceso/entrar',{method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify(setup?{codigo:$('codigo').value,clave:$('clave').value}:{clave:$('clave').value})});
  if(r.ok){location.href='/';return}
  const d=await r.json().catch(()=>({}));$('e').textContent=typeof d.detail==='string'?d.detail:'Revisa los datos (la contraseña necesita al menos 10 caracteres).'}
 catch{$('e').textContent='No hay conexión con la oficina.'}finally{$('b').disabled=false}};
</script></body></html>"""
