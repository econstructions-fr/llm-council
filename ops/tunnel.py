"""Owner-authorized SSH pipe to a private socket, with local loopback UI only."""
import argparse
import select
import shlex
import socketserver
import subprocess

REMOTE='''import os,select,socket
s=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
s.connect('/run/agent-consilium/api.sock')
while True:
 r,_,_=select.select([0,s],[],[],60)
 if not r:break
 for src in r:
  data=os.read(0,65536) if src==0 else s.recv(65536)
  if not data:raise SystemExit
  if src==0:s.sendall(data)
  else:
   while data:
    n=os.write(1,data);data=data[n:]
'''


def main():
    p=argparse.ArgumentParser();p.add_argument('host');args=p.parse_args()
    command=['ssh','-T','-o','BatchMode=yes',args.host,'sudo -n -u consilium /usr/bin/python3 -c '+shlex.quote(REMOTE)]
    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            child=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
            try:
                while True:
                    r,_,_=select.select([self.request,child.stdout],[],[],60)
                    if not r:break
                    for src in r:
                        if src is self.request:
                            data=self.request.recv(65536)
                            if not data:return
                            child.stdin.write(data);child.stdin.flush()
                        else:
                            data=child.stdout.read1(65536)
                            if not data:return
                            self.request.sendall(data)
            except (OSError,BrokenPipeError):pass
            finally:
                child.terminate()
                try:child.wait(timeout=3)
                except subprocess.TimeoutExpired:child.kill();child.wait()
                child.stdin.close();child.stdout.close()
    class Server(socketserver.ThreadingMixIn,socketserver.TCPServer):
        allow_reuse_address=True
        daemon_threads=True
    with Server(('127.0.0.1',8765),Handler) as server:
        print('Private panel: http://127.0.0.1:8765',flush=True);server.serve_forever()


if __name__=='__main__':main()
