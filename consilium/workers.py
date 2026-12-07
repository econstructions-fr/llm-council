"""Fixed local worker sockets; no arbitrary command/path interface."""
import json
import select
import socket
import time
from .controller import WorkerError
from .models import encoded

MAX_BYTES=2*1024*1024


class SocketWorkers:
    def __init__(self, directory='/run/agent-consilium'):
        self.directory=directory

    def call(self, author, context, cancelled, deadline):
        if author not in ('codex','claude'):raise WorkerError('CAPABILITY_UNAVAILABLE')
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
