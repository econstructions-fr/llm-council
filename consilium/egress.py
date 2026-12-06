"""Narrow HTTPS CONNECT egress. Workers have a private network namespace."""
import ipaddress
import os
import select
import socket
import socketserver
import threading
import time

ALLOWED=frozenset({'chatgpt.com','auth.openai.com','api.openai.com','ab.chatgpt.com',
                   'api.anthropic.com','claude.ai','platform.claude.com','console.anthropic.com'})


def relay(left,right):
    until=time.monotonic()+300
    size=0
    while time.monotonic()<until and size<32*1024*1024:
        ready,_,_=select.select([left,right],[],[],1)
        for source in ready:
            data=source.recv(65536)
            if not data:return
            size+=len(data)
            (right if source is left else left).sendall(data)


class Server(socketserver.ThreadingMixIn,socketserver.UnixStreamServer):
    daemon_threads=True


class Gate(socketserver.BaseRequestHandler):
    def handle(self):
        client=self.request;client.settimeout(10)
        header=b''
        while b'\r\n\r\n' not in header and len(header)<4096:
            chunk=client.recv(1)
            if not chunk:return
            header+=chunk
        try:
            method,address,version=header.split(b'\r\n',1)[0].decode('ascii').split()
            host,port=address.rsplit(':',1)
            if method!='CONNECT' or host not in ALLOWED or port!='443' or not version.startswith('HTTP/1.'):
                raise ValueError()
            candidates=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
            if not candidates or any(not ipaddress.ip_address(row[4][0]).is_global for row in candidates):raise ValueError()
            family,kind,proto,_,addr=candidates[0]
            with socket.socket(family,kind,proto) as upstream:
                upstream.settimeout(10);upstream.connect(addr)
                client.sendall(b'HTTP/1.1 200 Connection Established\r\n\r\n');relay(client,upstream)
        except (ValueError,OSError,UnicodeError):
            try:client.sendall(b'HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n')
            except OSError:pass


class Bridge(socketserver.BaseRequestHandler):
    def handle(self):
        try:
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as remote:
                remote.connect('/run/consilium-egress/proxy.sock');relay(self.request,remote)
        except OSError:pass


def bridge():
    server=socketserver.ThreadingTCPServer(('127.0.0.1',0),Bridge)
    server.daemon_threads=True
    threading.Thread(target=server.serve_forever,daemon=True).start()
    return server,f'http://127.0.0.1:{server.server_address[1]}'


def main():
    path='/run/consilium-egress/proxy.sock'
    if os.path.exists(path):os.unlink(path)
    with Server(path,Gate) as server:
        os.chmod(path,0o660);server.serve_forever()


if __name__=='__main__':main()
