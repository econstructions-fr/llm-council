"""Bounded synchronous controller; callable by CLI or one service worker."""
import threading
from pydantic import ValidationError
from .models import digest, reject_secrets
from .protocol import Protocol, AUTHORS
from .store import Conflict


class WorkerError(Exception):
    def __init__(self, code, safe_to_retry=False, diagnostic=None):
        self.code=code
        self.safe_to_retry=safe_to_retry
        from .diagnostics import safe
        self.diagnostic=safe(diagnostic)
        super().__init__(code)


class Controller:
    def __init__(self, store, worker):
        self.store,self.worker=store,worker

    def execute(self, run, owner):
        token,fence=self.store.claim(run,owner)
        p=Protocol(self.store,run,owner)
        stopped=threading.Event()
        revoked=threading.Event()
        def heartbeat():
            while not stopped.wait(2):
                try:
                    self.store.heartbeat(run,token,fence)
                except Conflict:
                    revoked.set()
                    return
        thread=threading.Thread(target=heartbeat,daemon=True)
        thread.start()
        try:
            def put(stage,body):
                self.store.put(run,token,fence,stage,'controller',body)
            def pair(stage):
                self.store.advance(run,token,fence,stage.upper())
                for author in AUTHORS:
                    if p.get(stage,author):
                        continue
                    receipt=p.get('receipt:'+stage,author)
                    if receipt:
                        # Reconcile a completed response through the current validator.
                        # Invalid receipts stop again; never dispatch a replacement inference.
                        self.store.put(run,token,fence,stage,author,p.validate(stage,author,receipt))
                        continue
                    context=p.context(stage,author)
                    self.store.begin_attempt(run,token,fence,stage,author,p.intake['max_calls'],digest(context))
                    try:
                        reply=self.worker.call(author,context,revoked,deadline=self.store.read(run,owner)['deadline'])
                        # Preserve completed provider output even if semantic validation rejects it.
                        # The broker never exposes these private receipts as accepted phase input.
                        reject_secrets(reply)
                        self.store.put(run,token,fence,'receipt:'+stage,author,reply)
                        try:reply=p.validate(stage,author,reply)
                        except ValidationError:raise WorkerError('INVALID_WORKER_REPLY') from None
                    except WorkerError as e:
                        self.store.attempt_error(run,token,fence,stage,author,e.code,e.safe_to_retry,e.diagnostic)
                        raise
                    self.store.put(run,token,fence,stage,author,reply)
                p.pair(stage)
            if not p.get('snapshot'):
                put('snapshot',{'prompt_hash':digest(p.intake['prompt']),'source_hash':digest(p.intake['sources']),
                                'policy':'ac-1','contamination':p.intake['contamination'],'budget':p.intake['max_calls']})
            pair('independent')
            pair('crosswalk')
            if not p.get('questions'):
                from .protocol import reconcile
                put('questions',reconcile(p.pair('independent'),p.pair('crosswalk')))
            pair('coverage')
            pair('answers')
            pair('review')
            debate_rounds=0 if p.intake['mode']=='review' else p.intake['max_debate_rounds']
            for n in range(1,debate_rounds+1):
                last='review' if n==1 else f'debate{n-1}'
                rr=p.pair(last)
                needs=any(r['verdict'] in ('DISCUSS','VERIFY') for v in rr.values() for r in v['reviews'])
                mismatches=any(a['verdict']!=b['verdict'] for a,b in zip(sorted(rr['codex']['reviews'],key=lambda x:x['final_id']),sorted(rr['claude']['reviews'],key=lambda x:x['final_id'])))
                if not needs and not mismatches:
                    break
                pair(f'debate{n}')
            if not p.get('candidate'):
                put('candidate',p.candidate())
            pair('verdict')
            result=p.result()
            if not p.get('result'):
                put('result',result)
            self.store.finish(run,token,fence,result)
            return result
        except WorkerError as e:
            state=e.code if e.code in ('WAITING_AUTH','WAITING_QUOTA') else 'PARTIAL'
            self.store.release(run,token,fence,state,e.code)
            return {'run_id':run,'status':state,'error':e.code}
        except (Conflict,ValueError) as e:
            # Never include untrusted model text or secrets in diagnostics.
            self.store.release(run,token,fence,'PARTIAL',str(e)[:160])
            state=self.store.read(run,owner)['state']
            return {'run_id':run,'status':state,'error':str(e)[:160]}
        except Exception:
            self.store.release(run,token,fence,'PARTIAL','CONTROLLER_ERROR')
            raise
        finally:
            stopped.set()
            thread.join(timeout=3)
            self.store.release(run,token,fence)
