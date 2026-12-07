import json
from pathlib import Path
import socket
import stat
import subprocess
import tempfile
import threading
import unittest
from consilium.egress import Server, Gate
from consilium.models import Intake
from consilium.store import Store
from consilium.server import bound_socket
from ops.backup import backup, inspect
from .fixtures import intake, SyntheticWorkers
from consilium.controller import Controller


class OperationalCases(unittest.TestCase):
    def test_provider_state_file_limit_exceeds_wal_but_ipc_remains_bounded(self):
        text=(Path(__file__).parent.parent/'ops/consilium-worker@.service.in').read_text()
        self.assertIn('LimitFSIZE=16M',text)
        from consilium.worker import MAX_BYTES as worker_bound
        from consilium.workers import MAX_BYTES as controller_bound
        self.assertEqual(worker_bound,2*1024*1024);self.assertEqual(controller_bound,worker_bound)

    def test_work_footprint_never_follows_credentials_or_returns_names(self):
        from consilium.diagnostics import footprint
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/'private-state').write_bytes(b'x'*100)
            (root/'credential-link').symlink_to('/nonexistent/secret')
            result=footprint(root)
            self.assertEqual(result['work_files'],1);self.assertEqual(result['max_work_file_bytes'],100)
            self.assertNotIn('private-state',json.dumps(result));self.assertNotIn('credential',json.dumps(result))

    def test_socket_is_private_before_accepting(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'api.sock'
            with bound_socket(path):self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o600)
            with bound_socket(path):self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o600)
            path.unlink();path.write_text('unrelated')
            with self.assertRaises(RuntimeError):bound_socket(path)
            self.assertEqual(path.read_text(),'unrelated')

    def test_encrypted_restore_all_tables(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);store=Store(root/'runs.sqlite');run=store.create('owner',intake())
            Controller(store,SyntheticWorkers()).execute(run,'owner')
            (root/'encryption.key').write_text('synthetic-backup-key-for-test-only')
            receipt=backup(store.path,root)
            self.assertTrue(receipt['restore_verified']);self.assertEqual(receipt['runs'],1)
            self.assertGreater(receipt['artifacts'],10)
            self.assertNotIn(b'Synthetic proposal',(root/receipt['archive']).read_bytes())

    def test_egress_denies_arbitrary_host_and_private_ip(self):
        with tempfile.TemporaryDirectory() as td:
            path=str(Path(td)/'proxy.sock')
            with Server(path,Gate) as server:
                t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
                for address in ('evil.example:443','127.0.0.1:443','api.anthropic.com:80'):
                    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
                        client.connect(path);client.sendall(f'CONNECT {address} HTTP/1.1\r\n\r\n'.encode())
                        self.assertIn(b'403',client.recv(1024))
                server.shutdown();t.join()

    def test_no_secret_material_in_intake(self):
        data=intake().model_dump();data['prompt']='sk-'+('a'*40)
        with self.assertRaises(ValueError):Intake.model_validate(data)

    def test_actual_process_death_after_commit(self):
        # A separate OS process dies after journal commit, before lease acknowledgement.
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'runs.sqlite';store=Store(path);run=store.create('owner',intake())
            script='''
import os,sys,threading,time
from consilium.store import Store
from consilium.server import bound_socket
from consilium.protocol import Protocol
from tests.fixtures import SyntheticWorkers
s=Store(sys.argv[1]);r=sys.argv[2];t,f=s.claim(r,'owner');p=Protocol(s,r,'owner')
s.begin_attempt(r,t,f,'independent','codex',24)
c=p.context('independent','codex');v=SyntheticWorkers().call('codex',c,threading.Event(),time.time()+30)
s.put(r,t,f,'independent','codex',p.validate('independent','codex',v))
os.kill(os.getpid(),9)
'''
            result=subprocess.run([__import__('sys').executable,'-c',script,str(path),run],capture_output=True)
            self.assertEqual(result.returncode,-9)
            with store.db() as db:db.execute('UPDATE runs SET expires=0 WHERE id=?',(run,))
            worker=SyntheticWorkers();result=Controller(Store(path),worker).execute(run,'owner')
            self.assertEqual(result['status'],'FINAL_CANDIDATE');self.assertNotIn(('codex','independent'),worker.calls)
