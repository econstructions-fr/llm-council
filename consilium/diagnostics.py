"""Bounded private metadata only: never retain stderr, prompts or reasoning."""
import json
import os
from pathlib import Path
import re
import stat

MAX_JOURNAL = 1024 * 1024
CODES = frozenset(('RPC_EOF','RPC_FRAME_TOO_LARGE','RPC_INVALID_JSON','RPC_REJECTED',
    'RPC_UNEXPECTED_REQUEST','RPC_WRONG_THREAD','RPC_WRONG_TURN','RPC_TURN_FAILED',
    'RPC_UNBOUND_RECEIPT','RPC_MODEL_REROUTED','RPC_UNEXPECTED_ITEM','RPC_WRONG_MODEL',
    'RPC_NO_FINAL','RPC_INVALID_PAYLOAD','RPC_INTERNAL_ERROR'))


def safe(value):
    """Allowlist receipt metadata at the worker/controller boundary."""
    if not isinstance(value,dict):return {}
    result={}
    for key in ('started_at','duration_ms','pid','returncode','stderr_bytes','app_server_returncode'):
        v=value.get(key)
        if type(v) in (int,float) and abs(v)<10**13:result[key]=v
    if isinstance(value.get('protocol_code'),str) and value['protocol_code'] in CODES:
        result['protocol_code']=value['protocol_code']
    if value.get('stderr_class') in ('PANIC_MARKER','OOM_MARKER','AUTH_MARKER',
            'QUOTA_MARKER','NETWORK_MARKER','CONTEXT_MARKER','OTHER'):
        result['stderr_class']=value['stderr_class']
    if value.get('exit_signal')=='SIGXFSZ':result['exit_signal']='SIGXFSZ'
    for key in ('max_work_file_bytes','work_files','file_limit_bytes'):
        v=value.get(key)
        if type(v) is int and 0<=v<10**13:result[key]=v
    for key in ('context_hash',):
        v=value.get(key)
        if isinstance(v,str) and re.fullmatch('[a-f0-9]{64}',v):result[key]=v
    if value.get('author') in ('codex','claude'):result['author']=value['author']
    if value.get('stage') in ('independent','crosswalk','coverage','answers','review','debate1','debate2','verdict'):
        result['stage']=value['stage']
    if value.get('outcome') in ('success','CLI_FAILED_UNCERTAIN','WAITING_QUOTA','WAITING_AUTH',
                               'CANCELLED','UNCERTAIN_TIMEOUT','OUTPUT_TOO_LARGE','INVALID_WORKER_REPLY'):
        result['outcome']=value['outcome']
    return result


def footprint(directory):
    """Size/count only, no private paths, filenames, contents or symlink targets."""
    import resource
    maximum=count=0
    for base,_,files in os.walk(directory,followlinks=False):
        for name in files:
            if count>=128:break
            try:info=os.lstat(Path(base)/name)
            except OSError:continue
            if stat.S_ISREG(info.st_mode):maximum=max(maximum,info.st_size);count+=1
        if count>=128:break
    return {'max_work_file_bytes':maximum,'work_files':count,
            'file_limit_bytes':max(0,resource.getrlimit(resource.RLIMIT_FSIZE)[0])}


def record(home, value):
    """Fixed private journal, capped without deleting older evidence. Best effort."""
    try:
        directory=Path(home)/'diagnostics';directory.mkdir(mode=0o700,exist_ok=True)
        if directory.is_symlink():return
        data=(json.dumps(safe(value),sort_keys=True)+'\n').encode()
        fd=os.open(directory/'worker-events.jsonl',os.O_WRONLY|os.O_CREAT|os.O_APPEND|os.O_NOFOLLOW,0o600)
        try:
            info=os.fstat(fd)
            if stat.S_ISREG(info.st_mode) and info.st_nlink==1 and info.st_size+len(data)<=MAX_JOURNAL:
                os.fchmod(fd,0o600);os.write(fd,data);os.fsync(fd)
        finally:os.close(fd)
    except OSError:
        pass  # Diagnostics must not change inference or grant a retry.
