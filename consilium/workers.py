"""Fixed local worker sockets; no arbitrary command/path interface."""
import json
import select
import socket
import time
import contextlib
import fcntl
import os
from .controller import WorkerError
from .models import encoded

MAX_BYTES=2*1024*1024


class SocketWorkers:
    def __init__(self, directory='/run/agent-consilium'):
        self.directory=directory

    @contextlib.contextmanager
    def admission(self,author,cancelled,deadline):
        """One dispatcher per provider across controller processes/runs.

        Advisory local lock is released on process death. It grants no worker
        capability, does not submit a request and never retries a sent payload.
        """
        fd=os.open(f'{self.directory}/{author}.dispatch.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
        try:
            while True:
                if cancelled.is_set():raise WorkerError('CANCELLED')
                if time.time()>=deadline:raise WorkerError('CAPABILITY_UNAVAILABLE',safe_to_retry=True)
                try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB);break
                except BlockingIOError:time.sleep(min(0.1,max(0,deadline-time.time())))
            yield
        finally:os.close(fd)

    def call(self, author, context, cancelled, deadline):
        if author not in ('codex','claude'):raise WorkerError('CAPABILITY_UNAVAILABLE')
        with self.admission(author,cancelled,deadline):
            return self.dispatch(author,context,cancelled,deadline)

    def dispatch(self, author, context, cancelled, deadline):
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as sock:
            sock.settimeout(5)
            try:sock.connect(f'{self.directory}/{author}.sock')
            except OSError:raise WorkerError('CAPABILITY_UNAVAILABLE',safe_to_retry=True) from None
            request=encoded({'context':context,'timeout':max(1,min(240,int(deadline-time.time())))})+b'\n'
            if len(request)>MAX_BYTES:raise WorkerError('INPUT_TOO_LARGE')
            sock.sendall(request);sock.setblocking(False)
            chunks=[];size=0
            while True:
                if cancelled.is_set():raise WorkerError('CANCELLED')
                if time.time()>deadline:raise WorkerError('UNCERTAIN_TIMEOUT')
                if not select.select([sock],[],[],0.2)[0]:continue
                chunk=sock.recv(65536)
                if not chunk:break
                chunks.append(chunk);size+=len(chunk)
                if size>MAX_BYTES:raise WorkerError('OUTPUT_TOO_LARGE')
            try:reply=json.loads(b''.join(chunks))
            except (ValueError,UnicodeError):raise WorkerError('INVALID_WORKER_REPLY') from None
            if 'error' in reply:raise WorkerError(reply['error'],safe_to_retry=reply.get('safe_to_retry') is True,diagnostic=reply.get('diagnostic'))
            return reply
