"""Ajustes de la oficina: claves (guardadas solo en el .env del servidor) y actualización desde GitHub.

- Las claves se prueban antes de guardarlas, con llamadas que no gastan: Anthropic (lista de modelos) y
  Voznelya (consulta de la cuenta). YouTube usa la ruta de Radar, que gasta 1 unidad de cuota gratuita.
- Nunca se devuelve una clave: solo si está configurada o no.
- «Actualizar oficina» (solo en el servidor): copia de seguridad de la base, git pull del repositorio,
  pip install si cambió requirements.txt y reinicio del servicio (systemd lo vuelve a levantar).
"""
from __future__ import annotations

import asyncio
import os
import re
import signal
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from services.acceso import server_mode
from services.radar import LOCAL_HOSTS, write_env_value

CLAVES = {
    'anthropic': ('ANTHROPIC_API_KEY', re.compile(r'^sk-ant-[A-Za-z0-9_\-]{20,200}$'), 'Empieza con «sk-ant-».'),
    'voznelya': ('VOZNELYA_API_KEY', re.compile(r'^[A-Za-z0-9_\-\.]{16,200}$'), 'Copia la «Clave de API» de voznelya.site/docs.'),
}
PLACEHOLDERS = ('', 'pon_tu_clave_aqui', 'tu_clave')
BACKUPS_KEEP = 10


class ClaveIn(BaseModel):
    nombre: Literal['anthropic', 'voznelya']
    valor: str = Field(min_length=10, max_length=300)


def configured(var):
    v = os.getenv(var, '').strip()
    return bool(v) and v not in PLACEHOLDERS and not v.startswith('pon_tu')


def git(root, *args, timeout=120):
    r = subprocess.run(['git', '-C', str(root), *args], capture_output=True, text=True, timeout=timeout)
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout).strip()[-400:])
    return r.stdout.strip()


def backup_db(db_path: Path, folder: Path, keep=BACKUPS_KEEP) -> Path | None:
    """Copia consistente de office.db (API de respaldo de SQLite). Conserva las últimas `keep`."""
    if not db_path.exists():
        return None
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"office-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')}.db"
    src, dst = sqlite3.connect(db_path), sqlite3.connect(dest)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    for old in sorted(folder.glob('office-*.db'))[:-keep]:
        old.unlink(missing_ok=True)
    return dest


def install(app, hooks):
    """hooks: root(), env_path(), db_path() (rutas, se leen en cada uso), test_anthropic, test_voznelya, busy."""
    state = {'updating': False}

    def allowed(request: Request):
        # En el servidor, el middleware de acceso ya exigió sesión. En la PC, solo desde la propia PC.
        if server_mode():
            return
        host = request.client.host if request.client else ''
        if host not in LOCAL_HOSTS:
            raise HTTPException(403, 'Por seguridad, los ajustes solo se cambian desde la PC de la oficina (http://127.0.0.1:8000).')

    def version():
        root = hooks['root']()
        try:
            return {'commit': git(root, 'rev-parse', '--short', 'HEAD', timeout=10),
                    'fecha': git(root, 'log', '-1', '--format=%cI', timeout=10)}
        except Exception:
            return {'commit': None, 'fecha': None}

    @app.get('/api/ajustes')
    def ajustes():
        return {'servidor': server_mode(),
                'claves': {'anthropic': configured('ANTHROPIC_API_KEY'), 'voznelya': configured('VOZNELYA_API_KEY'),
                           'youtube': configured('YOUTUBE_API_KEY')},
                'version': version(), 'actualizable': server_mode() and (hooks['root']() / '.git').exists()}

    @app.put('/api/ajustes/clave')
    async def guardar_clave(body: ClaveIn, request: Request):
        allowed(request)
        var, pattern, hint = CLAVES[body.nombre]
        value = body.valor.strip()
        if not pattern.fullmatch(value):
            raise HTTPException(422, f'Esa clave no tiene el formato esperado. {hint}')
        try:
            info = await hooks['test_' + body.nombre](value)
        except PermissionError:
            raise HTTPException(400, 'El servicio rechazó la clave. Revisa que esté completa y activa.')
        except Exception as exc:
            raise HTTPException(502, f'No se pudo probar la clave ahora ({type(exc).__name__}). Intenta de nuevo.')
        write_env_value(hooks['env_path'](), var, value)
        os.environ[var] = value
        return {'configurada': True, 'nota': 'Clave probada sin gasto y guardada en el servidor.', **(info or {})}

    @app.post('/api/ajustes/actualizar')
    async def actualizar(request: Request):
        allowed(request)
        root = hooks['root']()
        if not server_mode() or not (root / '.git').exists():
            raise HTTPException(400, 'La actualización automática solo funciona en el servidor instalado desde GitHub.')
        if state['updating']:
            raise HTTPException(409, 'Ya se está actualizando.')
        busy = hooks['busy']()
        if busy:
            raise HTTPException(409, f'Hay {busy} trabajo(s) en curso. Espera a que terminen para actualizar.')
        state['updating'] = True
        try:
            before = await asyncio.to_thread(git, root, 'rev-parse', 'HEAD')
            await asyncio.to_thread(backup_db, hooks['db_path'](), root / 'respaldos_db')
            await asyncio.to_thread(git, root, 'pull', '--ff-only', timeout=180)
            after = await asyncio.to_thread(git, root, 'rev-parse', 'HEAD')
            if before == after:
                state['updating'] = False
                return {'actualizado': False, 'mensaje': 'La oficina ya tenía la última versión.', 'version': version()}
            changed = (await asyncio.to_thread(git, root, 'diff', '--name-only', before, after)).splitlines()
            if 'requirements.txt' in changed:
                r = await asyncio.to_thread(subprocess.run, [sys.executable, '-m', 'pip', 'install', '-q', '-r', str(root / 'requirements.txt')],
                                            capture_output=True, text=True, timeout=600)
                if r.returncode:
                    raise RuntimeError('pip: ' + (r.stderr or r.stdout)[-300:])
        except Exception as exc:
            state['updating'] = False
            raise HTTPException(500, f'No se pudo actualizar: {exc}')
        # Reinicio ordenado: systemd (Restart=always) vuelve a levantar la oficina con el código nuevo.
        asyncio.get_running_loop().call_later(1.5, os.kill, os.getpid(), signal.SIGTERM)
        return {'actualizado': True, 'cambios': len(changed), 'version': {'commit': after[:7]},
                'mensaje': 'Actualizada. La oficina se reinicia en unos segundos.'}

    return {'backup_db': lambda: backup_db(hooks['db_path'](), hooks['root']() / 'respaldos_db')}
