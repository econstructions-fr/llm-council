"""Private Unix socket; bind and set DAC before accepting connections."""
import os
from pathlib import Path
import socket
import stat
import uvicorn
from .api import create_app


def bound_socket(path):
    path=Path(path)
    if path.exists():
        info=path.lstat()
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid!=os.getuid():
            raise RuntimeError('refusing to replace non-owned socket')
        path.unlink()
    listener=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
    try:
        listener.bind(str(path))
        os.chmod(path,0o600)
        listener.listen(128)
        listener.setblocking(False)
        return listener
    except BaseException:
        listener.close()
        raise


if __name__=='__main__':
    os.umask(0o077)
    path='/run/agent-consilium/api.sock'
    with bound_socket(path) as listener:
        uvicorn.Server(uvicorn.Config(create_app(),uds=path,workers=1,access_log=False,log_level='warning')).run(sockets=[listener])
