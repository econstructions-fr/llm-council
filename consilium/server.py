"""Only a private Unix socket is supported. Expose via an authorized SSH tunnel."""
import os
import uvicorn
from .api import create_app

if __name__=='__main__':
    os.umask(0o077)
    uvicorn.run(create_app(),uds='/run/agent-consilium/api.sock',workers=1,access_log=False,log_level='warning')
