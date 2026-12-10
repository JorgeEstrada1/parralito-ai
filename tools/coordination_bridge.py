"""Local transactional JSON task exchange. No model invocation or shell execution."""
import argparse
import hashlib
import json
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / 'work' / 'coordination'


def stamp():
    return datetime.now(timezone.utc).isoformat()


def checked(value):
    text = json.dumps(value, ensure_ascii=False)
    if len(text) > 200000:
        raise ValueError('Payload exceeds 200 KB')
    if re.search(r'AIza[\w-]{30,}|sk-ant-[\w-]+|-----BEGIN .*PRIVATE KEY|(?:api[_-]?key|authorization|password|secret)\s*[\"\s]*[:=]\s*[\"\s]*\S+', text, re.I):
        raise ValueError('Possible credential rejected')
    return text


class Bridge:
    def __init__(self, directory=STATE):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / 'bridge.sqlite3'
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY, dedupe TEXT UNIQUE, payload TEXT NOT NULL,
                    status TEXT NOT NULL, approval TEXT, token TEXT, result TEXT,
                    updated TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY, task TEXT, action TEXT, actor TEXT, at TEXT);
            ''')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def event(self, db, task, action, actor):
        db.execute('INSERT INTO events(task,action,actor,at) VALUES(?,?,?,?)',
                   (task, action, actor, stamp()))

    def submit(self, payload):
        if payload.get('recipient') not in ('codex', 'claude-code', 'local'):
            raise ValueError('Invalid recipient')
        if not isinstance(payload.get('objective'), str) or not payload['objective'].strip():
            raise ValueError('Objective required')
        if payload.get('action') not in ('review', 'snapshot'):
            raise ValueError('Supported actions are review and snapshot')
        if (payload['action'] == 'snapshot') != (payload['recipient'] == 'local'):
            raise ValueError('Local tasks must be snapshots, and reviews must go to an agent')
        checked(payload)
        body = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        dedupe = hashlib.sha256(body.encode()).hexdigest()
        task = str(uuid.uuid4())
        status = 'queued' if payload['recipient'] == 'local' else 'awaiting_approval'
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            previous = db.execute('SELECT id FROM tasks WHERE dedupe=?', (dedupe,)).fetchone()
            if previous:
                return previous['id']
            db.execute('INSERT INTO tasks(id,dedupe,payload,status,updated) VALUES(?,?,?,?,?)',
                       (task, dedupe, body, status, stamp()))
            self.event(db, task, 'submitted', 'local')
        return task

    def approve(self, task, reviewer):
        if not reviewer.strip():
            raise ValueError('Reviewer required')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM tasks WHERE id=?', (task,)).fetchone()
            if not row or row['status'] != 'awaiting_approval':
                raise ValueError('Task is not awaiting approval')
            # Approval binds to the immutable stored payload and one claim.
            db.execute('UPDATE tasks SET status=?,approval=?,updated=? WHERE id=?',
                       ('queued', checked({'reviewer': reviewer, 'at': stamp()}), stamp(), task))
            self.event(db, task, 'approved', reviewer)

    def claim(self, recipient):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            rows = db.execute("SELECT * FROM tasks WHERE status='queued' ORDER BY rowid").fetchall()
            row = next((r for r in rows if json.loads(r['payload'])['recipient'] == recipient), None)
            if row is None:
                return None
            token = secrets.token_hex(24)
            db.execute("UPDATE tasks SET status='running',token=?,updated=? WHERE id=?",
                       (token, stamp(), row['id']))
            self.event(db, row['id'], 'claimed', recipient)
            return {'id': row['id'], 'claim_token': token, 'task': json.loads(row['payload'])}

    def finish(self, task, token, result):
        body = checked(result)
        if result.get('status') not in ('done', 'failed'):
            raise ValueError('Result status must be done or failed')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM tasks WHERE id=?', (task,)).fetchone()
            if not row or row['status'] != 'running' or not secrets.compare_digest(row['token'], token):
                raise ValueError('Invalid claim or task already completed')
            db.execute('UPDATE tasks SET status=?,result=?,token=NULL,updated=? WHERE id=?',
                       (result['status'], body, stamp(), task))
            self.event(db, task, result['status'], json.loads(row['payload'])['recipient'])

    def import_claude(self, task, file):
        result = json.loads(file.read_text(encoding='utf-8-sig'))
        if result.get('task_id') != task or result.get('status') not in ('done', 'failed'):
            raise ValueError('Result must match the task ID and report done or failed')
        body = checked(result)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM tasks WHERE id=?', (task,)).fetchone()
            if not row or json.loads(row['payload'])['recipient'] != 'claude-code' or not row['approval']:
                raise ValueError('An approved Claude task is required')
            if row['result'] == body:
                return
            if row['status'] != 'queued':
                raise ValueError('Task must be queued and unclaimed')
            db.execute('UPDATE tasks SET status=?,result=?,updated=? WHERE id=?',
                       (result['status'], body, stamp(), task))
            self.event(db, task, 'imported_claude_file', 'local')

    def collect_claude(self):
        with self.connect() as db:
            rows = db.execute("SELECT id,payload FROM tasks WHERE status='queued' AND approval IS NOT NULL").fetchall()
        for row in rows:
            if json.loads(row['payload'])['recipient'] != 'claude-code':
                continue
            file = self.directory / f"claude-{row['id']}.json"
            if file.is_file():
                try:
                    self.import_claude(row['id'], file)
                except (OSError, ValueError, AttributeError):
                    continue  # A partial or invalid result leaves the approved task queued.

    def export(self):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            tasks = [dict(r) for r in db.execute('SELECT id,payload,status,approval,result,updated FROM tasks')]
            events = [dict(r) for r in db.execute('SELECT * FROM events ORDER BY id')]
            for row in tasks:
                for field in ('payload', 'approval', 'result'):
                    row[field] = json.loads(row[field]) if row[field] else None
            data = {'schema_version': 1, 'tasks': tasks, 'events': events}
            temporary = self.directory / (str(uuid.uuid4()) + '.tmp')
            try:
                temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
                temporary.replace(self.directory / 'exchange.json')
            finally:
                temporary.unlink(missing_ok=True)
        return data


def snapshot():
    def get(path):
        with urlopen('http://127.0.0.1:8000/api/radar/' + path, timeout=20) as response:
            return json.load(response)
    status = get('status')
    runs = get('runs?limit=5')
    return {'checked_at': stamp(),
            'status': {k: status.get(k) for k in ('state', 'auto', 'running', 'time', 'timezone', 'next_run_local', 'youtube')},
            'runs': [{k: r.get(k) for k in ('id', 'kind', 'status', 'started_at', 'finished_at', 'trends_found', 'proposals_created', 'used_claude', 'cost_usd')} for r in runs]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    submit = commands.add_parser('submit')
    submit.add_argument('file', type=Path)
    approve = commands.add_parser('approve')
    approve.add_argument('id')
    approve.add_argument('--reviewer', required=True)
    claim = commands.add_parser('claim')
    claim.add_argument('recipient', choices=['claude-code', 'codex', 'local'])
    finish = commands.add_parser('finish')
    finish.add_argument('id')
    finish.add_argument('--token', required=True)
    finish.add_argument('--file', required=True, type=Path)
    collect = commands.add_parser('import-claude')
    collect.add_argument('id')
    collect.add_argument('file', type=Path)
    commands.add_parser('list')
    worker = commands.add_parser('worker')
    worker.add_argument('--watch', action='store_true')
    args = parser.parse_args()
    bridge = Bridge()
    if args.command == 'submit':
        print(bridge.submit(json.loads(args.file.read_text(encoding='utf-8-sig'))))
    elif args.command == 'approve':
        bridge.approve(args.id, args.reviewer)
    elif args.command == 'claim':
        print(json.dumps(bridge.claim(args.recipient), ensure_ascii=False))
    elif args.command == 'finish':
        bridge.finish(args.id, args.token, json.loads(args.file.read_text(encoding='utf-8-sig')))
    elif args.command == 'import-claude':
        bridge.import_claude(args.id, args.file)
    elif args.command == 'worker':
        while True:
            bridge.collect_claude()
            task = bridge.claim('local')
            if task:
                try:
                    result = {'status': 'done', 'evidence': snapshot(), 'cost_usd': 0}
                except Exception:
                    result = {'status': 'failed', 'error': 'Local snapshot failed. Check server availability.'}
                bridge.finish(task['id'], task['claim_token'], result)
            bridge.export()
            if not args.watch:
                break
            time.sleep(10)
    data = bridge.export()
    if args.command == 'list':
        print(json.dumps(data, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
