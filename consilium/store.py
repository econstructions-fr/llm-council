"""Transactional immutable artifact journal, fenced leases and durable outbox."""
import contextlib
import json
import os
import sqlite3
import time
import uuid
from pathlib import Path
from .models import Intake, digest, encoded

SCHEMA = '''
CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT OR IGNORE INTO metadata VALUES('schema','1');
CREATE TABLE IF NOT EXISTS runs (
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, request_id TEXT NOT NULL, intake TEXT NOT NULL,
 intake_hash TEXT NOT NULL, state TEXT NOT NULL, checkpoint TEXT NOT NULL,
 created REAL NOT NULL, updated REAL NOT NULL, deadline REAL NOT NULL,
 fence INTEGER NOT NULL DEFAULT 0, lease TEXT, expires REAL NOT NULL DEFAULT 0,
 calls INTEGER NOT NULL DEFAULT 0, error TEXT, UNIQUE(owner,request_id));
CREATE TABLE IF NOT EXISTS artifacts (
 run TEXT NOT NULL REFERENCES runs(id), stage TEXT NOT NULL, author TEXT NOT NULL,
 hash TEXT NOT NULL, body TEXT NOT NULL, sealed REAL NOT NULL,
 PRIMARY KEY(run,stage,author));
CREATE TABLE IF NOT EXISTS attempts (
 run TEXT NOT NULL, stage TEXT NOT NULL, author TEXT NOT NULL, fence INTEGER NOT NULL,
 status TEXT NOT NULL, started REAL NOT NULL, finished REAL,
 PRIMARY KEY(run,stage,author));
CREATE TABLE IF NOT EXISTS events (
 seq INTEGER PRIMARY KEY, run TEXT NOT NULL, time REAL NOT NULL,
 actor TEXT NOT NULL, action TEXT NOT NULL, details TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outbox (
 id TEXT PRIMARY KEY, run TEXT NOT NULL UNIQUE, origin TEXT NOT NULL,
 result_hash TEXT NOT NULL, created REAL NOT NULL, acknowledged REAL);
CREATE TRIGGER IF NOT EXISTS immutable_artifact_update BEFORE UPDATE ON artifacts
 BEGIN SELECT RAISE(ABORT,'immutable artifact'); END;
CREATE TRIGGER IF NOT EXISTS immutable_artifact_delete BEFORE DELETE ON artifacts
 BEGIN SELECT RAISE(ABORT,'immutable artifact'); END;
CREATE TRIGGER IF NOT EXISTS immutable_event_update BEFORE UPDATE ON events
 BEGIN SELECT RAISE(ABORT,'immutable event'); END;
CREATE TRIGGER IF NOT EXISTS immutable_event_delete BEFORE DELETE ON events
 BEGIN SELECT RAISE(ABORT,'immutable event'); END;
'''


class Conflict(Exception):
    pass


class Store:
    def __init__(self, path):
        self.path = Path(path).absolute()
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with self.db() as db:
            db.executescript(SCHEMA)
            if db.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()[0] != '1':
                raise Conflict('unsupported schema')
        os.chmod(self.path, 0o600)

    @contextlib.contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA synchronous=FULL')
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def event(self, db, run, actor, action, details):
        db.execute('INSERT INTO events(run,time,actor,action,details) VALUES(?,?,?,?,?)',
                   (run, time.time(), actor, action, encoded(details).decode()))

    def create(self, owner, intake: Intake):
        body = intake.model_dump()
        h = digest(body)
        with self.db() as db:
            old = db.execute('SELECT * FROM runs WHERE owner=? AND request_id=?', (owner, intake.request_id)).fetchone()
            if old:
                if old['intake_hash'] != h:
                    raise Conflict('idempotency key reused with different input')
                return old['id']
            run, now = str(uuid.uuid4()), time.time()
            db.execute('INSERT INTO runs(id,owner,request_id,intake,intake_hash,state,checkpoint,created,updated,deadline) VALUES(?,?,?,?,?,?,?,?,?,?)',
                       (run, owner, intake.request_id, encoded(body).decode(), h, 'CREATED', 'SNAPSHOT', now, now, now + intake.deadline_seconds))
            self.event(db, run, owner, 'created', {'intake_hash': h, 'policy': 'ac-1', 'paid_fallback': False})
            return run

    def _row(self, db, run, owner):
        row = db.execute('SELECT * FROM runs WHERE id=? AND owner=?', (run, owner)).fetchone()
        if not row:
            raise KeyError('run not found')
        return dict(row)

    def read(self, run, owner):
        with self.db() as db:
            row = self._row(db, run, owner)
            row['intake'] = json.loads(row['intake'])
            row['artifacts'] = [dict(r) for r in db.execute('SELECT stage,author,hash,sealed FROM artifacts WHERE run=? ORDER BY sealed', (run,))]
            row['outbox'] = [dict(r) for r in db.execute('SELECT * FROM outbox WHERE run=?', (run,))]
            row.pop('lease')
            return row

    def list(self, owner):
        with self.db() as db:
            return [dict(r) for r in db.execute('SELECT id,state,checkpoint,created,updated,error,calls FROM runs WHERE owner=? ORDER BY created DESC LIMIT 100', (owner,))]

    def claim(self, run, owner):
        now, token = time.time(), str(uuid.uuid4())
        with self.db() as db:
            row = self._row(db, run, owner)
            if row['state'] in ('READY', 'CANCELLED'):
                raise Conflict('terminal run')
            if row['expires'] > now:
                raise Conflict('worker already leased')
            db.execute('UPDATE runs SET lease=?,fence=fence+1,expires=?,state=checkpoint,updated=? WHERE id=?', (token, now+180, now, run))
            self.event(db, run, owner, 'claimed', {'fence': row['fence']+1})
            return token, row['fence']+1

    def guard(self, db, run, token, fence):
        row = db.execute('SELECT * FROM runs WHERE id=?', (run,)).fetchone()
        if not row or row['lease'] != token or row['fence'] != fence or row['expires'] < time.time() or row['state'] in ('CANCELLED', 'PAUSED', 'READY'):
            raise Conflict('late or revoked worker')
        return dict(row)

    def heartbeat(self, run, token, fence):
        with self.db() as db:
            self.guard(db, run, token, fence)
            db.execute('UPDATE runs SET expires=? WHERE id=?', (time.time()+180, run))

    def begin_attempt(self, run, token, fence, stage, author, limit, input_hash=None):
        with self.db() as db:
            row = self.guard(db, run, token, fence)
            if row['deadline'] <= time.time():
                raise Conflict('deadline exhausted')
            if row['calls'] >= limit:
                raise Conflict('inference budget exhausted')
            old = db.execute('SELECT * FROM attempts WHERE run=? AND stage=? AND author=?', (run, stage, author)).fetchone()
            if old and old['status'] == 'started':
                raise Conflict('uncertain inference: explicit reconciliation required; no automatic replay')
            if old:
                if old['status'] not in ('retryable', 'reconciled'):
                    raise Conflict('attempt is not authorized for continuation')
                self.event(db,run,author,'attempt_archived',dict(old))
            db.execute('INSERT INTO attempts VALUES(?,?,?,?,?,?,NULL) ON CONFLICT(run,stage,author) DO UPDATE SET fence=excluded.fence,status=excluded.status,started=excluded.started,finished=NULL', (run, stage, author, fence, 'started', time.time()))
            db.execute('UPDATE runs SET calls=calls+1 WHERE id=?', (run,))
            self.event(db, run, author, 'inference_started', {'stage': stage, 'fence': fence, 'input_hash':input_hash})

    def reconcile_missing(self, run, owner, *, decision_id, stage, author,
                          expected_fence, expected_calls, expected_attempt_fence,
                          worker_stopped, no_receipt, extend_seconds=0,
                          renewal_decision_id=None):
        """Explicit owner decision, never an automatic retry or arbitrary artifact import.

        The owner must first establish worker shutdown and absence of a retained
        provider receipt. Preserve the uncertain attempt and expenditure in the
        immutable event journal; grant one replacement generation for this slot.
        No schema migration: previous releases can read the complete journal.
        """
        import re
        from .protocol import SCHEMAS
        if not isinstance(decision_id,str) or not re.fullmatch(r'[A-Za-z0-9._:-]{1,120}',decision_id):
            raise ValueError('invalid recovery decision ID')
        if stage not in SCHEMAS or author not in ('codex','claude'):
            raise ValueError('invalid recovery slot')
        for value in (expected_fence,expected_calls,expected_attempt_fence,extend_seconds):
            if type(value) is not int or value<0:raise ValueError('invalid recovery bound')
        if extend_seconds>3600 or worker_stopped is not True or no_receipt is not True:
            raise ValueError('explicit reconciliation evidence required')
        request=dict(decision_id=decision_id,stage=stage,author=author,
                     expected_fence=expected_fence,expected_calls=expected_calls,
                     expected_attempt_fence=expected_attempt_fence,
                     worker_stopped=True,no_receipt=True,extend_seconds=extend_seconds)
        if renewal_decision_id is not None:
            if not isinstance(renewal_decision_id,str) or not re.fullmatch(r'[A-Za-z0-9._:-]{1,120}',renewal_decision_id) or not extend_seconds:
                raise ValueError('explicit bounded renewal decision required')
            request['renewal_decision_id']=renewal_decision_id
        now=time.time()
        with self.db() as db:
            row=self._row(db,run,owner)
            decisions=[json.loads(r['details']) for r in db.execute("SELECT details FROM events WHERE run=? AND action='recovery_decided'",(run,))]
            for old in decisions:
                if old['request']['decision_id']==decision_id:
                    if old['request']!=request:raise Conflict('recovery decision ID reused')
                    return old
            if row['state']!='PARTIAL' or row['lease'] is not None or row['expires']>now:
                raise Conflict('run must be partial and unleased')
            if row['fence']!=expected_fence or row['calls']!=expected_calls:
                raise Conflict('recovery checkpoint changed')
            if row['checkpoint']!=stage.upper():raise Conflict('not the stopped phase')
            attempt=db.execute('SELECT * FROM attempts WHERE run=? AND stage=? AND author=?',(run,stage,author)).fetchone()
            if not attempt or attempt['status']!='started' or attempt['fence']!=expected_attempt_fence:
                raise Conflict('not the uncertain attempt')
            if db.execute('SELECT 1 FROM artifacts WHERE run=? AND stage IN (?,?) AND author=?',(run,stage,'receipt:'+stage,author)).fetchone():
                raise Conflict('existing receipt must be validated, not replaced')
            intake=json.loads(row['intake'])
            if row['calls']>=intake['max_calls']:raise Conflict('inference budget exhausted')
            if extend_seconds and any(d['request']['extend_seconds'] for d in decisions):
                # A NEW human repair instruction may renew once under its own
                # stable authority ID. Never reset intake, calls or old policy.
                if renewal_decision_id is None:
                    raise Conflict('operational deadline already extended')
                if any(d['request'].get('renewal_decision_id')==renewal_decision_id or
                       d['request']['decision_id']==renewal_decision_id for d in decisions):
                    raise Conflict('renewal decision already consumed')
            deadline=max(row['deadline'],now+extend_seconds) if extend_seconds else row['deadline']
            if deadline<=now:raise Conflict('explicit bounded deadline extension required')
            manifest=[dict(a) for a in db.execute('SELECT stage,author,hash FROM artifacts WHERE run=? ORDER BY stage,author',(run,))]
            decision=dict(request=request,previous_attempt=dict(attempt),previous_error=row['error'],
                          old_deadline=row['deadline'],new_deadline=deadline,new_fence=row['fence']+1,
                          intake_hash=row['intake_hash'],artifact_manifest_hash=digest(manifest),
                          reason='owner_authorized_continuation_after_shutdown_and_missing_receipt',
                          calls_preserved=row['calls'])
            self.event(db,run,owner,'recovery_decided',decision)
            db.execute("UPDATE attempts SET status='reconciled' WHERE run=? AND stage=? AND author=?",(run,stage,author))
            db.execute('UPDATE runs SET fence=fence+1,lease=NULL,expires=0,deadline=?,error=NULL,updated=? WHERE id=?',(deadline,now,run))
            return decision

    def attempt_error(self, run, token, fence, stage, author, code, safe_to_retry=False, diagnostic=None):
        with self.db() as db:
            self.guard(db, run, token, fence)
            # Only known non-execution errors may be retried on explicit resume.
            status = 'retryable' if safe_to_retry and code in ('WAITING_AUTH', 'WAITING_QUOTA', 'CAPABILITY_UNAVAILABLE') else 'started'
            db.execute('UPDATE attempts SET status=?,finished=? WHERE run=? AND stage=? AND author=?', (status,time.time(),run,stage,author))
            from .diagnostics import safe
            self.event(db, run, author, 'inference_error', {'stage':stage,'code':code,'diagnostic':safe(diagnostic)})

    def put(self, run, token, fence, stage, author, body):
        h = digest(body)
        with self.db() as db:
            self.guard(db, run, token, fence)
            old = db.execute('SELECT hash FROM artifacts WHERE run=? AND stage=? AND author=?', (run,stage,author)).fetchone()
            if old:
                if old['hash'] != h:
                    raise Conflict('attempt to supersede sealed artifact')
                return h
            db.execute('INSERT INTO artifacts VALUES(?,?,?,?,?,?)', (run,stage,author,h,encoded(body).decode(),time.time()))
            db.execute("UPDATE attempts SET status='committed',finished=? WHERE run=? AND stage=? AND author=?", (time.time(),run,stage,author))
            self.event(db, run, author, 'sealed', {'stage':stage,'hash':h,'fence':fence})
            return h

    def artifact(self, run, owner, stage, author):
        with self.db() as db:
            self._row(db, run, owner)
            row = db.execute('SELECT * FROM artifacts WHERE run=? AND stage=? AND author=?', (run,stage,author)).fetchone()
            if not row:
                return None
            body = json.loads(row['body'])
            if digest(body) != row['hash']:
                raise Conflict('artifact hash mismatch')
            return body

    def advance(self, run, token, fence, state):
        with self.db() as db:
            self.guard(db, run, token, fence)
            db.execute('UPDATE runs SET state=?,checkpoint=?,updated=? WHERE id=?', (state,state,time.time(),run))
            self.event(db, run, 'controller', 'advance', {'state':state})

    def stop(self, run, owner, state='CANCELLED'):
        if state not in ('PAUSED','CANCELLED'):
            raise ValueError('invalid stop')
        with self.db() as db:
            row = self._row(db, run, owner)
            if row['state'] in ('READY','CANCELLED'):
                return
            db.execute('UPDATE runs SET state=?,fence=fence+1,lease=NULL,expires=0,updated=? WHERE id=?', (state,time.time(),run))
            self.event(db,run,owner,state.lower(),{})

    def release(self, run, token, fence, state=None, error=None):
        with self.db() as db:
            row = db.execute('SELECT * FROM runs WHERE id=?', (run,)).fetchone()
            if row['lease'] != token or row['fence'] != fence:
                return
            db.execute('UPDATE runs SET state=?,error=?,lease=NULL,expires=0,updated=? WHERE id=?', (state or row['state'],error,time.time(),run))
            self.event(db,run,'controller','released',{'state':state or row['state'],'error':error})

    def finish(self, run, token, fence, result):
        # Result and outbox publish in one transaction. No READY before validation.
        with self.db() as db:
            row = self.guard(db, run, token, fence)
            artifact = db.execute("SELECT hash FROM artifacts WHERE run=? AND stage='result' AND author='controller'",(run,)).fetchone()
            if not artifact or artifact['hash'] != digest(result):
                raise Conflict('result not sealed')
            origin=json.loads(row['intake'])['origin']
            db.execute('INSERT OR IGNORE INTO outbox VALUES(?,?,?,?,?,NULL)', (digest([run,origin]),run,encoded(origin).decode(),digest(result),time.time()))
            db.execute("UPDATE runs SET state='READY',checkpoint='READY',updated=? WHERE id=?",(time.time(),run))
            self.event(db,run,'controller','ready',{'result_hash':digest(result),'delivery':'pending_pull' if origin['delivery_capability']=='pull' else 'DELIVERY_UNAVAILABLE'})

    def acknowledge(self, run, owner, origin, result_hash):
        with self.db() as db:
            self._row(db,run,owner)
            row = db.execute('SELECT * FROM outbox WHERE run=?',(run,)).fetchone()
            if not row or row['origin']!=encoded(origin).decode() or row['result_hash']!=result_hash:
                raise Conflict('wrong origin or result acknowledgement')
            db.execute('UPDATE outbox SET acknowledged=COALESCE(acknowledged,?) WHERE run=?',(time.time(),run))
            self.event(db,run,owner,'delivery_ack',{'origin_hash':digest(origin),'result_hash':result_hash})

    def backup(self, target):
        with contextlib.closing(sqlite3.connect(self.path)) as source, contextlib.closing(sqlite3.connect(target)) as dest:
            source.backup(dest)
            if dest.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise Conflict('backup integrity')
        os.chmod(target,0o600)
