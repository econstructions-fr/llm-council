from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from consilium.controller import Controller, WorkerError
from consilium.models import encoded, digest, Source
from consilium.store import Store
from consilium.workers import SocketWorkers
from .fixtures import intake, SyntheticWorkers


class Admission(unittest.TestCase):
    def test_concurrent_runs_never_connect_to_one_provider_together(self):
        with tempfile.TemporaryDirectory() as td:
            a,b=SocketWorkers(td),SocketWorkers(td);active=0;peak=0;calls=[];guard=threading.Lock()
            def dispatch(self,author,context,*args):
                nonlocal active,peak
                with guard:active+=1;peak=max(peak,active);calls.append(context)
                time.sleep(0.1)
                with guard:active-=1
                return {'ok':True}
            with patch.object(SocketWorkers,'dispatch',dispatch):
                threads=[threading.Thread(target=w.call,args=('codex',{'synthetic_run':n},threading.Event(),time.time()+5)) for n,w in enumerate((a,b))]
                for t in threads:t.start()
                for t in threads:t.join(timeout=5)
            self.assertEqual(peak,1);self.assertEqual(len(calls),2)
            self.assertEqual((Path(td)/'codex.dispatch.lock').stat().st_mode&0o777,0o600)

    def test_waiting_cancellation_and_deadline_do_not_send_or_retry(self):
        with tempfile.TemporaryDirectory() as td:
            first,second=SocketWorkers(td),SocketWorkers(td)
            with first.admission('codex',threading.Event(),time.time()+5):
                cancelled=threading.Event();cancelled.set()
                with patch.object(second,'dispatch') as dispatch:
                    with self.assertRaises(WorkerError) as e:second.call('codex',{},cancelled,time.time()+5)
                    self.assertEqual(e.exception.code,'CANCELLED');dispatch.assert_not_called()
                    with self.assertRaises(WorkerError) as e:second.call('codex',{},threading.Event(),time.time()+0.02)
                    self.assertTrue(e.exception.safe_to_retry);dispatch.assert_not_called()
                # Another provider has its own lock, not a global inference stop.
                with second.admission('claude',threading.Event(),time.time()+1):pass
            with second.admission('codex',threading.Event(),time.time()+1):pass

    def test_33_questions_large_intake_complete_without_identity_or_budget_loss(self):
        class Large(SyntheticWorkers):
            def call(self,author,c,*args,**kw):
                result=super().call(author,c,*args,**kw)
                if c['stage']=='independent':
                    result['payload']['questions']=[{'code':f'Q{i}','text':f'Synthetic atomic requirement {i}?','preliminary_answer':'Preserve identity and version'} for i in range(1,34)]
                if c['stage']=='crosswalk':
                    result['payload']['groups']=[{'origins':[f'codex:Q{i}',f'claude:Q{i}'],'rationale':'Same synthetic atomic requirement'} for i in range(1,34)]
                return result
        with tempfile.TemporaryDirectory() as td:
            i=intake('large-33');text='Synthetic source content only. '*900
            i.sources=[Source(ref='synthetic:brief' if n==0 else f'synthetic:extra{n}',revision='1',observed_at='2026-01-01T00:00:00Z',classification='synthetic',text=text,sha256=__import__('hashlib').sha256(text.encode()).hexdigest()) for n in range(8)]
            s=Store(Path(td)/'runs.sqlite');run=s.create('owner',i);worker=Large()
            result=Controller(s,worker).execute(run,'owner')
            self.assertEqual(result['status'],'FINAL_CANDIDATE')
            self.assertEqual(result['coverage']['codex'],{'questions':33,'answers':33,'reviews':33})
            self.assertEqual(result['coverage']['claude'],result['coverage']['codex'])
            self.assertEqual(s.read(run,'owner')['calls'],16)
            self.assertEqual(result['intake_hash'],digest(i.model_dump()))
            self.assertEqual(s.read(run,'owner')['intake']['origin'],i.model_dump()['origin'])
            self.assertGreater(len(encoded(worker.contexts[-1])),200000)
