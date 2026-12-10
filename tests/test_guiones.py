"""Pruebas de «Guiones para grabar»: Claude y Voznelya simulados (sin gasto), FFmpeg real para el reel,
base de datos y carpetas de medios temporales."""
import json
import os
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ['RADAR_SCHEDULER'] = '0'
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from services import guiones as gmod  # noqa: E402
from services import video  # noqa: E402

FFMPEG, _ = video.find_ffmpeg()


def guion(n_tomas=3, palabras=20, titulo='Regalos según tu presupuesto'):
    return {'titulo': titulo, 'idea': 'Tres rangos de precio.', 'narracion': ' '.join(['regalo'] * (palabras - 1)) + ' nomás.',
            'tomas': [f'Toma {i + 1} en la tienda' for i in range(n_tomas)], 'texto_publicar': '¿Cuál es tu presupuesto?',
            'hashtags': ['#ElParralito', '#Tarija', 'sin-almohadilla']}


class FakeTefi:
    calls = []
    reply = None

    def __init__(self, **kw):
        self.messages = self

    async def create(self, **kw):
        FakeTefi.calls.append(kw)
        text = FakeTefi.reply if FakeTefi.reply is not None else '```json\n' + json.dumps({'guiones': [guion(), guion(titulo='Amigo secreto')]}) + '\n```'
        return types.SimpleNamespace(content=[types.SimpleNamespace(type='text', text=text)],
                                     usage=types.SimpleNamespace(input_tokens=1500, output_tokens=900))


class FakeVoz:
    """Voznelya simulada: devuelve un MP3 real de `seconds` segundos generado con FFmpeg."""
    voice_id = 'voz-defecto'
    seconds = 8.0
    calls = []

    async def create_tts(self, text, voice_id=None):
        FakeVoz.calls.append((text, voice_id))
        return {'id': f'tts-{len(FakeVoz.calls)}', 'status': 'pending'}

    async def wait(self, task_id, on_update=None):
        if on_update:
            await on_update({'status': 'processing', 'progress': 50})
        return {'status': 'completed', 'result': {'audio_url': 'https://example.invalid/a.mp3'}, 'credits_deducted': 12, 'characters_used': 100}

    async def download(self, url, dest):
        subprocess.run([FFMPEG, '-y', '-loglevel', 'error', '-f', 'lavfi', '-i', f'sine=frequency=440:duration={FakeVoz.seconds}',
                        '-c:a', 'libmp3lame', str(dest)], check=True)
        return Path(dest).stat().st_size


def make_clip(path, seconds=6):
    subprocess.run([FFMPEG, '-y', '-loglevel', 'error', '-f', 'lavfi', '-i', f'testsrc=size=320x568:rate=30:duration={seconds}',
                    '-pix_fmt', 'yuv420p', str(path)], check=True)


class Guiones(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.ctx_file = t / 'contexto_parralito.md'
        self.ctx_file.write_text('# Datos\n- EL PARRALITO, calle 15 de Abril esquina O\'Connor. Envolvemos por 2 Bs.\n', encoding='utf-8')
        FakeTefi.calls, FakeTefi.reply, FakeVoz.calls, FakeVoz.seconds = [], None, [], 8.0
        self.patches = [
            patch.object(main, 'DB', t / 'office.db'),
            patch.object(main, 'MEDIA_AUDIO', t / 'media' / 'audio'), patch.object(main, 'MEDIA_VIDEO', t / 'media' / 'video'),
            patch.object(main, 'MEDIA_UPLOADS', t / 'media' / 'uploads'), patch.object(main, 'MEDIA_WORK', t / 'media' / 'work'),
            patch.object(main, 'ROOT', t),
            patch.object(main.guiones, 'contexto_path', self.ctx_file),
            patch.object(main, 'AsyncAnthropic', FakeTefi),
            patch.object(main, 'claude_key', lambda: 'clave-de-prueba'),
            patch.object(main, 'get_voice_provider', lambda: FakeVoz()),
            patch.object(gmod, 'POLL_SECONDS', 0.05),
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

    # ---------- utilidades
    def wait(self, cond, timeout=90):
        end = time.time() + timeout
        while time.time() < end:
            v = cond()
            if v:
                return v
            time.sleep(0.1)
        self.fail('tiempo de espera agotado')

    def escribir(self, **kw):
        body = {'pedido': 'Navidad: regalos por presupuesto', 'cantidad': 2, 'duracion': 15, **kw}
        r = self.c.post('/api/guiones/escribir', json=body)
        self.assertEqual(r.status_code, 202, r.text)
        jid = r.json()['tefi_job_id']
        return self.wait(lambda: (j := self.c.get(f'/api/jobs/{jid}').json())['status'] in ('done', 'error') and j)

    def subir(self, n):
        files = []
        for i in range(n):
            p = Path(self.tmp.name) / f'toma{i}.mp4'
            make_clip(p)
            files.append(('files', (p.name, p.read_bytes(), 'video/mp4')))
        r = self.c.post('/api/nico/uploads', files=files, data={'authorized': 'false'})
        self.assertEqual(r.status_code, 200, r.text)
        saved = r.json()['saved']
        self.assertEqual(len(saved), n, r.json())
        return [a['id'] for a in saved]

    def listo(self, gid, ids):
        for i, aid in enumerate(ids):
            r = self.c.put(f'/api/guiones/{gid}/tomas/{i}', json={'asset_id': aid})
            self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    # ---------- pruebas
    def test_tefi_escribe_un_lote_con_una_sola_llamada_y_costo_real(self):
        job = self.escribir()
        self.assertEqual(job['status'], 'done', job['result'])
        self.assertEqual(len(FakeTefi.calls), 1)
        kw = FakeTefi.calls[0]
        self.assertIn('15 de Abril', kw['messages'][0]['content'])            # usa el contexto editable de la tienda
        self.assertIn('Navidad: regalos por presupuesto', kw['messages'][0]['content'])
        self.assertIn('como máximo 30 palabras', kw['system'])
        self.assertAlmostEqual(job['cost_usd'], (1500 * main.PRICE_IN + 900 * main.PRICE_OUT) / 1e6)
        self.assertEqual((job['input_tokens'], job['output_tokens'], job['agent']), (1500, 900, 'tefi'))
        gs = self.c.get('/api/guiones').json()
        self.assertEqual([g['titulo'] for g in gs], ['Regalos según tu presupuesto', 'Amigo secreto'])
        g = gs[0]
        self.assertEqual((g['estado'], g['duracion'], len(g['tomas']), g['completo']), ('por_grabar', 15, 3, False))
        self.assertEqual(g['hashtags'], ['#ElParralito', '#Tarija'])            # descarta lo que no es hashtag
        self.assertEqual(g['max_palabras'], 30)
        self.assertGreater(g['grabar_segundos'], g['segundos_por_toma'])
        self.assertIn('VOZ EN OFF', job['result'])                              # legible en el historial de Tefi

    def test_respuesta_sin_formato_queda_en_error_con_su_costo(self):
        FakeTefi.reply = 'Aquí tienes ideas sueltas, sin JSON.'
        job = self.escribir()
        self.assertEqual(job['status'], 'error')
        self.assertIn('formato esperado', job['result'])
        self.assertGreater(job['cost_usd'], 0)
        self.assertEqual(self.c.get('/api/guiones').json(), [])

    def test_guion_con_pocas_tomas_se_descarta(self):
        FakeTefi.reply = json.dumps({'guiones': [guion(n_tomas=1), guion(n_tomas=4, titulo='Bueno')]})
        self.assertEqual(self.escribir()['status'], 'done')
        self.assertEqual([g['titulo'] for g in self.c.get('/api/guiones').json()], ['Bueno'])

    def test_bloqueos_sin_clave_en_pausa_y_sin_contexto(self):
        with patch.object(main, 'claude_key', lambda: ''):
            self.assertEqual(self.c.post('/api/guiones/escribir', json={'pedido': 'Navidad'}).status_code, 503)
        self.c.post('/api/settings/pause', json={'paused': True})
        self.assertEqual(self.c.post('/api/guiones/escribir', json={'pedido': 'Navidad'}).status_code, 423)
        self.c.post('/api/settings/pause', json={'paused': False})
        self.ctx_file.write_text('', encoding='utf-8')
        self.assertEqual(self.c.post('/api/guiones/escribir', json={'pedido': 'Navidad'}).status_code, 400)
        self.assertEqual(FakeTefi.calls, [])

    def test_contexto_se_lee_y_se_guarda(self):
        self.assertIn('15 de Abril', self.c.get('/api/guiones/contexto').json()['texto'])
        r = self.c.put('/api/guiones/contexto', json={'texto': '# Datos nuevos\r\n- Marca de prueba: velas artesanales\r\n'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.ctx_file.read_text(encoding='utf-8'), '# Datos nuevos\n- Marca de prueba: velas artesanales\n')
        self.assertEqual(self.c.put('/api/guiones/contexto', json={'texto': 'corto'}).status_code, 422)

    def test_flujo_completo_tomas_voz_y_reel(self):
        self.escribir()
        gid = self.c.get('/api/guiones').json()[0]['id']
        ids = self.subir(3)
        # Validaciones antes de gastar
        self.c.put(f'/api/guiones/{gid}/tomas/0', json={'asset_id': ids[0]})
        r = self.c.post(f'/api/guiones/{gid}/producir', json={'confirmacion': 'p1p1'})
        self.assertEqual(r.status_code, 400)
        self.assertIn('Falta subir las tomas 2, 3', r.json()['detail'])
        self.assertEqual(self.c.put(f'/api/guiones/{gid}/tomas/9', json={'asset_id': ids[0]}).status_code, 404)
        g = self.listo(gid, ids)
        self.assertEqual((g['estado'], g['completo']), ('listo', True))
        r = self.c.post(f'/api/guiones/{gid}/producir', json={'confirmacion': 'hola'})
        self.assertEqual(r.status_code, 400)
        self.assertIn('p1p1', r.json()['detail'])
        self.assertEqual(FakeVoz.calls, [])
        # Producir: Voz con la narración tal cual y luego Nico con las tomas en orden
        r = self.c.post(f'/api/guiones/{gid}/producir', json={'confirmacion': 'P1P1 '})
        self.assertEqual(r.status_code, 202, r.text)
        self.assertFalse(r.json()['voz_reutilizada'])
        self.assertEqual(self.c.post(f'/api/guiones/{gid}/producir', json={'confirmacion': 'p1p1'}).status_code, 409)
        g = self.wait(lambda: (x := self.c.get(f'/api/guiones/{gid}').json())['estado'] in ('terminado', 'error') and x, timeout=180)
        self.assertEqual(g['estado'], 'terminado', g['error'])
        self.assertEqual(len(FakeVoz.calls), 1)
        self.assertEqual(FakeVoz.calls[0][0], guion()['narracion'])
        nico = self.c.get(f"/api/jobs/{g['nico']['id']}").json()
        spec = json.loads(nico['spec'])
        self.assertEqual([s['asset_id'] for s in spec['scenes']], ids)
        self.assertEqual((spec['duration'], spec['narration_job_id'], spec['subtitles']), (15, g['voz']['id'], True))
        self.assertAlmostEqual(nico['output_duration'], 15, delta=0.3)
        self.assertEqual(self.c.get(g['nico']['video_url']).status_code, 200)
        # Cambiar una toma y producir de nuevo: reutiliza el audio (sin gastar créditos otra vez)
        self.c.put(f'/api/guiones/{gid}/tomas/2', json={'asset_id': ids[0]})
        r = self.c.post(f'/api/guiones/{gid}/producir', json={})          # sin gasto: no pide p1p1
        self.assertTrue(r.json()['voz_reutilizada'])
        g2 = self.wait(lambda: (x := self.c.get(f'/api/guiones/{gid}').json())['estado'] in ('terminado', 'error') and x, timeout=180)
        self.assertEqual(g2['estado'], 'terminado', g2['error'])
        self.assertEqual(len(FakeVoz.calls), 1)
        self.assertNotEqual(g2['nico']['id'], g['nico']['id'])

    def test_editar_narracion_obliga_a_nueva_voz(self):
        self.escribir()
        gid = self.c.get('/api/guiones').json()[0]['id']
        with main.db() as c:
            c.execute("INSERT INTO jobs (id,agent,task,status,result,created_at,updated_at,audio_path) VALUES ('v1','voz','p1p1 x','done','x','t','t','media/audio/v1.mp3')")
            c.execute("UPDATE guiones SET voz_job_id='v1', voz_huella=? WHERE id=?", (gmod.huella(guion()['narracion']), gid))
        self.assertTrue(self.c.get(f'/api/guiones/{gid}').json()['voz_reutilizable'])
        g = self.c.put(f'/api/guiones/{gid}', json={'narracion': 'Otra narración más corta.'}).json()
        self.assertFalse(g['voz_reutilizable'])
        self.assertEqual(self.c.put(f'/api/guiones/{gid}', json={'narracion': '   '}).status_code, 400)
        g = self.c.put(f'/api/guiones/{gid}', json={'tomas': ['A', 'B', 'C', 'D'], 'duracion': 30}).json()
        self.assertEqual((len(g['tomas']), g['duracion'], g['max_palabras']), (4, 30, 62))
        self.assertEqual(self.c.put(f'/api/guiones/{gid}', json={'tomas': ['x'] * 5, 'duracion': 15}).status_code, 400)

    def test_narracion_larga_queda_en_error_claro(self):
        FakeVoz.seconds = 20.0                                      # el audio no entra en un reel de 15 s
        self.escribir()
        gid = self.c.get('/api/guiones').json()[0]['id']
        self.listo(gid, self.subir(3))
        self.assertEqual(self.c.post(f'/api/guiones/{gid}/producir', json={'confirmacion': 'p1p1'}).status_code, 202)
        g = self.wait(lambda: (x := self.c.get(f'/api/guiones/{gid}').json())['estado'] in ('terminado', 'error') and x)
        self.assertEqual(g['estado'], 'error')
        self.assertIn('no entra en 15 s', g['error'])
        # Subir la duración a 30 s reutiliza el mismo audio
        g = self.c.put(f'/api/guiones/{gid}', json={'duracion': 30}).json()
        self.assertTrue(g['voz_reutilizable'])

    def test_reinicio_durante_produccion(self):
        self.escribir()
        gid = self.c.get('/api/guiones').json()[0]['id']
        with main.db() as c:
            c.execute("UPDATE guiones SET estado='produciendo' WHERE id=?", (gid,))
        self.ctx.__exit__(None, None, None)
        self.ctx = TestClient(main.app)
        self.c = self.ctx.__enter__()
        g = self.c.get(f'/api/guiones/{gid}').json()
        self.assertEqual(g['estado'], 'error')
        self.assertIn('reiniciar', g['error'])

    def test_no_acepta_un_segundo_lote_mientras_tefi_escribe(self):
        with main.db() as c:
            c.execute("INSERT INTO jobs (id,agent,task,status,result,created_at,updated_at) VALUES ('t1','tefi','Guiones para grabar · 1 × 30 s · x','working','','t','t')")
        self.assertEqual(self.c.post('/api/guiones/escribir', json={'pedido': 'Navidad'}).status_code, 409)


if __name__ == '__main__':
    unittest.main()
