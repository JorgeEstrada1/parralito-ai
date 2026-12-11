"""Pruebas del modo servidor: acceso con contraseña, ajustes de claves y actualización desde git.
Sin llamadas reales: las pruebas de claves están simuladas y el repositorio git es local y temporal."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ['RADAR_SCHEDULER'] = '0'
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402
from services import acceso as acceso_mod  # noqa: E402
from services import ajustes as ajustes_mod  # noqa: E402

CODE = 'codigo-de-prueba-1234'
GOOD = 'una-clave-larga-segura'
ANTHROPIC_FAKE = 'sk-ant-' + 'x' * 40


def git(cwd, *args):
    subprocess.run(['git', '-C', str(cwd), *args], check=True, capture_output=True)


class Base(unittest.TestCase):
    server = True

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.t = Path(self.tmp.name)
        env = {'OFICINA_SERVIDOR': '1' if self.server else '', 'OFICINA_CODIGO_INICIAL': CODE}
        self.patches = [
            patch.dict(os.environ, env),
            patch.object(main, 'DB', t / 'office.db'),
            patch.object(main, 'ROOT', t),
            patch.object(main.acceso, 'path', t / 'acceso.json'),
            patch.object(main.acceso, 'fails', __import__('collections').defaultdict(__import__('collections').deque)),
            patch.object(main.acceso, 'global_fails', __import__('collections').deque()),
        ]
        for p in self.patches:
            p.start()
        self.ctx = TestClient(main.app)
        self.c = self.ctx.__enter__()

    def tearDown(self):
        self.ctx.__exit__(None, None, None)
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def crear(self, client=None):
        r = (client or self.c).post('/api/acceso/crear', json={'codigo': CODE, 'clave': GOOD})
        self.assertEqual(r.status_code, 200, r.text)
        return r


class ModoPC(Base):
    server = False

    def test_en_la_pc_todo_sigue_abierto(self):
        self.assertEqual(self.c.get('/api/agents').status_code, 200)
        self.assertEqual(self.c.get('/api/acceso/estado').json(), {'servidor': False, 'configurado': False, 'sesion': True})
        with self.c.websocket_connect('/ws') as ws:
            self.assertEqual(json.loads(ws.receive_text())['type'], 'snapshot')

    def test_en_la_pc_los_ajustes_solo_desde_la_propia_pc(self):
        r = self.c.put('/api/ajustes/clave', json={'nombre': 'anthropic', 'valor': ANTHROPIC_FAKE})
        self.assertEqual(r.status_code, 403)                       # el cliente de prueba no es 127.0.0.1
        self.assertEqual(self.c.post('/api/acceso/crear', json={'codigo': CODE, 'clave': GOOD}).status_code, 404)


class Acceso(Base):
    def test_sin_sesion_todo_esta_cerrado(self):
        self.assertEqual(self.c.get('/api/agents').status_code, 401)
        self.assertEqual(self.c.get('/api/guiones').status_code, 401)
        self.assertEqual(self.c.get('/api/jobs/x/video').status_code, 401)
        r = self.c.get('/', follow_redirects=False)
        self.assertEqual((r.status_code, r.headers['location']), (303, '/acceso'))
        self.assertEqual(self.c.get('/sprites/props/grape_sign.png', follow_redirects=False).status_code, 303)
        self.assertIn('Código de instalación', self.c.get('/acceso').text)
        with self.assertRaises(WebSocketDisconnect):
            with self.c.websocket_connect('/ws') as ws:
                ws.receive_text()
        self.assertEqual(self.c.get('/api/acceso/estado').json(), {'servidor': True, 'configurado': False, 'sesion': False})

    def test_primera_vez_con_codigo_y_luego_entrar(self):
        self.assertEqual(self.c.post('/api/acceso/crear', json={'codigo': 'malo', 'clave': GOOD}).status_code, 403)
        self.assertEqual(self.c.post('/api/acceso/crear', json={'codigo': CODE, 'clave': 'corta'}).status_code, 422)
        r = self.crear()
        self.assertIn('httponly', r.headers['set-cookie'].lower())
        st = json.loads((self.t / 'acceso.json').read_text())
        self.assertNotIn(GOOD, json.dumps(st))                     # solo el hash
        self.assertEqual(self.c.get('/api/agents').status_code, 200)
        with self.c.websocket_connect('/ws') as ws:
            self.assertEqual(json.loads(ws.receive_text())['type'], 'snapshot')
        self.assertEqual(self.c.post('/api/acceso/crear', json={'codigo': CODE, 'clave': GOOD}).status_code, 409)
        self.c.post('/api/acceso/salir')
        self.assertEqual(self.c.get('/api/agents').status_code, 401)
        self.assertEqual(self.c.post('/api/acceso/entrar', json={'clave': 'otra-clave-cualquiera'}).status_code, 403)
        self.assertEqual(self.c.post('/api/acceso/entrar', json={'clave': GOOD}).status_code, 200)
        self.assertEqual(self.c.get('/api/agents').status_code, 200)

    def test_sin_codigo_configurado_no_se_puede_crear(self):
        with patch.dict(os.environ, {'OFICINA_CODIGO_INICIAL': ''}):
            self.assertEqual(self.c.post('/api/acceso/crear', json={'codigo': '', 'clave': GOOD}).status_code, 422)
            self.assertEqual(self.c.post('/api/acceso/crear', json={'codigo': 'x', 'clave': GOOD}).status_code, 403)

    def test_limite_de_intentos(self):
        self.crear()
        self.c.post('/api/acceso/salir')
        for _ in range(acceso_mod.FAILS_PER_IP):
            self.assertEqual(self.c.post('/api/acceso/entrar', json={'clave': 'equivocada-123'}).status_code, 403)
        self.assertEqual(self.c.post('/api/acceso/entrar', json={'clave': GOOD}).status_code, 429)

    def test_cambiar_contrasena_cierra_las_otras_sesiones_y_rechaza_cookies_falsas(self):
        self.crear()
        old = self.c.cookies.get(acceso_mod.COOKIE)
        r = self.c.post('/api/acceso/cambiar', json={'actual': GOOD, 'nueva': 'otra-clave-muy-larga'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.c.get('/api/agents').status_code, 200)             # esta sesión sigue
        with TestClient(main.app, cookies={acceso_mod.COOKIE: old}) as other:
            self.assertEqual(other.get('/api/agents').status_code, 401)          # la vieja ya no
        body, sig = old.rsplit('.', 1)
        with TestClient(main.app, cookies={acceso_mod.COOKIE: body + '.' + '0' * len(sig)}) as fake:
            self.assertEqual(fake.get('/api/agents').status_code, 401)


class Ajustes(Base):
    def setUp(self):
        super().setUp()
        self.crear()

    def test_guardar_clave_probada_sin_devolverla(self):
        async def ok(key):
            return {}

        async def rechazada(key):
            raise PermissionError

        self.assertEqual(self.c.put('/api/ajustes/clave', json={'nombre': 'anthropic', 'valor': 'no-es-una-clave'}).status_code, 422)
        with patch.object(main, 'test_anthropic_key', rechazada):
            r = self.c.put('/api/ajustes/clave', json={'nombre': 'anthropic', 'valor': ANTHROPIC_FAKE})
            self.assertEqual(r.status_code, 400)
        self.assertFalse((self.t / '.env').exists())
        (self.t / '.env').write_text('OFICINA_SERVIDOR=1\nVOZ_WAKE_WORD=p1p1\n')
        with patch.object(main, 'test_anthropic_key', ok), patch.dict(os.environ, {}):
            r = self.c.put('/api/ajustes/clave', json={'nombre': 'anthropic', 'valor': ANTHROPIC_FAKE})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertNotIn(ANTHROPIC_FAKE, r.text)
            self.assertEqual(os.environ['ANTHROPIC_API_KEY'], ANTHROPIC_FAKE)
            a = self.c.get('/api/ajustes').json()
            self.assertTrue(a['claves']['anthropic'])
            self.assertNotIn(ANTHROPIC_FAKE, json.dumps(a))
        self.assertEqual((self.t / '.env').read_text(), f'OFICINA_SERVIDOR=1\nVOZ_WAKE_WORD=p1p1\nANTHROPIC_API_KEY={ANTHROPIC_FAKE}\n')

    def test_actualizar_desde_git_con_respaldo_y_reinicio(self):
        self.assertEqual(self.c.post('/api/ajustes/actualizar').status_code, 400)  # sin .git
        origin, root = self.t / 'origin', self.t / 'root'
        origin.mkdir()
        git(origin, 'init', '-q', '-b', 'main')
        git(origin, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'uno')
        subprocess.run(['git', 'clone', '-q', str(origin), str(root)], check=True, capture_output=True)
        (root / 'office.db').write_bytes(b'')
        with patch.object(main, 'ROOT', root), patch.object(main, 'DB', self.t / 'office.db'):
            with patch.object(ajustes_mod.os, 'kill') as kill:
                r = self.c.post('/api/ajustes/actualizar')
                self.assertEqual(r.json()['actualizado'], False, r.text)
                git(origin, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'dos')
                with main.db() as c:
                    c.execute("INSERT INTO jobs (id,agent,task,status,result,created_at,updated_at) VALUES ('j','nico','x','working','','t','t')")
                self.assertEqual(self.c.post('/api/ajustes/actualizar').status_code, 409)   # no corta un render
                with main.db() as c:
                    c.execute("UPDATE jobs SET status='done' WHERE id='j'")
                r = self.c.post('/api/ajustes/actualizar')
                self.assertTrue(r.json()['actualizado'], r.text)
                import time
                time.sleep(2)
                kill.assert_called_once()
        self.assertEqual(len(list((root / 'respaldos_db').glob('office-*.db'))), 2)


if __name__ == '__main__':
    unittest.main()
