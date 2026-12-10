"""Integration tests use a temporary DB and forbid provider execution."""
import gc
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ['RADAR_SCHEDULER'] = '0'
import main
from fastapi.testclient import TestClient
from services.radar import SEED_ID

class RadarFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db = main.DB
        main.DB = Path(self.tmp.name) / 'office.db'
        self.provider = patch.object(main, 'AsyncAnthropic', side_effect=AssertionError('Provider forbidden'))
        self.provider.start()
        self.worker = patch.object(main, 'start_worker', side_effect=AssertionError('Worker forbidden'))
        self.worker.start()
        self.ctx = TestClient(main.app)
        self.client = self.ctx.__enter__()
        self.url = '/api/radar/proposals/' + SEED_ID

    def tearDown(self):
        self.ctx.__exit__(None, None, None)
        self.worker.stop()
        self.provider.stop()
        main.DB = self.old_db
        gc.collect()
        self.tmp.cleanup()

    def review(self, revision, approved=True):
        return {'revision': revision, 'approved': approved, 'reviewer': 'Revisor de prueba'}

    def recv(self, ws, kind):
        while True:  # Radar también envía mensajes 'radar_status' con su estado
            m = ws.receive_json()
            if m.get('type') == kind:
                return m

    def send(self):
        return self.client.post(self.url + '/approve-send', json=self.review(1))

    def test_full_flow_and_websocket(self):
        with self.client.websocket_connect('/ws') as ws:
            snapshot = ws.receive_json()
            self.assertEqual(snapshot['proposals'][0]['status'], 'pending_approval')
            self.assertEqual(len(snapshot['agents']), 7)
            self.assertEqual(self.send().status_code, 200)
            self.assertEqual(self.recv(ws, 'job')['job']['agent'], 'parri')
            self.assertEqual(self.recv(ws, 'radar')['event'], 'proposal.sent')
            row = self.client.get('/api/radar/proposals').json()[0]
            self.assertEqual(row['status'], 'draft_review')
            # Synthetic fixtures only; never applied to the real inventory/database.
            draft = re.sub(r'\[[^\]]+\]', 'DATO CONFIRMADO DE PRUEBA', row['draft'])
            r = self.client.post(self.url + '/draft', json={'draft': draft, 'revision': 2})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(self.recv(ws, 'radar')['event'], 'draft.updated')
            r = self.client.post(self.url + '/approve-script', json=self.review(3))
            self.assertEqual(r.status_code, 200)
            self.assertEqual(self.recv(ws, 'job')['job']['agent'], 'tefi')
            self.assertEqual(self.recv(ws, 'radar')['event'], 'script.approved')
        jobs = self.client.get('/api/jobs').json()
        self.assertEqual(len(jobs), 2)
        self.assertTrue(all(j['cost_usd'] == 0 for j in jobs))
        self.assertEqual(len(self.client.get(self.url + '/events').json()), 3)
        main.init_radar()
        self.assertEqual(self.client.get('/api/radar/proposals').json()[0]['status'], 'script_approved')
        self.assertEqual(self.client.post(self.url + '/approve-script', json=self.review(4)).status_code, 409)

    def test_approval_guards(self):
        self.assertEqual(self.client.post(self.url + '/approve-send', json=self.review(1, False)).status_code, 400)
        main.set_setting('paused', '1')
        self.assertEqual(self.send().status_code, 423)
        main.set_setting('paused', '0')
        self.assertEqual(self.send().status_code, 200)
        self.assertEqual(self.send().status_code, 409)
        self.assertEqual(self.client.post(self.url + '/approve-script', json=self.review(2)).status_code, 422)
        self.assertEqual(self.client.post(self.url + '/draft', json={'revision': 1, 'draft': 'Un guion de prueba sin inventario real.'}).status_code, 409)
        self.assertEqual(self.client.post('/api/radar/proposals/missing/approve-send', json=self.review(1)).status_code, 404)
        self.assertEqual(len(self.client.get('/api/jobs').json()), 1)
        with self.client.websocket_connect('/ws') as ws:
            self.assertEqual(ws.receive_json()['proposals'][0]['revision'], 2)

if __name__ == '__main__':
    unittest.main()
