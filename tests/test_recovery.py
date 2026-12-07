import json
from pathlib import Path
import tempfile
import time
import unittest

from consilium.controller import Controller, WorkerError
from consilium.diagnostics import record, safe, MAX_JOURNAL
from consilium.models import digest
from consilium.store import Store, Conflict
from .fixtures import intake, SyntheticWorkers


class Recovery(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.store=Store(Path(self.tmp.name)/'runs.sqlite')
        self.run=self.store.create('owner',intake());self.worker=SyntheticWorkers()
        worker=self.worker
        class Fail:
            def call(self,author,context,*a,**kw):
                if (author,context['stage'])==('codex','debate2'):
                    raise WorkerError('CLI_FAILED_UNCERTAIN',diagnostic={'protocol_code':'RPC_INVALID_PAYLOAD','stderr':'private'})
                return worker.call(author,context,*a,**kw)
        self.assertEqual(Controller(self.store,Fail()).execute(self.run,'owner')['status'],'PARTIAL')
        self.before=self.store.read(self.run,'owner')
        self.args=dict(decision_id='synthetic-recovery-1',stage='debate2',author='codex',
                       expected_fence=self.before['fence'],expected_calls=self.before['calls'],
                       expected_attempt_fence=self.before['fence'],worker_stopped=True,no_receipt=True,extend_seconds=600)

    def recover(self,**changes):
        return self.store.reconcile_missing(self.run,'owner',**dict(self.args,**changes))

    def test_only_missing_slot_continues_history_hashes_and_calls_remain(self):
        self.assertEqual(self.before['calls'],13)
        with self.store.db() as db:old=dict(db.execute('SELECT * FROM attempts WHERE run=? AND stage=? AND author=?',(self.run,'debate2','codex')).fetchone())
        decision=self.recover();self.assertEqual(decision['previous_attempt'],old)
        self.assertEqual(self.recover(),decision)  # Idempotent even after fence change.
        self.assertEqual(self.store.read(self.run,'owner')['calls'],13)
        worker=SyntheticWorkers();result=Controller(self.store,worker).execute(self.run,'owner')
        self.assertEqual(result['status'],'FINAL_CANDIDATE')
        self.assertEqual(worker.calls,[('codex','debate2'),('claude','debate2'),('codex','verdict'),('claude','verdict')])
        after=self.store.read(self.run,'owner')
        self.assertEqual(after['calls'],17);self.assertEqual(after['intake'],self.before['intake'])
        hashes={(a['stage'],a['author']):a['hash'] for a in after['artifacts']}
        for a in self.before['artifacts']:self.assertEqual(hashes[a['stage'],a['author']],a['hash'])
        self.assertEqual(self.recover(),decision)
        with self.store.db() as db:
            archived=[json.loads(r[0]) for r in db.execute("SELECT details FROM events WHERE run=? AND action='attempt_archived'",(self.run,))]
        self.assertEqual(archived[0]['started'],old['started']);self.assertEqual(archived[0]['finished'],old['finished'])
        with self.assertRaises(Conflict):self.recover(expected_calls=14)

    def test_unqualified_resume_does_not_replay_and_owner_checks_are_atomic(self):
        worker=SyntheticWorkers();Controller(self.store,worker).execute(self.run,'owner')
        self.assertEqual(worker.calls,[])
        with self.assertRaises(KeyError):self.store.reconcile_missing(self.run,'other',**self.args)
        before=self.store.read(self.run,'owner')
        for changes in ({'worker_stopped':False},{'no_receipt':False},{'extend_seconds':3601},
                        {'extend_seconds':True},{'stage':'arbitrary'},{'expected_calls':999},
                        {'expected_fence':999},{'expected_attempt_fence':999},{'author':'claude'}):
            with self.assertRaises((ValueError,Conflict)):self.recover(**changes)
        self.assertEqual(self.store.read(self.run,'owner'),before)

    def test_recovery_revokes_old_worker_and_cannot_replace_receipt(self):
        token,fence=self.store.claim(self.run,'owner')
        with self.assertRaises(Conflict):self.recover()
        self.store.release(self.run,token,fence,'PARTIAL','CLI_FAILED_UNCERTAIN')
        self.args['expected_fence']=fence
        self.recover()
        with self.assertRaises(Conflict):self.store.put(self.run,token,fence,'debate2','codex',{'late':True})
        with self.assertRaises(Conflict):self.store.attempt_error(self.run,token,fence,'debate2','codex','late')

    def test_receipt_must_be_revalidated_and_never_replaced(self):
        token,fence=self.store.claim(self.run,'owner')
        self.store.put(self.run,token,fence,'receipt:debate2','codex',{'retained':'synthetic'})
        self.store.release(self.run,token,fence,'PARTIAL','validation')
        self.args['expected_fence']=fence
        with self.assertRaises(Conflict):self.recover()

    def test_expired_deadline_one_extension_and_budget_never_reset(self):
        with self.store.db() as db:db.execute('UPDATE runs SET deadline=1 WHERE id=?',(self.run,))
        with self.assertRaises(Conflict):self.recover(extend_seconds=0)
        decision=self.recover();self.assertEqual(decision['old_deadline'],1)
        self.assertGreater(decision['new_deadline'],time.time())
        self.assertEqual(self.store.read(self.run,'owner')['intake'],self.before['intake'])
        class FailAgain:
            def call(self,*a,**kw):raise WorkerError('CLI_FAILED_UNCERTAIN')
        Controller(self.store,FailAgain()).execute(self.run,'owner')
        after=self.store.read(self.run,'owner')
        with self.assertRaises(Conflict):self.recover(decision_id='synthetic-second',expected_fence=after['fence'],expected_calls=14,expected_attempt_fence=after['fence'])
        with self.store.db() as db:db.execute('UPDATE runs SET calls=24 WHERE id=?',(self.run,))
        with self.assertRaises(Conflict):self.recover(decision_id='synthetic-budget',expected_fence=after['fence'],expected_calls=24,expected_attempt_fence=after['fence'],extend_seconds=0)

    def test_safe_diagnostic_is_durable_bounded_and_excludes_private_text(self):
        home=Path(self.tmp.name)/'worker';home.mkdir()
        data={'protocol_code':'RPC_INVALID_PAYLOAD','started_at':12,'duration_ms':100,
              'context_hash':digest({'synthetic':True}),'author':'codex','stage':'debate2',
              'stderr':'sk-private-credentials','prompt':'hidden reasoning','returncode':1}
        record(home,data);path=home/'diagnostics/worker-events.jsonl'
        self.assertEqual(json.loads(path.read_text()),safe(data))
        self.assertNotIn('private',path.read_text());self.assertNotIn('reasoning',path.read_text())
        self.assertEqual(path.stat().st_mode&0o777,0o600)
        with path.open('ab') as f:f.write(b' '*MAX_JOURNAL)
        size=path.stat().st_size;record(home,data);self.assertEqual(path.stat().st_size,size)
        with self.store.db() as db:
            diagnostic=json.loads(db.execute("SELECT details FROM events WHERE run=? AND action='inference_error'",(self.run,)).fetchone()[0])['diagnostic']
        self.assertEqual(diagnostic,{'protocol_code':'RPC_INVALID_PAYLOAD'})

    def test_new_owner_instruction_renews_once_without_resetting_policy(self):
        first=self.recover()
        class FailAgain:
            def call(self,*a,**kw):raise WorkerError('CLI_FAILED_UNCERTAIN')
        Controller(self.store,FailAgain()).execute(self.run,'owner')
        row=self.store.read(self.run,'owner')
        request=dict(self.args,decision_id='synthetic-repair-2',renewal_decision_id='synthetic-new-owner-GO',
                     expected_fence=row['fence'],expected_attempt_fence=row['fence'],expected_calls=row['calls'])
        second=self.store.reconcile_missing(self.run,'owner',**request)
        self.assertEqual(second['old_deadline'],first['new_deadline'])
        self.assertEqual(second['calls_preserved'],14)
        self.assertEqual(self.store.reconcile_missing(self.run,'owner',**request),second)
        self.assertEqual(self.store.read(self.run,'owner')['intake'],self.before['intake'])
        Controller(self.store,FailAgain()).execute(self.run,'owner');row=self.store.read(self.run,'owner')
        request.update(decision_id='synthetic-repair-3',expected_fence=row['fence'],expected_attempt_fence=row['fence'],expected_calls=row['calls'])
        with self.assertRaises(Conflict):self.store.reconcile_missing(self.run,'owner',**request)
